"""Mutation testing of the plugin hooks: mutmut writes the mutants, and this runs the tests.

Usage: uv run python scripts/mutation.py [--changed-since REF] [--module PATH ...]
           [--shard I/N] [--workers N] [--no-confirm] [--out FILE] [--summary FILE]
           [--report-only]
       uv run python scripts/mutation.py --merge FILE... [--summary FILE] [--report-only]

mutmut 3 picks the tests for a mutant from calls it sees in the pytest process, and it activates a
mutant by the module name it was imported under. techne's hooks run as scripts in a subprocess
(`python3 hooks/git_guards.py`), under names mutmut never sees, so mutmut alone reports every
mutant as covered by no test. Here mutmut only generates the mutants and writes each one into the
source (`mutmut apply`), and the tests run against the real files:

1. Copy the working tree to a scratch folder and run the modules' tests there once, unmutated,
   tracing which test reaches which function in every Python process (mutation_trace/); stop
   unless they pass.
2. Generate the mutants with mutmut, for every function, or with --changed-since only for the
   functions whose lines changed since REF; of those, a mutant that changes none of the changed
   lines is not run (cargo-mutants' --in-diff).
3. For each mutant: write it into the scratch copy, run the tests that reached its function
   (all of the module's tests when none did), the first case of each test before any second,
   restore the file. The module's checksum in a *.sha256 file follows the mutant. A mutant
   that survives the subset is run once more against all of the module's tests before it counts,
   unless --no-confirm (the weekly full run, where this re-run of every survivor cost 70% of
   the time and turned 3 of about 790 survivors into kills). Each run gets its own bytecode
   cache, so a stale .pyc cannot stand in for the mutant, and every process it starts is held to
   MEMORY_LIMIT_KB of data, so a mutant that allocates without end fails its test instead of
   taking the machine down. A kill counts only when the tests that decided it, those of the
   subset or the confirming rerun up to the one that failed, pass on the unmutated copy (checked
   once per test list, and not again for the start of one that passed); otherwise the
   mutant is judged by its module's tests, and a run whose module tests fail unmutated stops.
   SIGINT, SIGTERM or SIGHUP (a cancelled job, `timeout`) kills every test process at once and
   removes the scratch copy.

[tool.techne.mutation] in pyproject.toml maps each module to the test files that exercise it. A
single test (FILE::NAME) named before them runs first among those that reach a function: a quick
one that ends most mutants there saves the rest.
A survivor whose mutated function is listed in mutation/equivalent.toml (by the `hash` of the
mutated function's source, with the reason) counts as equivalent, not survived. A run of every
mutant, or the merge of all its shards, names the entries that excused none. A timeout counts
as detected, as Stryker counts it, when the same tests finish unmutated within the same limit;
otherwise the mutant is judged by its module's tests, and a timeout those share is an error.
Exit 0 when no mutant survived, 1 when one did (0 with --report-only), and 1 on any error, even
with --report-only: a mutant that could not be applied or run, or a timeout the unmutated tests
share. --changed-since reads only the configured modules' lines, so a change to the mapping,
this script or the workflow alone mutates nothing; the weekly full run covers it. --out starts
with `{"planned": N}` once the mutants are listed (`[]` before) and ends with
`{"complete": true, ...}` only when all of them finish; a cut-off run lacks the final record,
and a run that finds no changed module leaves no file. --merge reads the --out files of
several shards, prints their combined table, and reports "incomplete" (and exits 1 without
--report-only) when any file lacks the final complete record.
"""

# research(2026-11): mutmut 3 runs mutants from a trampolined copy and selects tests by in-process
# call stats (https://github.com/boxed/mutmut); diff-scoped runs per PR plus a scheduled full run
# (https://mutants.rs/in-diff.html, https://stryker-mutator.io/blog/announcing-incremental-mode/);
# score = (killed + timeout) / (killed + timeout + survived)
# (https://stryker-mutator.io/docs/mutation-testing-elements/mutant-states-and-metrics/).

from __future__ import annotations

import argparse
import ast
import collections
import concurrent.futures
import difflib
import hashlib
import json
import os
import pathlib
import re
import secrets
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
from dataclasses import asdict, dataclass
from typing import NamedTuple

ROOT = pathlib.Path(__file__).resolve().parent.parent
TRACE = pathlib.Path(__file__).resolve().parent / "mutation_trace"
EQUIVALENT = pathlib.Path("mutation") / "equivalent.toml"  # under the repo root
MUTMUT_VERSION = "3.10.0"  # generate() uses mutmut internals that this version has
MIN_TIMEOUT = 30.0
# RLIMIT_DATA, not RLIMIT_AS: gitleaks (the secret guard tests' scanner) reserves 4 GiB of
# address space at start and refuses to run under an address-space cap.
MEMORY_LIMIT_KB = 2 * 1024 * 1024
TAIL_LINES = 30  # of a failed step's output, in the message that reports it

# The process groups of the test runs in flight, and whether a signal is stopping the run: a
# test run starts in its own session, out of reach of a signal sent to this process's group.
_live: set[int] = set()
_stopping = threading.Event()
# GitHub cancels a job with SIGINT, then SIGTERM; `timeout` sends SIGTERM.
STOP_SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)


