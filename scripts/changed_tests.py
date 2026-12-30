"""Run the tests that belong to the files changed against origin/main, inside one command's limit.

Usage: make test-changed [PART=I/N]
       uv run python scripts/changed_tests.py [--base REF] [--part I/N] [--list]
       uv run python scripts/changed_tests.py --record DIR

The changed files are those of the branch since it left REF, with what is not committed yet. The
tests of a file are:

- a test file: itself and those that import it; tests/conftest.py: the tests that use what changed
  in it;
- a hook module under mutation testing: the tests [tool.techne.mutation] in pyproject.toml gives
  it, the same selection CI's mutation shards use (scripts/mutation.py);
- any file: the tests that name it, by themselves or through a name conftest.py defines, and for a
  Python file, but not __init__.py, those of the code that imports it. If no test names it, those of
  the code that does, and then those that name a folder it is in;
- and the tests [tool.techne.test-changed] lists for its folder: they read the folder whole, so no
  name in them points at the file.

The rest is left to CI, which runs every test, and is named: also the tests of code that uses a
changed file in another way, such as a script that starts it, or through a second import. The run
goes through `make test-unit`, so it has the same workers, wheels and serial pass.
tests/durations.json says how long each file takes: a selection that would not fit runs nothing and
prints the parts to run instead, and a file that would not fit by itself is named and not run.
--record writes durations.json anew from the JUnit results of
`make test-unit PYTEST_JUNIT_DIR=DIR`.

Exit 0 when the tests passed, or no test belongs to the change; 1 when one failed; 2 when it could
not tell what changed or which tests to run; 3 when some did not run because they do not fit in one
command; 4 when they ran past the limit and were stopped. `make test-changed` ends with 2 for each
of 1 to 4, as make does: the last lines say which it was.
"""

from __future__ import annotations

import argparse
import ast
import collections
import contextlib
import fnmatch
import functools
import json
import math
import os
import pathlib
import re
import signal
import subprocess
import sys
import time
import tomllib
import xml.etree.ElementTree as ET
from collections.abc import Iterable

import mutation

ROOT = mutation.ROOT
CONFTEST = "tests/conftest.py"
DURATIONS = "tests/durations.json"
LIMIT = 225.0  # seconds for the tests; with the start and the stop, the command ends within 240
GRACE = 8.0  # seconds to clean up in, once stopped
FITS = 150.0  # the most an estimate may say: other work on the PC makes a run slower
START = 10.0  # seconds before the first test, and for the serial pass
UNKNOWN = 20.0  # seconds, for a test file that durations.json does not have
SLOWER = 1.5  # a test takes this much longer when every CPU runs one
CODE = (".py", ".sh", ".js", ".mjs", ".ts", ".toml", ".yml", ".json", "Makefile")
TEST_FILE = re.compile(r"^tests/(.*/)?test_[^/]*\.py$")
EVERY = "tests/"  # in the table: every test


class Undecided(Exception):
    """Why it cannot be said what changed, or which tests belong to it."""


def git(root: pathlib.Path, *args: str) -> list[str]:
    """What git prints, split at NUL."""
    done = subprocess.run(["git", "-C", str(root), *args], capture_output=True, check=False)
    if done.returncode != 0:
        raise Undecided(f"git {args[0]} failed: {mutation.tail(os.fsdecode(done.stderr), 3)}")
    return [name for name in os.fsdecode(done.stdout).split("\0") if name]


def changes(base: str, root: pathlib.Path) -> tuple[str, list[str]]:
    """The commit this branch left BASE at, and every file that differs from it, gone ones too."""
    try:
        (fork,) = git(root, "merge-base", base, "HEAD")
    except Undecided as exc:
        raise Undecided(f"no common commit with {base}; try `git fetch origin`. {exc}") from exc
    fork = fork.strip()
    found = git(root, "diff", "-z", "--name-only", "--no-renames", "--no-ext-diff", fork, "--")
    found += git(root, "ls-files", "-z", "--others", "--exclude-standard")
    # A repository inside this one, not in git, is given as a folder.
    return fork, sorted({name.rstrip("/") for name in found})


def used(node: ast.AST) -> set[str]:
    """Every name NODE mentions: variables, parameters (a fixture is asked for by one), imports,
    and strings that are one word (usefixtures, getfixturevalue)."""
    names: set[str] = set()
    for at in ast.walk(node):
        if isinstance(at, ast.Name):
            names.add(at.id)
        elif isinstance(at, ast.arg):
            names.add(at.arg)
        elif isinstance(at, ast.alias):
            names.add(at.name)
        elif isinstance(at, ast.Attribute):
            names.add(at.attr)
        elif isinstance(at, ast.Constant) and isinstance(at.value, str) and at.value.isidentifier():
            names.add(at.value)
    return names


def imported(text: str) -> set[str]:
    """The last part of every module and name a Python file imports. Every word of a file that
    cannot be parsed: too many tests is better than too few."""
    try:
        nodes = list(ast.walk(ast.parse(text)))
    except (SyntaxError, ValueError):
        return set(re.findall(r"\w+", text))
    names = {a.name for n in nodes if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names}
    names |= {n.module for n in nodes if isinstance(n, ast.ImportFrom) and n.module}
    return {name.rpartition(".")[2] for name in names}


def defined(node: ast.stmt) -> set[str]:
    """The names a top-level statement gives its module."""
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        called = [k.value for d in node.decorator_list if isinstance(d, ast.Call)
                  for k in d.keywords if k.arg == "name"]  # fmt: skip
        return {node.name} | {str(v.value) for v in called if isinstance(v, ast.Constant)}
    if isinstance(node, (ast.Import, ast.ImportFrom)):
        return {(a.asname or a.name).partition(".")[0] for a in node.names}
    targets = node.targets if isinstance(node, ast.Assign) else [getattr(node, "target", None)]
    return {n.id for t in targets if t for n in ast.walk(t) if isinstance(n, ast.Name)}