@dataclass
class Result:
    name: str  # mutmut's mutant name, such as plugins.phylax.hooks.git_checks.x_parse_git__mutmut_3
    module: str  # the source path, such as plugins/phylax/hooks/git_checks.py
    function: str  # the qualified name, such as Guards.check_commit
    status: str  # killed, survived, timeout, equivalent or error
    key: str  # sha256 of the mutated function's source
    seconds: float
    tests: int
    diff: str = ""  # the lines the mutant changed, "-" before and "+" after
    reason: str = ""  # an error's cause: what mutmut or pytest said, or why the run cannot judge


class Outcome(NamedTuple):
    """One mutant's run: STATUS, SECONDS, TESTS run, KEY, DIFF, the tests whose run DECIDED the
    status, the LIMIT in seconds that run had, and the REASON for an error or a failed run."""

    status: str
    seconds: float
    tests: int
    key: str
    diff: str
    decided: list[str]
    limit: float = 0.0
    reason: str = ""


class LoadedResults(NamedTuple):
    """What an --out JSON file holds: its RESULT rows, whether its final complete record is
    present, the PLANNED mutant count from its first record (None for legacy bare lists), the
    OUTSIDE count skipped by --changed-since, and which SHARD of a run of every mutant it is,
    such as 2/32 (empty for a run of some modules or of a change)."""

    results: list[Result]
    complete: bool
    planned: int | None = None
    outside: int = 0
    shard: str = ""


def load_config(root: pathlib.Path = ROOT) -> dict[str, list[str]]:
    data = tomllib.loads((root / "pyproject.toml").read_text())
    mapping = data.get("tool", {}).get("techne", {}).get("mutation", {})
    if not mapping:
        raise SystemExit("no [tool.techne.mutation] table in pyproject.toml")
    config = {module: list(tests) for module, tests in mapping.items()}
    # mutmut writes the mutants of each module to mutants/<module> and a run writes each mutant
    # into <scratch>/<module>: a path that leaves the tree would have them overwrite a real file.
    for path in [*config, *(t.split("::")[0] for tests in config.values() for t in tests)]:
        if not inside(root, path):
            raise SystemExit(f"[tool.techne.mutation] names {path!r}, which is not inside {root}")
    return config


def inside(root: pathlib.Path, path: str) -> bool:
    """Whether PATH names a file under ROOT once resolved (symlinks and `..` followed; an
    absolute PATH replaces ROOT, so it resolves outside)."""
    resolved, top = (root / path).resolve(), root.resolve()
    return resolved != top and resolved.is_relative_to(top)


def tail(text: str, lines: int = TAIL_LINES) -> str:
    return "\n".join(text.rstrip().splitlines()[-lines:])


class StepFailed(SystemExit):
    """A command the run depends on failed; its message names the command and its output."""


def run_checked(command: list[str], cwd: pathlib.Path) -> str:
    """Run COMMAND in CWD and return its stdout; on a non-zero exit raise StepFailed naming the
    command, its exit code and the end of what it printed."""
    proc = subprocess.run(command, cwd=cwd, capture_output=True, text=True)
    if proc.returncode != 0:
        said = tail(proc.stderr + proc.stdout) or "(nothing printed)"
        raise StepFailed(f"{shlex.join(command)} exited {proc.returncode}:\n{said}")
    return proc.stdout


def load_equivalent(root: pathlib.Path = ROOT) -> dict[str, str]:
    """{hash of a mutated function's source: why that mutant is equivalent}."""
    path = root / EQUIVALENT
    if not path.is_file():
        return {}
    return {e["hash"]: e["why"] for e in tomllib.loads(path.read_text()).get("mutant", [])}


def unused_entries(results: list[Result], equivalent: dict[str, str]) -> dict[str, str]:
    """The EQUIVALENT entries that excused no survivor among RESULTS, a run of every mutant: the
    function changed, so the key matches nothing, or a test kills the mutant after all. None
    when a mutant could not be judged, since an entry may be that one's."""
    if any(r.status == "error" for r in results):
        return {}
    used = {r.key for r in results if r.status == "equivalent"}
    return {key: why for key, why in equivalent.items() if key not in used}


def function_spans(source: str) -> dict[str, tuple[int, int]]:
    """{qualified name: (first line, last line)} of each top-level function and each method of a
    top-level class, the units mutmut mutates; a function's decorators count as its lines."""

    def span(node: ast.FunctionDef | ast.AsyncFunctionDef) -> tuple[int, int]:
        first = min([node.lineno, *(d.lineno for d in node.decorator_list)])
        return first, node.end_lineno or node.lineno

    spans = {}
    for node in ast.parse(source).body:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            spans[node.name] = span(node)
        elif isinstance(node, ast.ClassDef):
            for item in node.body:
                if isinstance(item, ast.FunctionDef | ast.AsyncFunctionDef):
                    spans[f"{node.name}.{item.name}"] = span(item)
    return spans