class Selection:
    def __init__(self, root: pathlib.Path = ROOT) -> None:
        self.root = root
        self.mapped = {  # an entry may name one test of a file
            module: {test.split("::")[0] for test in tests}
            for module, tests in mutation.load_config(root).items()
        }
        tool = tomllib.loads((root / "pyproject.toml").read_text())["tool"]["techne"]
        self.folders: dict[str, list[str]] = tool.get("test-changed", {})
        self.tracked = git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard")
        self.texts = {
            name: (root / name).read_text(errors="replace")
            for name in self.tracked
            if name.endswith(CODE) and (root / name).is_file()
        }
        self.tests = {n: t for n, t in self.texts.items() if TEST_FILE.search(n)}
        self.same_name: dict[str, list[str]] = collections.defaultdict(list)
        for name in self.tracked:
            self.same_name[name.rpartition("/")[2]].append(name)
        folders = {str(at) for name in self.tracked for at in pathlib.PurePosixPath(name).parents}
        self.folder_names = collections.Counter(at.rpartition("/")[2] for at in folders)
        text = self.texts.get(CONFTEST, "")
        self.shared = [(node, defined(node), used(node)) for node in ast.parse(text, CONFTEST).body]
        lines = text.splitlines()
        self.shared_text = [
            ("\n".join(lines[n.lineno - 1 : n.end_lineno]), own) for n, own, _ in self.shared
        ]

    @functools.cached_property
    def words(self) -> dict[str, set[str]]:
        return {name: used(ast.parse(text, name)) for name, text in self.tests.items()}

    @functools.cached_property
    def imports(self) -> dict[str, set[str]]:
        return {
            name: imported(text)
            for name, text in self.texts.items()
            if name.endswith(".py") and not name.startswith("tests/")
        }

    def namer(self, path: str, folder: bool = False):
        """A function that says whether a text names PATH. Where several files have its name, the
        text also has to hold the part of the path that fewest of them share."""
        base = path.rpartition("/")[2]
        stem, dot, _ = base.rpartition(".")
        word = re.escape(base)
        if folder:
            pattern = rf"""["'/]{word}["'/]"""
        elif "/" not in path:  # README.md is in many tests as the name of a file they make
            pattern = rf"""\b(?:ROOT|REPO)\s*/\s*["']{word}["']"""
        else:
            pattern = rf"(?<![\w.-]){word}(?![\w-])"
            if base.endswith(".py") and stem != "__init__":
                word = re.escape(stem)
                pattern += rf"""|["']{word}["']|^\s*(?:from|import)\b.*\b{word}\b"""
        look = re.compile(pattern, re.MULTILINE)
        others = [p for p in self.same_name[base] if p != path]
        parts = path.split("/")[:-1] if others and not folder else []
        if parts:
            shares = {part: sum(part in p.split("/") for p in others) for part in parts}
            least = min(shares.values())
            mark = next(part for part in reversed(parts) if shares[part] == least)
            marked = re.compile(rf"(?<![A-Za-z0-9]){re.escape(mark)}(?![A-Za-z0-9])")
        need = base if folder or not dot else stem

        def names(text: str) -> bool:
            if need not in text or not look.search(text):
                return False
            return not parts or bool(marked.search(text))

        return names

    def users(self, names: set[str]) -> tuple[set[str], set[str]]:
        """The tests that use one of NAMES of conftest.py, and all the names that lead to them."""
        found = set(names)
        while more := {n for _, own, uses in self.shared if uses & found for n in own} - found:
            found |= more
        return {test for test, words in self.words.items() if words & found}, found

    def naming(self, path: str, folder: bool = False) -> set[str]:
        """The tests that name PATH, by themselves or through conftest.py."""
        names = self.namer(path, folder)
        found = {test for test, text in self.tests.items() if test != path and names(text)}
        shared = {name for text, own in self.shared_text if names(text) for name in own}
        return found | self.users(shared)[0] if shared else found

    def importers(self, path: str) -> list[str]:
        """The code that imports the Python file PATH. Where several files have its name, that is
        the code of its own plugin, and what also names its folder."""
        at = pathlib.PurePosixPath(path)
        if at.suffix != ".py" or at.stem == "__init__":
            return []
        only = all(name == path for name in self.same_name[at.name])
        names, own = self.namer(path), at.parts[:2]
        return [code for code, got in self.imports.items() if code != path and at.stem in got
                and (only or pathlib.PurePosixPath(code).parts[:2] == own
                     or names(self.texts[code]))]  # fmt: skip

    def of_conftest(self, before: str) -> set[str]:
        """The tests that use what conftest.py defines in another way than its text BEFORE did, or
        no longer: all of them for a fixture that every test gets, a pytest hook, or a statement
        that defines nothing. A comment is no change."""
        was = {ast.dump(node): node for node in ast.parse(before).body}
        now = {ast.dump(node): node for node, _, _ in self.shared}
        names: set[str] = set()
        for text in was.keys() ^ now.keys():
            node = was.get(text) or now[text]
            if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
                continue  # the docstring
            if not defined(node):
                return set(self.tests)
            names |= defined(node)
        tests, reached = self.users(names)
        for node in (*was.values(), *now.values()):
            decorators = map(ast.unparse, getattr(node, "decorator_list", []))
            every = any("autouse=True" in d for d in decorators)
            hook = any(name.startswith("pytest_") for name in defined(node))
            if defined(node) & reached and (every or hook):
                return set(self.tests)
        return tests

    def of(self, path: str, fork: str | None = None) -> set[str]:
        """The tests that belong to PATH. Raises Undecided when nothing says which those are."""
        if path == CONFTEST:
            if fork is None or not (self.root / path).is_file():
                return set(self.tests)
            return self.of_conftest("\0".join(git(self.root, "show", f"{fork}:{path}")))
        listed = [tests for at, tests in self.folders.items()
                  if fnmatch.fnmatchcase(path, at + "*" if at.endswith("/") else at)]  # fmt: skip
        walkers = {test for tests in listed for test in tests}
        if TEST_FILE.search(path):  # also one that is gone or has another name now
            stem = re.escape(pathlib.PurePosixPath(path).stem)
            imports = re.compile(rf"^\s*(?:from|import)\b.*\b{stem}\b", re.MULTILINE)
            importers = {name for name, text in self.tests.items() if imports.search(text)}
            return importers | walkers | ({path} & self.tests.keys())
        if EVERY in walkers:
            return set(self.tests)
        found = set(self.mapped.get(path, ())) | self.naming(path)
        if not found:
            names = self.namer(path)
            for code, text in self.texts.items():
                if code != path and not code.startswith("tests/") and names(text):
                    found |= {code} & self.tests.keys() or self.naming(code)
        for code in self.importers(path):
            found |= set(self.mapped.get(code, ())) | self.naming(code)
        at = path.rpartition("/")[0]
        while not found and at.count("/") >= 2:  # a plugin's own name is in half of the tests
            at, _, name = at.rpartition("/")
            if self.folder_names[name] == 1:
                found = self.naming(f"{at}/{name}", folder=True)
        if not found and not listed and os.path.lexists(self.root / path):
            raise Undecided(
                f"no test names {path}, nor the code that uses it. Name its tests in"
                " [tool.techne.test-changed] in pyproject.toml ([] when there are none)"
            )
        return found | walkers


def durations(root: pathlib.Path) -> dict[str, float]:
    try:
        took = json.loads((root / DURATIONS).read_text())
        if not all(math.isfinite(seconds) for seconds in took.values()):
            raise ValueError("a time is not a number")
    except FileNotFoundError:
        return {}
    except (ValueError, TypeError, AttributeError) as exc:
        raise Undecided(f"{DURATIONS} cannot be read: {exc}") from exc
    return took


def record(results: pathlib.Path, root: pathlib.Path) -> int:
    """Write durations.json from the JUnit files in RESULTS; a file they do not have keeps its
    time."""
    took: dict[str, float] = collections.defaultdict(float)
    for path in results.rglob("*.xml"):
        for case in ET.parse(path).iter("testcase"):
            parts = (case.get("classname") or "").split(".")
            at = next((i for i, part in enumerate(parts) if part.startswith("test_")), None)
            if at is not None:
                took["/".join(parts[: at + 1]) + ".py"] += float(case.get("time") or 0)
    if not took:
        print(f"no test results in {results}", file=sys.stderr)
        return 2
    kept = {**durations(root), **{name: round(s, 1) for name, s in took.items()}}
    kept = {name: kept[name] for name in sorted(kept) if (root / name).is_file()}
    (root / DURATIONS).write_text(json.dumps(kept, indent=0) + "\n")
    print(f"{len(took)} files timed, {sum(took.values()):.0f} s in all")
    return 0


def workers() -> int:
    """As the Makefile counts them."""
    given = os.environ.get("PYTEST_WORKERS", "").strip()
    cpus = getattr(os, "sched_getaffinity", lambda _: range(os.cpu_count() or 1))(0)
    return max(1, int(given)) if given.isdigit() else len(cpus)


def estimate(seconds: Iterable[float], count: int) -> float:
    return START + sum(seconds) * (SLOWER if count > 1 else 1) / count


def split(took: dict[str, float], parts: int) -> list[list[str]]:
    """The files in PARTS lists that take about as long as each other, the same ones each time."""
    lists: list[list[str]] = [[] for _ in range(parts)]
    for name in sorted(took, key=lambda n: (-took[n], n)):
        min(lists, key=lambda part: sum(took[n] for n in part)).append(name)
    return [sorted(part) for part in lists]


def short(names: Iterable[str]) -> str:
    return " ".join(sorted(n.removeprefix("tests/").removesuffix(".py") for n in names))


def run(tests: list[str], root: pathlib.Path, limit: float) -> int:
    """`make test-unit` on TESTS; its process group is ended at LIMIT, or when this is stopped."""
    argv = ["make", "-s", "test-unit", f"TEST_FILES={' '.join(tests)}"]
    # Of the make that started this, and flags that could make the run test less than it says.
    outer = ("MAKEFLAGS", "GNUMAKEFLAGS", "MFLAGS", "MAKELEVEL", "PYTEST_ARGS", "PYTEST_ADDOPTS")
    env = {k: v for k, v in os.environ.items() if k not in outer}
    ends = (signal.SIGTERM, signal.SIGHUP)
    before = [signal.signal(sent, lambda sent, _: sys.exit(128 + sent)) for sent in ends]
    proc = subprocess.Popen(argv, cwd=root, env=env, start_new_session=True)
    try:
        return 0 if proc.wait(timeout=limit) == 0 else 1
    except subprocess.TimeoutExpired:
        with contextlib.suppress(subprocess.TimeoutExpired, ProcessLookupError):
            os.killpg(proc.pid, signal.SIGINT)  # pytest then cleans up after its tests
            proc.wait(timeout=GRACE)
        print(
            f"\nSTOPPED after {limit:.0f} s: not all of these tests ran. The PC may be busy: run"
            " the command again, or in more parts, such as PART=1/4 to PART=4/4",
            file=sys.stderr,
        )
        return 4
    finally:
        for sent in ends:  # a second signal would cut the next line short
            signal.signal(sent, signal.SIG_IGN)
        mutation.kill_group(proc)
        for sent, handler in zip(ends, before, strict=True):
            signal.signal(sent, handler)