def changed_lines(ref: str, module: str, root: pathlib.Path = ROOT) -> set[int]:
    """The line numbers of MODULE, as it is now, that differ from REF."""
    out = subprocess.run(
        ["git", "-C", str(root), "diff", "--unified=0", ref, "--", module],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    lines: set[int] = set()
    for m in re.finditer(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@", out, re.M):
        start, count = int(m.group(1)), int(m.group(2) or "1")
        lines.update(range(start, start + max(count, 1)))
    return lines


def changed_functions(ref: str, module: str, root: pathlib.Path = ROOT) -> set[str] | None:
    """The functions of MODULE whose lines changed since REF; None when the whole file is new."""
    known = subprocess.run(
        ["git", "-C", str(root), "cat-file", "-e", f"{ref}:{module}"], capture_output=True
    )
    if known.returncode != 0:
        return None
    lines = changed_lines(ref, module, root)
    spans = function_spans((root / module).read_text())
    return {name for name, (a, b) in spans.items() if any(a <= n <= b for n in lines)}


def verify_ref(ref: str, root: pathlib.Path = ROOT) -> None:
    """Stop unless REF names a commit: changed_functions reads a module REF lacks as new, so a
    mistyped or unfetched REF would otherwise mutate every module."""
    run_checked(
        ["git", "-C", str(root), "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"], root
    )


def qualname(mutant: str) -> str:
    """The qualified function name in a mutmut mutant name: x_f__mutmut_3 is f, and
    xǁGuardsǁcheck__mutmut_2 is Guards.check."""
    leaf = mutant.rsplit(".", 1)[-1]
    body = leaf.split("__mutmut_")[0]
    if body.startswith("xǁ"):
        return ".".join(part for part in body[2:].split("ǁ") if part)
    return body[2:] if body.startswith("x_") else body


def scratch_copy(dest: pathlib.Path, root: pathlib.Path = ROOT) -> None:
    """Copy the working tree's tracked and untracked, not ignored, files into DEST."""
    files = subprocess.run(
        ["git", "-C", str(root), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        capture_output=True,
        check=True,
    ).stdout.split(b"\0")
    for raw in files:
        if not raw:
            continue
        rel = raw.decode()
        src = root / rel
        if src.is_file():
            target = dest / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, target)


def generate(scratch: pathlib.Path, modules: list[str]) -> list[str]:
    """Generate the mutants of MODULES under SCRATCH/mutants and return their names."""
    with (scratch / "pyproject.toml").open("a") as out:
        out.write(f"\n[tool.mutmut]\nsource_paths = {json.dumps(modules)}\n")
    code = (
        "import mutmut\n"
        f"assert mutmut.__version__ == {MUTMUT_VERSION!r}, mutmut.__version__\n"
        "from mutmut.__main__ import create_mutants\n"
        "from mutmut.utils.file_utils import copy_src_dir, setup_source_paths\n"
        "copy_src_dir(); setup_source_paths(); create_mutants(os.cpu_count() or 2)\n"
    )
    run_checked([sys.executable, "-c", "import os\n" + code], scratch)
    names = []
    for module in modules:
        meta = json.loads((scratch / "mutants" / f"{module}.meta").read_text())
        names.extend(sorted(meta["exit_code_by_key"]))
    return names


def function_key(source: str, module: str, function: str) -> str:
    """A hash of FUNCTION's source as it stands in SOURCE (a module with a mutant written in): the
    same mutation of the same function keeps its key when mutants are added elsewhere, and loses
    it when the function changes."""
    tree = ast.parse(source)
    *owner, name = function.split(".")
    body = tree.body
    for cls in owner:
        body = next(n.body for n in body if isinstance(n, ast.ClassDef) and n.name == cls)
    node = next(
        n for n in body if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef) and n.name == name
    )
    segment = ast.get_source_segment(source, node) or ""
    return hashlib.sha256(f"{module}\n{function}\n{segment}".encode()).hexdigest()


def mutated_lines(pristine: str, mutated: str) -> tuple[set[int], str]:
    """The line numbers of PRISTINE that MUTATED changes, and those lines as a short diff."""
    a, b = pristine.splitlines(), mutated.splitlines()
    lines: set[int] = set()
    diff: list[str] = []
    matcher = difflib.SequenceMatcher(None, a, b, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        lines.update(range(i1 + 1, i2 + 1) if i2 > i1 else {max(i1, 1)})
        diff += [f"-{line.strip()}" for line in a[i1:i2]] + [
            f"+{line.strip()}" for line in b[j1:j2]
        ]
    return lines, "\n".join(diff[:8])


def new_folder(prefix: str) -> str:
    """A new private folder in the temporary folder. Its random part is hexadecimal: a test skips
    when the path holds `git`, which mkdtemp's letters can spell, and in CI a skip that
    tests/ci-skips.toml does not list fails the run, so the mutant would count as killed."""
    path = os.path.join(tempfile.gettempdir(), prefix + secrets.token_hex(4))
    os.mkdir(path, 0o700)
    return path


def pytest_env(root: pathlib.Path, extra: dict[str, str] | None = None) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("MUTANT_", "MUTATION_"))}
    own = new_folder("mutation-run-")  # run_tests removes it
    env["PYTHONPYCACHEPREFIX"], env["TMPDIR"] = own, os.path.join(own, "tmp")
    os.mkdir(env["TMPDIR"])  # a killed run, or a failed one, leaves its folders in there
    return {**env, **(extra or {})}