def main(argv: list[str] | None = None, root: pathlib.Path = ROOT) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").partition("\n")[0])
    parser.add_argument("--base", default="origin/main")
    parser.add_argument("--part", default="", metavar="I/N", help="run the Ith of N parts")
    parser.add_argument("--list", action="store_true", help="say what would run, and stop")
    parser.add_argument("--record", type=pathlib.Path, metavar="DIR")
    args = parser.parse_args(argv)
    if args.record:
        return record(args.record, root)
    part = re.fullmatch(r"([1-9]\d*)/([1-9]\d*)", args.part)
    if args.part and (not part or int(part[1]) > int(part[2])):
        parser.error(f"--part {args.part}: want I/N, such as 1/3")
    began = time.monotonic()
    why: dict[str, list[str]] = collections.defaultdict(list)
    undecided, gone = [], []
    try:
        fork, changed = changes(args.base, root)
        selection, known = Selection(root), durations(root)
        for path in changed:
            try:
                tests = selection.of(path, fork)
                for test in tests:
                    why[test].append(path)
                if not tests and not os.path.lexists(root / path):
                    gone.append(path)
            except Undecided as exc:
                undecided.append(str(exc))
    except (Undecided, SyntaxError, subprocess.CalledProcessError) as exc:
        undecided.append(str(exc))
    if undecided:
        print("FAIL: cannot tell which tests to run:", *undecided, sep="\n  ", file=sys.stderr)
        return 2
    print(f"{len(changed)} files differ from {args.base} ({fork[:9]})")
    count = workers()
    took = {test: known.get(test, UNKNOWN) for test in why}
    needed = estimate(took.values(), count)
    print(f"left to CI, which runs every test: {short(selection.tests.keys() - why) or 'none'}")
    if gone:
        print(f"gone, and no test names them: {' '.join(gone)}")
    if not why:
        print("no test belongs to them")
        return 0
    alone = sorted(test for test in took if estimate([took[test]], count) > LIMIT)
    for test in alone:
        print(
            f"NOT RUN, too long for one command with {count} workers: {test}, about"
            f" {estimate([took.pop(test)], count):.0f} s. CI runs it",
            file=sys.stderr,
        )
    chosen = sorted(took)
    if part:
        chosen = split(took, int(part[2]))[int(part[1]) - 1]
        rest = took.keys() - set(chosen)
        print(f"in the other parts: {short(rest) or 'none'}")
        needed = estimate((took[test] for test in chosen), count)
    if needed > FITS and len(chosen) > 1:
        parts = int(part[2]) + 1 if part else 2
        while parts < len(took) and any(
            len(names) > 1 and estimate((took[n] for n in names), count) > FITS
            for names in split(took, parts)
        ):
            parts += 1
        print(
            f"TOO BIG for one command: {len(chosen)} test files, about {needed:.0f} s with {count}"
            " workers. Nothing ran. Run each of these by itself:",
            file=sys.stderr,
        )
        for i in range(parts):
            print(f"  make test-changed PART={i + 1}/{parts}", file=sys.stderr)
        return 3
    print(f"run now, about {math.ceil(needed)} s with {count} workers:")
    for test in chosen:
        reasons = why[test]
        more = f" and {len(reasons) - 2} more" if len(reasons) > 2 else ""
        print(f"  {test} ({took[test]:.0f} s): {', '.join(reasons[:2])}{more}")
    sys.stdout.flush()
    code = 0
    if chosen and not args.list:
        code = run(chosen, root, LIMIT - (time.monotonic() - began))
    return code or (3 if alone else 0)


if __name__ == "__main__":
    sys.exit(main())