def run_tests(
    scratch: pathlib.Path, tests: list[str], timeout: float, extra: dict[str, str] | None = None
) -> tuple[str, float, str]:
    """Run TESTS (pytest node ids or files) in SCRATCH; (status, seconds, what went wrong). The
    status is passed (pytest exit 0), failed (1: a test failed; 2: collection failed, as a
    mutant that breaks an import does), timeout (the wall budget, a signal such as the CPU
    limit's, or pytest dying of MemoryError at the data limit), or error (any other exit:
    pytest's internal or usage errors, a node id that no longer exists, or no tests collected).
    Unless it passed, what went wrong is a line naming
    the cause (the exit code, the signal or the budget) and the end of pytest's output."""
    env = pytest_env(scratch, extra)
    log = pathlib.Path(env["PYTHONPYCACHEPREFIX"]) / "pytest.log"
    # A mutant that loops runs in the hook processes the tests start, which outlive a killed
    # pytest: each process gets the run's budget in CPU seconds (ulimit -t, inherited) and
    # MEMORY_LIMIT_KB of data (ulimit -d), and the run's whole process group is killed when it
    # ends, so nothing it started keeps a core or fills the memory.
    cpu = max(1, int(timeout))
    command = [sys.executable, "-m", "pytest", "-x", "-q", "-p", "no:cacheprovider", *tests]
    start = time.monotonic()
    output = ""
    proc = None
    try:
        with log.open("wb") as sink:
            proc = subprocess.Popen(
                [
                    "sh",
                    "-c",
                    f'ulimit -t {cpu} && ulimit -d {MEMORY_LIMIT_KB} && exec "$@"',
                    "sh",
                    *command,
                ],
                cwd=scratch,
                env=env,
                stdout=sink,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        _live.add(proc.pid)
        if _stopping.is_set():  # stop() ran before this group was in _live
            raise RuntimeError("the run is stopping")
        try:
            code = proc.wait(timeout=timeout)
            status = {0: "passed", 1: "failed", 2: "failed"}.get(code)
            status = status or ("timeout" if code < 0 else "error")
            cause = f"pytest exited {code}"
            if code == 3 and "MemoryError" in log.read_text(errors="replace"):
                # The data limit stopped a mutant that allocates without end, as the CPU limit
                # stops one that loops: a resource stop, judged like a timeout.
                status, cause = "timeout", "pytest ran out of memory (the data limit)"
            if code < 0:
                cause = f"pytest killed by signal {-code} ({signal.strsignal(-code)})"
        except subprocess.TimeoutExpired:
            status, cause = "timeout", f"pytest still running after {timeout:.0f} s"
        if status != "passed":
            output = f"{cause}:\n{tail(log.read_text(errors='replace'))}"
    finally:
        # Also reached by a stop signal that lands between Popen and _live.add.
        if proc is not None:
            kill_group(proc)
            _live.discard(proc.pid)
        shutil.rmtree(env["PYTHONPYCACHEPREFIX"], ignore_errors=True)
    return status, time.monotonic() - start, output


def stop(signum: int, frame: object) -> None:
    """A STOP_SIGNALS signal: kill every test run's process group, start no more, and leave by
    SystemExit so each finally restores its file and removes the scratch copy."""
    _stopping.set()
    for group in tuple(_live):
        try:
            os.killpg(group, signal.SIGKILL)
        except ProcessLookupError:
            pass
    raise SystemExit(128 + signum)


def kill_group(proc: subprocess.Popen, wait: float = 10.0) -> None:
    """SIGKILL PROC's process group and return once no process of it is left, or after WAIT
    seconds: the signal is delivered asynchronously, so a looping child can still be running
    for a moment after killpg returns."""
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    proc.wait()
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        try:
            os.killpg(proc.pid, 0)
        except ProcessLookupError:
            return
        time.sleep(0.02)


def baseline_annotations(said: str) -> list[str]:
    """GitHub ::error lines for the tests SAID (pytest's output) names as failed, each at the
    line its traceback stopped on, so a failed unmutated run points at the test in the PR view."""
    where = {m[1]: m[2] for m in re.finditer(r"^(\S+\.py):(\d+): \w", said, re.M)}
    out = []
    for m in re.finditer(r"^(?:FAILED|ERROR) (\S+?\.py)(?:::(\S+))?(?: - (.*))?$", said, re.M):
        path, name, why = m[1], m[2] or "", m[3] or ""
        text = " ".join(x for x in ("unmutated baseline failed:", name, why) if x)
        text = text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
        line = f",line={where[path]}" if path in where else ""
        out.append(f"::error file={path}{line}::{text}")
    return out


def trace(scratch: pathlib.Path, config: dict[str, list[str]], modules: list[str]):
    """Run each module's tests once, unmutated, with the tracer on. Returns ({(module, function):
    {test node ids}}, {module: seconds the module's tests took})."""
    out = scratch.parent / "trace"
    out.mkdir()
    files = os.pathsep.join(str((scratch / m).resolve()) for m in modules)
    reached: dict[tuple[str, str], set[str]] = {}
    seconds: dict[str, float] = {}
    tests = sorted({t for m in modules for t in config[m]})
    path = [str(TRACE), *(p for p in os.environ.get("PYTHONPATH", "").split(os.pathsep) if p)]
    extra = {
        "PYTHONPATH": os.pathsep.join(path),
        "MUTATION_TRACE_DIR": str(out),
        "MUTATION_TRACE_FILES": files,
    }
    status, took, said = run_tests(scratch, ["-p", "mutation_trace_plugin", *tests], 3600, extra)
    if status != "passed":
        for line in baseline_annotations(said):
            print(line, flush=True)  # logcheck: ignore[stderr-for-errors] ::error annotations
        raise SystemExit(f"the unmutated tests did not pass ({status}): {' '.join(tests)}\n{said}")
    files_of = {m: {t.partition("::")[0] for t in config[m]} for m in modules}
    for module in modules:
        seconds[module] = took * len(files_of[module]) / len(set().union(*files_of.values()))
    by_path = {str((scratch / m).resolve()): m for m in modules}
    for log in out.glob("*.jsonl"):
        for line in log.read_text().splitlines():
            row = json.loads(line)
            for hit, name in row["hits"]:
                if hit in by_path:
                    reached.setdefault((by_path[hit], name), set()).add(row["test"])
    return reached, seconds


def in_order(tests: set[str], entries: list[str]) -> list[str]:
    """TESTS (node ids) as a mutant meets them: the first case of every test, then the second of
    each, and so on, since the cases of one test mostly fail together. Among equals, by the first
    of ENTRIES, a module's test files and single tests, that holds each."""
    seen: collections.Counter[str] = collections.Counter()
    keys: dict[str, tuple[int, int]] = {}
    for test in sorted(tests):
        name = test.partition("[")[0]
        file = name.partition("::")[0]
        rank = next((k for k, e in enumerate(entries) if e in (test, name, file)), len(entries))
        keys[test] = (seen[name], rank)
        seen[name] += 1
    return sorted(keys, key=lambda t: (keys[t], t))


def up_to_the_failure(tests: list[str], said: str) -> list[str]:
    """TESTS as far as the one that pytest's output SAID names as failed, where -x stopped the
    run; all of them when it names none."""
    for line in reversed(said.splitlines()):
        kind, _, name = line.partition(" ")
        if kind in {"FAILED", "ERROR"}:
            at = [
                k
                for k, t in enumerate(tests)
                if name == t or name.startswith((t + " - ", t + "::"))
            ]
            if at:
                return tests[: at[-1] + 1]
    return tests


def record_checksum(root: pathlib.Path, old: bytes, new: bytes) -> dict[pathlib.Path, str]:
    """Write the SHA-256 of NEW for that of OLD in each *.sha256 file under ROOT, as a release of
    NEW would; what those files held. A test that compares a module with its recorded checksum
    fails for every change of it, so it would kill each mutant and tell nothing."""
    before, after = (hashlib.sha256(data).hexdigest() for data in (old, new))
    held = {file: file.read_text() for file in root.rglob("*.sha256")}
    held = {file: text for file, text in held.items() if before in text}
    for file, text in held.items():
        file.write_text(text.replace(before, after))
    return held


def run_mutant(
    worker: pathlib.Path,
    mutant: str,
    module: str,
    function: str,
    tests: list[str],
    everything: list[str],
    budget: float,
    confirm: bool = True,
    diff_lines: set[int] | None = None,
) -> Outcome:
    """Write MUTANT into WORKER's copy, run TESTS, then (with CONFIRM) EVERYTHING when it
    survives; restore. With DIFF_LINES, a mutant that changes none of those lines is not run:
    its status is outside. A mutant that cannot be applied is an error, with mutmut's reason."""
    target = worker / module
    pristine = target.read_bytes()
    recorded: dict[pathlib.Path, str] = {}
    try:
        try:
            run_checked([sys.executable, "-m", "mutmut", "apply", mutant], worker)
            mutated = target.read_bytes()
            if mutated == pristine:
                raise StepFailed(f"mutmut apply {mutant} left {module} unchanged")
            lines, diff = mutated_lines(pristine.decode(), mutated.decode())
            key = function_key(mutated.decode(), module, function)
        except (StepFailed, StopIteration, SyntaxError, UnicodeDecodeError) as e:
            why = str(e) or f"{function} not found in the mutated {module}"
            return Outcome("error", 0.0, 0, "", "", [], reason=why)
        if diff_lines is not None and not lines & diff_lines:
            return Outcome("outside", 0.0, 0, key, diff, [])
        recorded = record_checksum(worker, pristine, mutated)
        decided, limit = tests or everything, budget
        status, took, said = run_tests(worker, decided, limit)
        if confirm and status == "passed" and tests and tests != everything:
            decided, limit = everything, budget * 3
            status, more, said = run_tests(worker, everything, limit)
            took += more
    finally:
        target.write_bytes(pristine)
        for file, text in recorded.items():
            file.write_text(text)
    status = {"failed": "killed", "passed": "survived"}.get(status, status)
    return Outcome(status, took, len(decided), key, diff, decided, limit, said)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--changed-since", metavar="REF")
    ap.add_argument(
        "--module", action="append", default=[], help="a configured module (repeatable)"
    )
    ap.add_argument("--shard", default="1/1", help="I/N: run every Nth mutant from the Ith")
    ap.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) // 2))
    ap.add_argument(
        "--no-confirm",
        action="store_true",
        help="count a mutant that survives the tests reaching it as survived, without rerunning "
        "it against all of its module's tests",
    )
    ap.add_argument("--out", type=pathlib.Path, help="write each mutant's result here (JSON)")
    ap.add_argument("--summary", type=pathlib.Path, help="append the score table here (markdown)")
    ap.add_argument(
        "--report-only",
        action="store_true",
        help="exit 0 even when a mutant survived or a run is incomplete",
    )
    ap.add_argument("--merge", nargs="+", type=pathlib.Path, help="--out files to combine")
    ap.add_argument("--root", type=pathlib.Path, default=ROOT, help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    if args.merge:
        missing = [str(f) for f in args.merge if not f.is_file()]
        if missing:  # an unmatched shell glob arrives as its own text
            raise SystemExit(f"no results file at {', '.join(missing)}: no shard wrote one")
        merged: list[Result] = []
        incomplete_notes: list[str] = []
        shards = set()
        for f in args.merge:
            loaded = read_results(f)
            merged.extend(loaded.results)
            shards.add(loaded.shard)
            if not loaded.complete:
                if loaded.planned is not None:
                    done = len(loaded.results) + loaded.outside
                    incomplete_notes.append(f"{f} ({done}/{loaded.planned} planned)")
                else:
                    incomplete_notes.append(f"{f} (no complete record)")
        of = len(args.merge)
        every_mutant = shards == {f"{i}/{of}" for i in range(1, of + 1)}
        return report(
            merged,
            args.summary,
            args.report_only,
            incomplete=incomplete_notes,
            file_count=len(args.merge),
            unused=unused_entries(merged, load_equivalent(args.root)) if every_mutant else {},
        )
    root = args.root.resolve()
    config = load_config(root)
    unknown = [m for m in args.module if m not in config]
    if unknown:
        ap.error(f"not in [tool.techne.mutation]: {', '.join(unknown)}")
    shard, of = (int(x) for x in args.shard.split("/"))
    if not 1 <= shard <= of:
        ap.error("--shard is I/N with 1 <= I <= N")
    # Past the argument checks, so a typo keeps the file; an exit before the first write must
    # not leave an earlier run's.
    if args.out:
        args.out.unlink(missing_ok=True)
    modules = args.module or list(config)
    wanted: dict[str, set[str] | None] = dict.fromkeys(modules)
    diff_lines: dict[str, set[int] | None] = dict.fromkeys(modules)
    if args.changed_since:
        verify_ref(args.changed_since, root)
        wanted = {m: changed_functions(args.changed_since, m, root) for m in modules}
        wanted = {m: f for m, f in wanted.items() if f is None or f}
        modules = list(wanted)
        # As cargo-mutants' --in-diff: only a mutant that changes a changed line counts, so a
        # survivor on an untouched line of a changed function stays the weekly run's.
        diff_lines = {
            m: None if wanted[m] is None else changed_lines(args.changed_since, m, root)
            for m in modules
        }
    if not modules:
        print("no configured module changed")
        return 0
    equivalent = load_equivalent(root)
    _stopping.clear()
    handlers = {}
    if threading.current_thread() is threading.main_thread():
        handlers = {sig: signal.signal(sig, stop) for sig in STOP_SIGNALS}
    base = pathlib.Path(new_folder("mutation-"))
    results: list[Result] = []
    planned = 0
    outside = 0
    try:
        write_results(args.out, results, complete=False)
        scratch = base / "w0"
        scratch_copy(scratch, root)
        reached, seconds = trace(scratch, config, modules)
        names = generate(scratch, modules)
        jobs = []
        for name in names:
            module = next(m for m in modules if name.startswith(m[:-3].replace("/", ".") + "."))
            function = qualname(name)
            only = wanted[module]
            if only is not None and function not in only:
                continue
            jobs.append((name, module, function))
        jobs = jobs[shard - 1 :: of]
        planned = len(jobs)
        write_results(args.out, results, planned=planned, complete=False)
        workers = [scratch]
        for i in range(1, min(args.workers, len(jobs) or 1)):
            workers.append(base / f"w{i}")
            shutil.copytree(scratch, workers[-1], symlinks=True)
        passes_unmutated: dict[tuple[tuple[str, ...], float], tuple[bool, str]] = {}
        lock = threading.Lock()

        def sound(worker: pathlib.Path, tests: list[str], budget: float) -> tuple[bool, str]:
            """Whether TESTS pass on the unmutated copy, so that a failure under a mutant is the
            mutant's: a traced subset can hold a test that needs another to run first, and the
            module's tests run in their configured order can hold one that fails or flakes.
            Returns the verdict and, when they fail, the cause and the end of pytest's output."""
            with lock:
                known = passes_unmutated.get((tuple(tests), budget))
                if known is None and any(
                    ok and limit == budget and list(ran[: len(tests)]) == tests
                    for (ran, limit), (ok, _) in passes_unmutated.items()
                ):
                    known = (True, "")
            if known is None:
                status, _, said = run_tests(worker, tests, budget)
                known = (status == "passed", said)
                with lock:
                    passes_unmutated[(tuple(tests), budget)] = known
            return known

        def one(job, worker):
            name, module, function = job
            everything = config[module]
            tests = in_order(reached.get((module, function), set()), everything)
            budget = max(MIN_TIMEOUT, 3 * seconds[module])
            run = (worker, name, module, function)
            more = (budget, not args.no_confirm, diff_lines[module])
            while True:
                out = run_mutant(*run, tests, everything, *more)
                status, reason = out.status, out.reason if out.status == "error" else ""
                if status not in ("killed", "timeout"):
                    break
                # A timeout counts as detected only when the same tests finish unmutated within
                # the same limit; a kill only needs them to pass.
                limit = out.limit if status == "timeout" else budget * 3
                ran = out.decided
                if status == "killed":
                    ran = up_to_the_failure(ran, out.reason)
                ok, said = sound(worker, ran, limit)
                if ok:
                    break
                if out.decided == everything:
                    if status == "timeout":
                        status = "error"
                        reason = f"the unmutated tests also fail within {limit:.0f} s: {said}"
                        break
                    raise SystemExit(
                        f"the tests of {module} do not pass unmutated on their own "
                        f"({' '.join(out.decided)}):\n{said}"
                    )
                tests = []  # the subset fails on its own: judge the mutant by the module's tests
            if status == "survived" and out.key in equivalent:
                status = "equivalent"
            took = round(out.seconds, 2)
            return Result(
                name, module, function, status, out.key, took, out.tests, out.diff, reason
            )

        free = list(workers)
        with concurrent.futures.ThreadPoolExecutor(len(workers)) as pool:
            pending = {}
            queue = collections.deque(jobs)
            while queue or pending:
                while queue and free:
                    worker = free.pop()
                    pending[pool.submit(one, queue.popleft(), worker)] = worker
                done, _ = concurrent.futures.wait(pending, return_when="FIRST_COMPLETED")
                for fut in done:
                    free.append(pending.pop(fut))
                    r = fut.result()
                    if r.status == "outside":
                        outside += 1
                        write_results(
                            args.out, results, planned=planned, complete=False, outside=outside
                        )
                        continue
                    results.append(r)
                    print(
                        f"{r.status:10} {r.module}::{r.function} {r.name.rsplit('__', 1)[-1]}",
                        flush=True,
                    )
                    # Rewritten after each mutant, so a shard whose runner is stopped keeps
                    # what it finished.
                    write_results(
                        args.out, results, planned=planned, complete=False, outside=outside
                    )
    finally:
        for sig, previous in handlers.items():
            signal.signal(sig, previous)
        shutil.rmtree(base, ignore_errors=True)
    part = "" if args.module or args.changed_since else f"{shard}/{of}"
    write_results(args.out, results, planned=planned, complete=True, outside=outside, shard=part)
    unused = unused_entries(results, equivalent) if part == "1/1" else {}
    return report(results, args.summary, args.report_only, incomplete=[], unused=unused)


def read_results(path: pathlib.Path) -> LoadedResults:
    """Read an --out JSON file, tolerating both the current [planned, ..., complete] layout and
    legacy bare lists of Result objects."""
    text = path.read_text().strip()
    if not text:
        return LoadedResults([], False, None)
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise SystemExit(f"{path}: invalid JSON: {e}") from e
    if not isinstance(data, list):
        raise SystemExit(f"{path}: expected a JSON list")
    planned: int | None = None
    outside = 0
    if data and isinstance(data[0], dict) and "name" not in data[0] and "planned" in data[0]:
        raw_planned = data[0]["planned"]
        if isinstance(raw_planned, int) and not isinstance(raw_planned, bool):
            planned = raw_planned
        raw_outside = data[0].get("outside", 0)
        if isinstance(raw_outside, int) and not isinstance(raw_outside, bool):
            outside = raw_outside
    complete = bool(
        data
        and isinstance(data[-1], dict)
        and "name" not in data[-1]
        and data[-1].get("complete") is True
    )
    if (
        complete
        and isinstance(data[-1].get("outside"), int)
        and not isinstance(data[-1].get("outside"), bool)
    ):
        outside = data[-1]["outside"]
    results = [Result(**r) for r in data if isinstance(r, dict) and "name" in r]
    # A complete record over fewer results than were planned (a hand-edited or spliced file)
    # is not a finished run.
    if complete and planned is not None and len(results) + outside != planned:
        complete = False
    shard = data[-1].get("shard", "") if complete else ""
    return LoadedResults(results, complete, planned, outside, shard)


def write_results(
    out: pathlib.Path | None,
    results: list[Result],
    *,
    planned: int | None = None,
    complete: bool = False,
    outside: int = 0,
    shard: str = "",
) -> None:
    if out is None:
        return
    payload: list[dict[str, object]] = []
    if planned is not None:
        head: dict[str, object] = {"planned": planned}
        if outside:
            head["outside"] = outside
        payload.append(head)
    payload.extend(asdict(r) for r in results)
    if complete:
        end: dict[str, object] = {"complete": True}
        if planned is not None:
            end["planned"] = planned
        end["results"] = len(results)
        end["outside"] = outside
        if shard:
            end["shard"] = shard
        payload.append(end)
    partial = out.with_name(out.name + ".partial")
    partial.write_text(json.dumps(payload, indent=1) + "\n")
    partial.replace(out)


def report(
    results: list[Result],
    summary: pathlib.Path | None,
    report_only: bool,
    *,
    incomplete: list[str] | None = None,
    file_count: int = 0,
    unused: dict[str, str] | None = None,
) -> int:
    """Print and (with SUMMARY) append the score table and the UNUSED entries of
    mutation/equivalent.toml; INCOMPLETE, when given, adds a status line naming each incomplete
    file, or saying the run is complete when it is empty."""
    status_line = ""
    if incomplete:
        status_line = f"Status: incomplete ({'; '.join(incomplete)})\n"
    elif incomplete is not None:
        n_res = len(results)
        res_word = "result" if n_res == 1 else "results"
        if file_count:
            file_word = "file" if file_count == 1 else "files"
            status_line = f"Status: complete ({n_res} {res_word} across {file_count} {file_word})\n"
        else:
            status_line = f"Status: complete ({n_res} {res_word})\n"
    table = score_table(results)
    # A blank line, so the table after the status line is a Markdown table, not paragraph text.
    output = f"{status_line}\n{table}" if status_line else table
    if unused:
        output += (
            "\n\nEntries of mutation/equivalent.toml that excused no survivor (renew or drop):\n"
        )
        output += "\n".join(f"- `{key}` {why}" for key, why in unused.items())
    print(output)
    if not report_only:  # the gating run only: a --report-only merge would repeat each line
        for line in survivor_annotations(results, pathlib.Path(".")):
            print(line)
    if summary:
        with summary.open("a") as out:
            out.write(output + "\n")
    if any(r.status == "error" for r in results):
        return 1  # a broken run, not a score: fails even with --report-only
    if report_only:
        return 0
    return int(bool(incomplete) or any(r.status == "survived" for r in results))


def survivor_annotations(results: list[Result], root: pathlib.Path) -> list[str]:
    """GitHub ::error lines for each survivor, at the source line its diff removed inside its
    function (the function's first line when that cannot be found), so the PR view points at it."""
    out = []
    for r in results:
        if r.status != "survived":
            continue
        removed = [x[1:].strip() for x in r.diff.splitlines() if x.startswith("-")]
        line = 0
        try:
            lines = (root / r.module).read_text().splitlines()
            first, last = function_spans("\n".join(lines))[r.function]
            line = first
            for n in range(first, last + 1):
                if removed and lines[n - 1].strip() == removed[0]:
                    line = n
                    break
        except (OSError, SyntaxError, KeyError):
            pass
        where = f"file={r.module}" + (f",line={line}" if line else "")
        change = " / ".join(x.strip() for x in r.diff.splitlines())
        text = f"survived {r.name}: {change}".replace("%", "%25")
        out.append(f"::error {where}::{text}")
    return out


def score_table(results: list[Result]) -> str:
    """A markdown table of each module's counts and score, (killed + timeout) / (killed + timeout +
    survived), then each survivor."""
    rows = [
        "| Module | Mutants | Killed | Survived | Timeout | Equivalent | Score |",
        "|---|---|---|---|---|---|---|",
    ]
    for module in sorted({r.module for r in results}):
        mine = [r for r in results if r.module == module]
        count = {
            s: sum(r.status == s for r in mine)
            for s in ("killed", "survived", "timeout", "equivalent")
        }
        judged = count["killed"] + count["survived"] + count["timeout"]
        detected = count["killed"] + count["timeout"]
        score = f"{detected / judged:.1%}" if judged else "-"
        rows.append(
            f"| `{module}` | {len(mine)} | {count['killed']} | {count['survived']} | "
            f"{count['timeout']} | {count['equivalent']} | {score} |"
        )
    errors = [r for r in results if r.status == "error"]
    if errors:
        rows += ["", f"Errors (the run could not judge these mutants): {len(errors)}"]
        for r in errors:
            rows.append(f"- `{r.name}` ({r.function})")
            rows += [f"  `{line}`" for line in r.diff.splitlines()]
            rows += [f"  > {line}" for line in r.reason.splitlines()[: TAIL_LINES + 1]]
    survivors = [r for r in results if r.status == "survived"]
    if survivors:
        rows += ["", "Survivors (the change, and the key for mutation/equivalent.toml):"]
        for r in survivors:
            rows.append(f"- `{r.name}` ({r.function}) key `{r.key}`")
            rows += [f"  `{line}`" for line in r.diff.splitlines()]
    return "\n".join(rows)


if __name__ == "__main__":
    sys.exit(main())
