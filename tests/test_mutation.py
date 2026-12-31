"""Tests for scripts/mutation.py, the mutation runner for hooks that tests run as subprocesses."""

from __future__ import annotations

import ast
import hashlib
import importlib.util
import json
import os
import pathlib
import re
import shutil
import signal
import stat
import subprocess
import sys
import textwrap
import time
from collections.abc import Iterable

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("techne_mutation", ROOT / "scripts" / "mutation.py")
assert spec and spec.loader
mutation = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = mutation  # dataclasses look their module up while it loads
spec.loader.exec_module(mutation)


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("plugins.phylax.hooks.git_checks.x_parse_git__mutmut_3", "parse_git"),
        ("plugins.phylax.hooks.git_checks.xǁGuardsǁcheck_commit__mutmut_12", "Guards.check_commit"),
        ("hooks.guard.x_main__mutmut_1", "main"),
        ("hooks.guard.x__private__mutmut_2", "_private"),
    ],
)
def test_qualname_reads_mutmut_names(name, expected):
    assert mutation.qualname(name) == expected


def test_function_spans_cover_functions_methods_and_decorators():
    source = textwrap.dedent(
        """\
        import functools

        @functools.cache
        def a():
            return 1

        class C:
            def m(self):
                def inner():
                    return 2
                return inner()

        def b():
            pass
        """
    )
    assert mutation.function_spans(source) == {"a": (3, 5), "C.m": (8, 11), "b": (13, 14)}


def _git(repo: pathlib.Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
        check=True,
        capture_output=True,
        env={**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"},
    )


def test_changed_functions_are_the_ones_whose_lines_changed(tmp_path):
    (tmp_path / "m.py").write_text("def a():\n    return 1\n\n\ndef b():\n    return 2\n")
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-qm", "init")
    assert mutation.changed_functions("HEAD", "m.py", tmp_path) == set()
    (tmp_path / "m.py").write_text("def a():\n    return 1\n\n\ndef b():\n    return 3\n")
    assert mutation.changed_functions("HEAD", "m.py", tmp_path) == {"b"}
    (tmp_path / "new.py").write_text("def c():\n    pass\n")
    assert mutation.changed_functions("HEAD", "new.py", tmp_path) is None


def test_the_score_counts_timeouts_as_detected_and_equivalents_out():
    def r(status):
        return mutation.Result("m.x_f__mutmut_1", "m.py", "f", status, "k" * 64, 1.0, 1)

    table = mutation.score_table(
        [r("killed"), r("killed"), r("survived"), r("timeout"), r("equivalent")]
    )
    assert "| `m.py` | 5 | 2 | 1 | 1 | 1 | 75.0% |" in table
    assert "Survivors" in table and "m.x_f__mutmut_1" in table


def test_the_configured_modules_and_their_tests_exist():
    config = mutation.load_config()
    assert config
    for module, tests in config.items():
        assert (ROOT / module).is_file(), module
        assert tests and all((ROOT / t.split("::")[0]).is_file() for t in tests), module


# Tests that only measure hook speed rather than checking hook behavior.
NON_MUTATION_TESTS = {"tests/test_bench.py", "tests/test_hook_latency.py"}
_RUNNER_CALLS = {"run", "Popen", "run_path", "spec_from_file_location", "_load", "run_hook_handler"}


def _referenced_mapped_modules(source: str, mapped: Iterable[str]) -> set[str]:
    """Return the mapped module paths imported, loaded, or executed by SOURCE."""
    modules = list(mapped)
    by_stem = {pathlib.Path(m).stem: m for m in modules}
    by_file = {pathlib.Path(m).name: m for m in modules}
    by_dotted = {m[:-3].replace("/", "."): m for m in modules}
    by_path = set(modules)
    tree = ast.parse(source)
    found: set[str] = set()
    has_runner = False

    def resolve_name(name: str) -> None:
        if name in by_stem:
            found.add(by_stem[name])
        elif name in by_dotted:
            found.add(by_dotted[name])

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                resolve_name(alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module:
            resolve_name(node.module)
            for alias in node.names:
                resolve_name(f"{node.module}.{alias.name}")
        elif isinstance(node, ast.Call):
            fn = node.func
            name = (
                fn.id
                if isinstance(fn, ast.Name)
                else fn.attr
                if isinstance(fn, ast.Attribute)
                else ""
            )
            if name == "load_phylax_hooks":
                for arg in node.args[1:]:
                    if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                        resolve_name(arg.value)
            elif name == "import_module" and node.args:
                arg0 = node.args[0]
                if isinstance(arg0, ast.Constant) and isinstance(arg0.value, str):
                    resolve_name(arg0.value)
            if name in _RUNNER_CALLS:
                has_runner = True
        elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
            if isinstance(node.right, ast.Constant) and isinstance(node.right.value, str):
                if node.right.value in by_file:
                    found.add(by_file[node.right.value])
                elif node.right.value in by_path:
                    found.add(node.right.value)

    if has_runner:
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                text = node.value
                for fname, mod in by_file.items():
                    stem = fname[:-3]
                    if not text.startswith("plugins/") and re.search(
                        rf"(?<![\w/.-]){re.escape(fname)}\b", text
                    ):
                        found.add(mod)
                    elif re.search(rf"\b(?:import|from)\s+{re.escape(stem)}\b", text):
                        found.add(mod)
    return found


def test_every_test_that_imports_or_runs_a_mapped_module_is_mapped():
    # A static check of the module each test names. A module reached only through another one
    # (git_guards.py importing git_options.py), a conftest fixture or a script the test runs
    # (board.py importing project_board.py) is not seen: list such a test by hand.
    config = mutation.load_config()
    listed = {m: {t.split("::")[0] for t in tests} for m, tests in config.items()}
    missing: list[tuple[str, str]] = []
    for path in sorted((ROOT / "tests").rglob("test_*.py")):
        rel = path.relative_to(ROOT).as_posix()
        if rel in NON_MUTATION_TESTS or rel.startswith("tests/bench/"):
            continue
        for module in sorted(_referenced_mapped_modules(path.read_text(), config)):
            if rel not in listed[module]:
                missing.append((rel, module))
    assert not missing, (
        "Tests exercising mapped modules must be listed in [tool.techne.mutation] in "
        f"pyproject.toml: {missing}"
    )


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("import guard\n", {"hooks/guard.py"}),
        ("from hooks.guard import check\n", {"hooks/guard.py"}),
        ('load_phylax_hooks(monkeypatch, "guard")\n', {"hooks/guard.py"}),
        ('importlib.import_module("guard")\n', {"hooks/guard.py"}),
        ('HOOK = ROOT / "hooks" / "guard.py"\n', {"hooks/guard.py"}),
        ('HOOK = ROOT / "hooks/guard.py"\n', {"hooks/guard.py"}),
        ('subprocess.run(["python3", str(p)])\nSCRIPT = "guard.py"\n', {"hooks/guard.py"}),
        ('subprocess.run(["python3", "-c", "import guard"])\n', {"hooks/guard.py"}),
        ('PATHS = ["hooks/guard.py"]\n', set()),
    ],
)
def test_referenced_mapped_modules_detects_imports_loads_and_runs(source, expected):
    assert _referenced_mapped_modules(source, ["hooks/guard.py"]) == expected


def test_mutmut_is_the_version_generate_was_written_for():
    import mutmut

    assert mutmut.__version__ == mutation.MUTMUT_VERSION


TOY_HOOK = """\
import sys


def refuses(command):
    return "rm -rf /" in command


def unreached(x):
    return x + 1


def main():
    return 2 if refuses(sys.stdin.read()) else 0


if __name__ == "__main__":
    sys.exit(main())
"""

TOY_TEST = """\
import os
import pathlib
import subprocess
import sys

HOOK = pathlib.Path(__file__).resolve().parent.parent / "hooks" / "guard.py"


def run(text):
    return subprocess.run([sys.executable, str(HOOK)], input=text, text=True, env=dict(os.environ))


def test_refuses_only_the_wipe():
    assert run("rm -rf /").returncode == 2
    assert run("ls").returncode == 0
"""


@pytest.fixture
def toy(tmp_path):
    """A repo whose one hook is tested only through a subprocess, as techne's are."""
    repo = tmp_path / "toy"
    (repo / "hooks").mkdir(parents=True)
    (repo / "tests").mkdir()
    (repo / "hooks" / "guard.py").write_text(TOY_HOOK)
    (repo / "tests" / "test_guard.py").write_text(TOY_TEST)
    (repo / "pyproject.toml").write_text(
        '[tool.pytest.ini_options]\ntestpaths = ["tests"]\n\n'
        '[tool.techne.mutation]\n"hooks/guard.py" = ["tests/test_guard.py"]\n'
    )
    _git(repo, "init", "-q")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "init")
    return repo


def test_a_subprocess_test_kills_the_mutants_it_reaches(toy, tmp_path):
    out = tmp_path / "results.json"
    code = mutation.main(["--root", str(toy), "--workers", "2", "--out", str(out)])
    results = mutation.read_results(out).results
    by_function: dict[str, set[str]] = {}
    for r in results:
        by_function.setdefault(r.function, set()).add(r.status)
    assert by_function["refuses"] == {"killed"}
    assert by_function["main"] == {"killed"}
    # Nothing calls unreached(): its mutants run against all of the module's tests and survive.
    assert by_function["unreached"] == {"survived"}
    assert code == 1


def test_an_equivalent_survivor_is_listed_and_does_not_fail(toy, tmp_path, capsys):
    out = tmp_path / "results.json"
    mutation.main(["--root", str(toy), "--workers", "1", "--out", str(out)])
    survivors = [r for r in mutation.read_results(out).results if r.status == "survived"]
    (toy / "mutation").mkdir()
    (toy / "mutation" / "equivalent.toml").write_text(
        "".join(f'[[mutant]]\nhash = "{r.key}"\nwhy = "nothing calls it"\n\n' for r in survivors)
    )
    with (toy / "mutation" / "equivalent.toml").open("a") as f:
        f.write('[[mutant]]\nhash = "abc"\nwhy = "gone"\n')
    capsys.readouterr()
    assert mutation.main(["--root", str(toy), "--workers", "1", "--out", str(out)]) == 0
    ran = mutation.read_results(out)
    assert {r.status for r in ran.results if r.function == "unreached"} == {"equivalent"}
    assert capsys.readouterr().out.partition(UNUSED)[2].count("- `") == 1 and ran.shard == "1/1"


UNUSED = "Entries of mutation/equivalent.toml that excused no survivor"


def test_the_entries_that_excuse_no_survivor_are_the_unused_ones():
    def r(status, key):
        return mutation.Result("m.x_f__mutmut_1", "m.py", "f", status, key, 1.0, 1)

    ran = [r("equivalent", "in use"), r("killed", "killed"), r("timeout", "timeout")]
    listed = dict.fromkeys(("in use", "killed", "timeout", "gone"), "why")
    assert list(mutation.unused_entries(ran, listed)) == ["killed", "timeout", "gone"]


@pytest.mark.parametrize(
    ("shards", "complete", "named"),
    [
        (["1/2", "2/2"], True, True),
        (["1/2", "2/2"], False, False),
        (["1/2"], True, False),
        (["1/2", "1/2"], True, False),  # one shard, named twice
        (["", ""], True, False),
    ],
)
def test_only_the_merge_of_every_shard_names_the_unused_entries(
    tmp_path, capsys, shards, complete, named
):
    (tmp_path / "mutation").mkdir()
    (tmp_path / "mutation" / "equivalent.toml").write_text(
        '[[mutant]]\nhash = "abc"\nwhy = "gone"\n'
    )
    files = []
    for n, shard in enumerate(shards):
        files.append(str(tmp_path / f"{n}.json"))
        row = mutation.Result(**_sample_result_dict())
        mutation.write_results(
            pathlib.Path(files[-1]), [row], planned=1, complete=complete or n == 0, shard=shard
        )
    mutation.main(["--root", str(tmp_path), "--report-only", "--merge", *files])
    said = capsys.readouterr().out.partition(UNUSED)[2]
    assert ("- `abc` gone" in said) is named, said


def test_a_run_folder_is_private_and_its_random_part_spells_no_word(tmp_path, monkeypatch):
    monkeypatch.setattr(mutation.tempfile, "tempdir", str(tmp_path))
    env = mutation.pytest_env(ROOT)
    folder = pathlib.Path(env["TMPDIR"]).parent
    assert re.fullmatch(r"mutation-run-[0-9a-f]{8}", folder.name) and folder.parent == tmp_path
    assert stat.S_IMODE(folder.stat().st_mode) == 0o700


def test_no_entry_is_called_unused_while_a_mutant_is_unjudged():
    error = mutation.Result("m.x_f__mutmut_1", "m.py", "f", "error", "k", 1.0, 1)
    assert mutation.unused_entries([error], {"gone": "why"}) == {}
    assert mutation.unused_entries([], {"gone": "why"}) == {"gone": "why"}


def test_changed_since_runs_only_the_changed_functions(toy, tmp_path):
    hook = toy / "hooks" / "guard.py"
    hook.write_text(
        hook.read_text().replace('"rm -rf /" in command', '"rm -rf /" in command.strip()')
    )
    out = tmp_path / "results.json"
    mutation.main(["--root", str(toy), "--changed-since", "HEAD", "--out", str(out)])
    ran = mutation.read_results(out)
    assert {r.function for r in ran.results} == {"refuses"} and ran.shard == ""


def test_a_recorded_checksum_does_not_kill(toy, tmp_path):
    # The shipped checksums follow each mutant and are put back: this test passes for all of them.
    hook, sums = toy / "hooks" / "guard.py", toy / "hooks.sha256"
    line = hashlib.sha256(hook.read_bytes()).hexdigest() + "  guard.py\n"
    sums.write_text(line)
    (toy / "tests" / "test_guard.py").write_text(
        "import hashlib, pathlib\nROOT = pathlib.Path(__file__).resolve().parent.parent\n\n\n"
        "def test_shipped():\n    data = (ROOT / 'hooks/guard.py').read_bytes()\n"
        "    assert hashlib.sha256(data).hexdigest() in (ROOT / 'hooks.sha256').read_text()\n"
    )
    out = tmp_path / "results.json"
    mutation.main(["--root", str(toy), "--workers", "1", "--out", str(out), "--report-only"])
    results = mutation.read_results(out).results
    assert len(results) > 1 and {r.status for r in results} == {"survived"}
    before = b"x = 1\n"
    held = mutation.record_checksum(toy, hook.read_bytes(), before)
    assert held == {sums: line}
    assert sums.read_text() == hashlib.sha256(before).hexdigest() + "  guard.py\n"


def test_red_unmutated_tests_stop_the_run(toy):
    (toy / "tests" / "test_guard.py").write_text(TOY_TEST.replace("== 2", "== 9"))
    with pytest.raises(SystemExit, match="did not pass") as stopped:
        mutation.main(["--root", str(toy), "--workers", "1"])
    assert "test_refuses_only_the_wipe" in str(stopped.value)  # the log names what failed


def test_the_scratch_copy_leaves_the_repo_untouched(toy):
    before = {p: p.read_bytes() for p in toy.rglob("*") if p.is_file() and ".git" not in p.parts}
    mutation.main(["--root", str(toy), "--workers", "2"])
    after = {p: p.read_bytes() for p in toy.rglob("*") if p.is_file() and ".git" not in p.parts}
    assert after == before
    assert not (toy / "mutants").exists()


def test_the_tracer_records_a_subprocess_under_the_running_test(tmp_path):
    hook = tmp_path / "h.py"
    hook.write_text("def f():\n    return 1\n\nf()\n")
    out = tmp_path / "trace"
    out.mkdir()
    env = {
        **os.environ,
        "PYTHONPATH": str(mutation.TRACE),
        "MUTATION_TRACE_DIR": str(out),
        "MUTATION_TRACE_FILES": str(hook.resolve()),
        "MUTATION_TEST_ID": "tests/t.py::test_x",
    }
    subprocess.run([sys.executable, str(hook)], env=env, check=True)
    (line,) = "".join(p.read_text() for p in out.glob("*.jsonl")).splitlines()
    row = json.loads(line)
    assert row["test"] == "tests/t.py::test_x"
    assert [str(hook.resolve()), "f"] in row["hits"]


def test_the_tracer_does_nothing_unless_asked(tmp_path):
    proc = subprocess.run(
        [sys.executable, "-c", "import sitecustomize; print(sitecustomize._tool)"],
        env={**os.environ, "PYTHONPATH": str(mutation.TRACE)},
        capture_output=True,
        text=True,
        check=True,
    )
    assert proc.stdout.strip() == "None"
    assert shutil.which("git")


def test_merge_combines_shards_and_report_only_exits_zero(tmp_path, capsys):
    def r(name, status):
        return {
            "name": name,
            "module": "m.py",
            "function": "f",
            "status": status,
            "key": "k" * 64,
            "seconds": 1.0,
            "tests": 1,
        }

    def finished(row):  # a complete file, so the exit below is the survivor's alone
        return [{"planned": 1}, row, {"complete": True, "planned": 1, "results": 1, "outside": 0}]

    one, two = tmp_path / "1.json", tmp_path / "2.json"
    one.write_text(json.dumps(finished(r("m.x_f__mutmut_1", "killed"))))
    two.write_text(json.dumps(finished(r("m.x_f__mutmut_2", "survived"))))
    summary = tmp_path / "summary.md"
    assert mutation.main(["--merge", str(one), str(two), "--summary", str(summary)]) == 1
    assert "| `m.py` | 2 | 1 | 1 | 0 | 0 | 50.0% |" in summary.read_text()
    assert mutation.main(["--merge", str(one), str(two), "--report-only"]) == 0
    capsys.readouterr()


@pytest.mark.parametrize("ends", ["passes", "times out"])
def test_a_run_leaves_no_process_behind(tmp_path, ends):
    # A mutant that loops does so in a hook process the test started; when the run ends, by
    # its own exit or by the timeout, every process it started is gone.
    pidfile = tmp_path / "child.pid"
    (tmp_path / "test_spawn.py").write_text(
        textwrap.dedent(
            f"""
            import pathlib, subprocess, sys, time

            def test_spawn():
                child = subprocess.Popen([sys.executable, "-c", "while True: pass"])
                pathlib.Path({str(pidfile)!r}).write_text(str(child.pid))
                if {ends == "times out"!r}:
                    time.sleep(60)
            """
        )
    )
    status, _, _ = mutation.run_tests(tmp_path, ["test_spawn.py"], 5)
    assert status == ("passed" if ends == "passes" else "timeout")
    pid = int(pidfile.read_text())
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


def test_every_process_a_run_starts_is_held_to_the_memory_limit(tmp_path):
    # A mutant that allocates without end runs in a hook process the test started; the data
    # limit must reach it there, not only pytest. Read back, never exercised: a mutant here
    # would allocate for real.
    seen = tmp_path / "limit"
    (tmp_path / "test_child.py").write_text(
        textwrap.dedent(
            f"""
            import subprocess, sys

            def test_child():
                code = "import resource; print(resource.getrlimit(resource.RLIMIT_DATA)[0])"
                out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
                open({str(seen)!r}, "w").write(out.stdout)
            """
        )
    )
    status, _, _ = mutation.run_tests(tmp_path, ["test_child.py"], 30)
    assert status == "passed"
    assert int(seen.read_text()) == mutation.MEMORY_LIMIT_KB * 1024


@pytest.mark.parametrize(("confirm", "runs"), [(True, 2), (False, 1)])
def test_no_confirm_skips_the_rerun_of_a_survivor(toy, monkeypatch, confirm, runs):
    calls = []

    def fake_run_tests(worker, tests, budget, extra=None):
        calls.append(tests)
        return "passed", 0.1, ""

    monkeypatch.setattr(mutation, "run_tests", fake_run_tests)
    names = mutation.generate(toy, ["hooks/guard.py"])
    name = next(n for n in names if "x_refuses" in n)
    everything = ["tests/test_guard.py"]
    out = mutation.run_mutant(
        toy,
        name,
        "hooks/guard.py",
        "refuses",
        ["tests/test_guard.py::test_x"],
        everything,
        5,
        confirm,
    )
    assert out.status == "survived" and len(calls) == runs
    assert out.tests == (1 if not confirm else len(everything))
    assert out.limit == (5 * 3 if confirm else 5)  # the limit of the run that decided
    assert (toy / "hooks" / "guard.py").read_text() == TOY_HOOK


def test_the_weekly_full_run_does_not_confirm_and_the_pull_request_run_does():
    workflow = (ROOT / ".github" / "workflows" / "mutation.yml").read_text()
    changed, full = workflow.split("\n  changed:", 1)[1].split("\n  full:", 1)
    assert "--no-confirm" not in changed and "--no-confirm" in full


def _toy_repo(tmp_path: pathlib.Path, hook: str, test: str) -> pathlib.Path:
    repo = tmp_path / "toy"
    (repo / "hooks").mkdir(parents=True)
    (repo / "tests").mkdir()
    (repo / "hooks" / "guard.py").write_text(hook)
    (repo / "tests" / "test_guard.py").write_text(test)
    (repo / "pyproject.toml").write_text(
        '[tool.pytest.ini_options]\ntestpaths = ["tests"]\n\n'
        '[tool.techne.mutation]\n"hooks/guard.py" = ["tests/test_guard.py"]\n'
    )
    _git(repo, "init", "-q")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "init")
    return repo


TIGHT_HOOK = """\
import sys


class G:
    def check(self, command: str, limit: int = 3) -> bool:
        return len(command) > limit and "rm" in command


# research(2026-11): a comment directly above a wrapped signature
def resolve(
    command: str,
    extra: str = "",
) -> bool:
    return G().check(command + extra, 2)


def main():
    return 2 if resolve(sys.stdin.read()) else 0


if __name__ == "__main__":
    sys.exit(main())
"""


def test_every_mutant_of_a_function_gets_its_own_key(tmp_path):
    # A comment directly above a wrapped def, or a method right after its class line, must not
    # make every mutant of that function hash to the signature alone, or one equivalent.toml
    # entry would hide them all.
    repo = _toy_repo(tmp_path, TIGHT_HOOK, TOY_TEST.replace("rm -rf /", "rm -rf /x"))
    out = tmp_path / "results.json"
    mutation.main(["--root", str(repo), "--workers", "1", "--out", str(out), "--report-only"])
    results = mutation.read_results(out).results
    for function in ("resolve", "G.check"):
        mine = [r for r in results if r.function == function]
        assert len(mine) > 1 and len({r.key for r in mine}) == len(mine), function
        assert all(r.diff.startswith("-") and "\n+" in r.diff for r in mine)


@pytest.mark.parametrize(
    "path", ["/etc/hostname", "../outside.py", "hooks/../../x.py", "link/v.py", "", "."]
)
def test_a_configured_path_outside_the_tree_is_refused(tmp_path, path):
    # mutmut writes mutants/<module> and a run writes each mutant into <scratch>/<module>; a
    # path that leaves the tree would have them overwrite a real file.
    repo = tmp_path / "repo"
    repo.mkdir()
    (tmp_path / "elsewhere").mkdir()
    (repo / "link").symlink_to(tmp_path / "elsewhere")
    for table in (f'"{path}" = ["tests/t.py"]', f'"hooks/g.py" = ["{path}"]'):
        (repo / "pyproject.toml").write_text(f"[tool.techne.mutation]\n{table}\n")
        with pytest.raises(SystemExit, match="not inside"):
            mutation.load_config(repo)


ORDER_TEST = """\
import os
import pathlib
import subprocess
import sys

HOOK = pathlib.Path(__file__).resolve().parent.parent / "hooks" / "guard.py"
STATE = {}


def test_a_setup():
    STATE["ready"] = True


def test_b_needs_a():
    assert STATE.get("ready")
    subprocess.run([sys.executable, str(HOOK)], input="ls", text=True, env=dict(os.environ))
"""


def test_a_subset_that_fails_on_its_own_does_not_kill(tmp_path):
    # test_b reaches the hook but asserts nothing about it, and passes only after test_a: run
    # alone, as the traced subset, it fails whatever the mutant, so its failure kills nothing.
    repo = _toy_repo(tmp_path, TOY_HOOK, ORDER_TEST)
    out = tmp_path / "results.json"
    mutation.main(["--root", str(repo), "--workers", "1", "--out", str(out), "--report-only"])
    results = mutation.read_results(out).results
    assert results and {r.status for r in results} == {"survived"}


@pytest.mark.parametrize(
    ("body", "status"),
    [("def test_x():\n    pass\n", "passed"), ("def test_x():\n    assert 0\n", "failed"),
     ("import nonexistent_module_x\n", "failed"), ("x = 1\n", "error")],
)  # fmt: skip
def test_only_a_test_failure_or_a_broken_import_counts_as_failed(tmp_path, body, status):
    (tmp_path / "test_one.py").write_text(body)
    assert mutation.run_tests(tmp_path, ["test_one.py"], 30)[0] == status


@pytest.mark.parametrize(
    ("ending", "status"),
    [("", "passed"), ("assert False", "failed"), ("time.sleep(60)", "timeout")],
)
def test_a_run_leaves_nothing_in_the_temporary_folder(tmp_path, monkeypatch, ending, status):
    temporary = tmp_path / "T"
    temporary.mkdir()
    monkeypatch.setattr(mutation.tempfile, "tempdir", str(temporary))
    monkeypatch.setenv("TMPDIR", str(temporary))
    (tmp_path / "test_one.py").write_text(
        f"import tempfile, time\ndef test_one(tmp_path):\n    tempfile.mkdtemp()\n    {ending}\n"
    )
    assert mutation.run_tests(tmp_path, ["test_one.py"], 3)[0] == status
    assert list(temporary.iterdir()) == []


def test_changed_since_counts_only_mutants_on_changed_lines(toy, tmp_path):
    # As cargo-mutants' --in-diff: a survivor on an untouched line of a changed function stays
    # the weekly run's, so a pull request answers only for the lines it wrote.
    hook = toy / "hooks" / "guard.py"
    hook.write_text(
        hook.read_text().replace(
            "def unreached(x):\n    return x + 1",
            "def unreached(x):\n    y = x * 2\n    return x + 1",
        )
    )
    out = tmp_path / "results.json"
    mutation.main(["--root", str(toy), "--changed-since", "HEAD", "--out", str(out)])
    results = mutation.read_results(out).results
    assert results and {r.function for r in results} == {"unreached"}
    assert all("y = x" in r.diff for r in results), [r.diff for r in results]


def _two_file_repo(tmp_path: pathlib.Path, files: dict[str, str], order: list[str]) -> pathlib.Path:
    repo = tmp_path / "toy"
    (repo / "hooks").mkdir(parents=True)
    (repo / "tests").mkdir()
    (repo / "hooks" / "guard.py").write_text(TOY_HOOK)
    for name, body in files.items():
        (repo / "tests" / name).write_text(body)
    (repo / "pyproject.toml").write_text(
        '[tool.pytest.ini_options]\ntestpaths = ["tests"]\n\n'
        f'[tool.techne.mutation]\n"hooks/guard.py" = {json.dumps(order)}\n'
    )
    _git(repo, "init", "-q")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "init")
    return repo


REACH_ONLY = """\
import os
import pathlib
import subprocess
import sys

HOOK = pathlib.Path(__file__).resolve().parent.parent / "hooks" / "guard.py"


def test_reach():
    subprocess.run([sys.executable, str(HOOK)], input="ls", text=True, env=dict(os.environ))


def test_needs_a():
    assert os.environ.get("TOY_READY")
"""


def test_a_kill_by_the_confirming_rerun_must_pass_unmutated(tmp_path):
    # The trace runs the test files sorted (a, then b); the confirming rerun runs them in their
    # configured order (b, then a), where test_needs_a fails whatever the mutant. Nothing
    # asserts on the hook, so a kill here would be false: the run stops and says why.
    repo = _two_file_repo(
        tmp_path,
        {
            "test_b.py": REACH_ONLY,
            "test_a.py": "import os\n\n\ndef test_set():\n    os.environ['TOY_READY'] = '1'\n",
        },
        ["tests/test_b.py", "tests/test_a.py"],
    )
    with pytest.raises(SystemExit, match="do not pass unmutated") as stopped:
        mutation.main(["--root", str(repo), "--workers", "1", "--report-only"])
    assert "test_needs_a" in str(stopped.value)


def test_a_mutmut_failure_says_what_mutmut_said(toy, monkeypatch):
    monkeypatch.setattr(mutation, "MUTMUT_VERSION", "0.0.0")
    with pytest.raises(mutation.StepFailed, match="AssertionError"):
        mutation.generate(toy, ["hooks/guard.py"])


def test_a_mutant_that_cannot_be_applied_is_an_error_with_its_reason(toy):
    names = mutation.generate(toy, ["hooks/guard.py"])
    assert names
    status, _, ran, _, diff, decided, _, why = mutation.run_mutant(
        toy,
        "hooks.guard.x_refuses__mutmut_99999",
        "hooks/guard.py",
        "refuses",
        [],
        ["tests/test_guard.py"],
        5,
    )
    assert status == "error" and "mutmut" in why and ran == 0 and decided == [] and diff == ""
    assert (toy / "hooks" / "guard.py").read_text() == TOY_HOOK
    error = mutation.Result("m", "hooks/guard.py", "refuses", status, "", 0.0, 0, reason=why)
    table = mutation.score_table([error])
    assert "Errors" in table and why.splitlines()[0] in table
    assert mutation.report([error], None, True) == 1


def test_a_changed_since_ref_that_names_no_commit_stops_the_run(toy):
    with pytest.raises(mutation.StepFailed, match="rev-parse"):
        mutation.main(["--root", str(toy), "--changed-since", "no-such-ref"])


def test_the_tracer_counts_what_a_fixture_reaches_in_its_teardown(tmp_path):
    hook = tmp_path / "h.py"
    hook.write_text("def f():\n    return 1\n\nf()\n")
    (tmp_path / "test_fx.py").write_text(
        textwrap.dedent(
            f"""
            import os, subprocess, sys
            import pytest

            @pytest.fixture
            def cleanup():
                yield
                subprocess.run([sys.executable, {str(hook)!r}], check=True, env=dict(os.environ))

            def test_x(cleanup):
                pass
            """
        )
    )
    out = tmp_path / "trace"
    out.mkdir()
    extra = {
        "PYTHONPATH": str(mutation.TRACE),
        "MUTATION_TRACE_DIR": str(out),
        "MUTATION_TRACE_FILES": str(hook.resolve()),
    }
    status, _, said = mutation.run_tests(
        tmp_path, ["-p", "mutation_trace_plugin", "test_fx.py"], 60, extra
    )
    assert status == "passed", said
    rows = [json.loads(line) for p in out.glob("*.jsonl") for line in p.read_text().splitlines()]
    assert any(
        r["test"] == "test_fx.py::test_x" and [str(hook.resolve()), "f"] in r["hits"] for r in rows
    ), rows


SLEEPER_TEST = """\
import os
import pathlib
import subprocess
import sys
import time

HOOK = pathlib.Path(__file__).resolve().parent.parent / "hooks" / "guard.py"


def test_refuses_only_the_wipe():
    if bool(os.environ.get("MUTATION_TRACE_DIR")) == {in_trace}:
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"])
        pathlib.Path({pidfile!r}).write_text(str(child.pid))
        time.sleep(600)
    run = lambda text: subprocess.run([sys.executable, str(HOOK)], input=text, text=True)
    assert run("rm -rf /").returncode == 2
    assert run("ls").returncode == 0
"""


@pytest.mark.parametrize("phase", ["trace", "mutants"])
def test_sigterm_kills_every_test_process_and_removes_the_scratch_copy(tmp_path, phase):
    # `timeout` stops a run with SIGTERM, which a test run's own session never receives: the
    # runner kills each test run's group itself and leaves by SystemExit, so cleanup runs.
    pidfile = tmp_path / "child.pid"
    test = SLEEPER_TEST.format(in_trace=phase == "trace", pidfile=str(pidfile))
    repo = _toy_repo(tmp_path, TOY_HOOK, test)
    scratch = tmp_path / "tmp"
    scratch.mkdir()
    script = str(ROOT / "scripts" / "mutation.py")
    driver = (
        "import importlib.util, sys\n"
        f"spec = importlib.util.spec_from_file_location('m', {script!r})\n"
        "m = importlib.util.module_from_spec(spec); sys.modules['m'] = m\n"
        "spec.loader.exec_module(m)\n"
        f"sys.exit(m.main(['--root', {str(repo)!r}, '--workers', '1']))\n"
    )
    proc = subprocess.Popen(
        [sys.executable, "-c", driver],
        env={**os.environ, "TMPDIR": str(scratch)},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.monotonic() + 120
        while not pidfile.exists() or not pidfile.read_text():
            assert proc.poll() is None and time.monotonic() < deadline
            time.sleep(0.1)
        child = int(pidfile.read_text())
        proc.send_signal(signal.SIGTERM)
        # Well inside the 30-second budget a test run would otherwise be left to use up.
        assert proc.wait(timeout=15) == 128 + signal.SIGTERM
    finally:
        proc.kill()
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        try:
            os.kill(child, 0)
        except ProcessLookupError:
            break
        time.sleep(0.05)
    else:
        os.kill(child, signal.SIGKILL)
        pytest.fail(f"test process {child} outlived the run")
    assert list(scratch.iterdir()) == []


def test_a_stopping_run_starts_no_test_run(tmp_path):
    (tmp_path / "test_one.py").write_text("def test_x():\n    pass\n")
    mutation._stopping.set()
    try:
        with pytest.raises(RuntimeError, match="stopping"):
            mutation.run_tests(tmp_path, ["test_one.py"], 30)
    finally:
        mutation._stopping.clear()


@pytest.mark.parametrize(
    ("tests", "timeout", "cause"),
    [(["test_one.py::test_gone"], 30, "pytest exited 4"),
     (["test_one.py::test_slow"], 2, "pytest still running after 2 s"),
     (["test_one.py::test_killed"], 30, f"pytest killed by signal 9 ({signal.strsignal(9)})")],
)  # fmt: skip
def test_a_run_that_does_not_pass_names_its_cause(tmp_path, tests, timeout, cause):
    # A node id the trace recorded can vanish under a mutant (a parametrize value the mutated
    # function computes), and pytest then exits 4; the cause leads what the run reports.
    (tmp_path / "test_one.py").write_text(
        "import os\nimport time\n\n\ndef test_slow():\n    time.sleep(30)\n\n\n"
        "def test_killed():\n    os.kill(os.getpid(), 9)\n"
    )
    status, _, said = mutation.run_tests(tmp_path, tests, timeout)
    assert status in ("error", "timeout") and said.startswith(cause + ":"), said


def test_pytest_dying_of_memory_at_the_limit_is_a_resource_stop_not_an_error(tmp_path):
    # A mutant that allocates without end can exhaust the data limit outside any test, so pytest
    # exits 3 with an INTERNALERROR MemoryError; that is a stop like the CPU limit's.
    (tmp_path / "conftest.py").write_text(
        "def pytest_collection_modifyitems(items):\n    raise MemoryError\n"
    )
    (tmp_path / "test_one.py").write_text("def test_x():\n    pass\n")
    status, _, said = mutation.run_tests(tmp_path, ["test_one.py"], 30)
    assert status == "timeout" and said.startswith("pytest ran out of memory"), said


def _fake_mutant_runs(monkeypatch, outcome, unmutated):
    """run_mutant returns OUTCOME for every mutant; an unmutated run of the tests (sound()'s)
    returns UNMUTATED; the trace runs for real."""
    real = mutation.run_tests
    unmutated_calls = []

    def run_tests(worker, tests, budget, extra=None):
        if extra:  # the trace
            return real(worker, tests, budget, extra)
        unmutated_calls.append((tests, budget))
        return unmutated

    monkeypatch.setattr(mutation, "run_tests", run_tests)
    monkeypatch.setattr(mutation, "run_mutant", lambda *a, **k: outcome)
    return unmutated_calls


def test_a_mutant_run_error_carries_pytests_cause_to_the_report(toy, tmp_path, monkeypatch):
    said = "pytest exited 4:\nERROR: not found: tests/test_guard.py::test_case[a]"
    outcome = mutation.Outcome("error", 1.0, 1, "k", "-a\n+b", ["t"], 30.0, said)
    _fake_mutant_runs(monkeypatch, outcome, ("passed", 0.1, ""))
    out, summary = tmp_path / "results.json", tmp_path / "summary.md"
    code = mutation.main(["--root", str(toy), "--out", str(out), "--summary", str(summary)])
    assert code == 1
    assert {r.reason for r in mutation.read_results(out).results} == {said}
    assert "> pytest exited 4:" in summary.read_text()
    assert "  `-a`" in summary.read_text()  # the mutant that erred
    assert "> ERROR: not found" in summary.read_text()


@pytest.mark.parametrize(
    ("unmutated", "status"),
    [(("passed", 0.1, ""), "timeout"),
     (("timeout", 40.0, "pytest still running after 40 s:\n"), "error")],
)  # fmt: skip
def test_a_timeout_counts_only_when_the_unmutated_tests_finish_in_time(
    toy, tmp_path, monkeypatch, unmutated, status
):
    everything = ["tests/test_guard.py"]
    outcome = mutation.Outcome("timeout", 40.0, 1, "k", "-a\n+b", everything, 40.0)
    calls = _fake_mutant_runs(monkeypatch, outcome, unmutated)
    out = tmp_path / "results.json"
    mutation.main(["--root", str(toy), "--workers", "1", "--out", str(out), "--report-only"])
    results = mutation.read_results(out).results
    assert results and {r.status for r in results} == {status}
    assert calls and {budget for _, budget in calls} == {40.0}  # the limit the mutant had
    if status == "error":
        assert all("also fail within 40 s" in r.reason for r in results)


@pytest.mark.parametrize(("status", "limit"), [("killed", 3000.0), ("timeout", 1000.0)])
def test_a_detected_mutant_is_rechecked_unmutated_and_keeps_no_output(
    toy, tmp_path, monkeypatch, status, limit
):
    # A kill is re-checked unmutated at three times the mutant's budget, a timeout at the limit
    # the mutant had; only an error keeps the test output.
    monkeypatch.setattr(mutation, "MIN_TIMEOUT", 1000.0)  # the budget, whatever the trace took
    everything = ["tests/test_guard.py"]
    said = "pytest exited 1:\nFAILED tests/test_guard.py::test_case"
    outcome = mutation.Outcome(status, 1.0, 1, "k", "-a\n+b", everything, 1000.0, said)
    calls = _fake_mutant_runs(monkeypatch, outcome, ("passed", 0.1, ""))
    out = tmp_path / "results.json"
    mutation.main(["--root", str(toy), "--workers", "1", "--out", str(out), "--report-only"])
    results = mutation.read_results(out).results
    assert results and {r.status for r in results} == {status}
    assert {r.reason for r in results} == {""}
    assert calls and {budget for _, budget in calls} == {limit}


def test_the_first_case_of_every_test_runs_before_any_second():
    entries = ["tests/test_b.py::test_table", "tests/test_c.py", "tests/test_b.py"]
    tests = [
        "tests/test_b.py::test_table[1]",
        "tests/test_c.py::test_z[a::b]",
        "tests/test_b.py::test_a",
        "tests/test_b.py::test_table_too",
        "tests/test_new.py::test_a",
        "tests/test_b.py::test_table[2]",
        "tests/test_c.py::test_z[b[0]]",
        "tests/test_c.py::test_z[c]",
    ]
    assert mutation.in_order(set(tests), entries) == tests


@pytest.mark.parametrize(
    ("said", "count"),
    [
        ("FAILED t.py::a - assert 0\n1 failed in 1s", 1),
        ("FAILED t.py::a[x y] - assert 0\n1 failed in 1s", 2),
        ("FAILED t.py::a[x y] - b]", 2),
        ("ERROR t.py::b - OSError\n1 error in 1s", 3),
        ("FAILED u.py::Test::c - assert 0", 4),  # in a file named whole
        ("FAILED t.py::other - assert 0", 5),
        ("pytest exited 2:\nERROR: not found", 5),
        ("", 5),
    ],
)
def test_the_tests_up_to_the_failure_are_the_ones_that_ran(said, count):
    tests = ["t.py::a", "t.py::a[x y]", "t.py::b", "u.py", "v.py"]
    assert mutation.up_to_the_failure(tests, said) == tests[:count]


def test_a_failure_two_entries_hold_is_read_as_the_later_one():
    tests = ["t.py::a", "u.py", "t.py", "v.py"]
    said = "FAILED v.py::b - quoted by a test\nFAILED t.py::a - assert 0"
    assert mutation.up_to_the_failure(tests, said) == tests[:3]


def test_a_kill_is_rechecked_with_the_tests_that_ran_and_once(toy, tmp_path, monkeypatch):
    ran = [f"tests/test_guard.py::test_{c}" for c in "abc"]
    said = [f"pytest exited 1:\nFAILED {ran[k]} - assert 0" for k in (1, 0, 1)]
    outcomes = iter([mutation.Outcome("killed", 1.0, 3, "k", "", ran, 40.0, s) for s in said])
    calls = _fake_mutant_runs(monkeypatch, None, ("passed", 0.1, ""))
    last = mutation.Outcome("survived", 1.0, 3, "z", "", ran, 40.0)
    monkeypatch.setattr(mutation, "run_mutant", lambda *a, **k: next(outcomes, last))
    mutation.main(["--root", str(toy), "--workers", "1", "--report-only"])
    assert [tests for tests, _ in calls] == [ran[:2]]  # the second kill's test passed in it


def test_tests_that_fail_unmutated_do_not_vouch_for_their_start(toy, tmp_path, monkeypatch):
    # The first kill's tests fail unmutated, so the module's tests judge it, and pass. The second
    # kill's tests are the start of those that failed: they are run, not taken as passed.
    ran, everything = [f"tests/test_guard.py::test_{c}" for c in "ab"], ["tests/test_guard.py"]
    outcomes = iter(
        [
            mutation.Outcome("killed", 1.0, 2, "k", "", ran, 40.0, f"FAILED {ran[1]} - x"),
            mutation.Outcome("survived", 1.0, 1, "k", "", everything, 40.0),
            mutation.Outcome("killed", 1.0, 2, "k", "", ran, 40.0, f"FAILED {ran[0]} - x"),
        ]
    )
    calls = _fake_mutant_runs(monkeypatch, None, ("failed", 0.1, "red"))
    last = mutation.Outcome("survived", 1.0, 1, "z", "", everything, 40.0)
    monkeypatch.setattr(mutation, "run_mutant", lambda *a, **k: next(outcomes, last))
    out = tmp_path / "results.json"
    mutation.main(["--root", str(toy), "--workers", "1", "--out", str(out), "--report-only"])
    assert [tests for tests, _ in calls] == [ran, ran[:1]]
    assert {r.status for r in mutation.read_results(out).results} == {"survived"}


def test_the_seconds_of_a_module_are_the_share_of_its_test_files(toy, tmp_path, monkeypatch):
    monkeypatch.setattr(mutation, "run_tests", lambda *a, **k: ("passed", 90.0, ""))
    config = {
        "a.py": ["tests/test_a.py::test_x", "tests/test_a.py", "tests/test_b.py"],
        "b.py": ["tests/test_c.py"],
    }
    _, seconds = mutation.trace(toy, config, list(config))
    assert seconds == {"a.py": 60.0, "b.py": 30.0}


def test_a_timeout_is_not_judged_by_an_unmutated_run_at_a_longer_limit(toy, tmp_path, monkeypatch):
    # A kill re-checks its tests unmutated at three times the budget; a later timeout on the same
    # tests asks whether they finish within its own, shorter limit, and must not reuse that pass.
    monkeypatch.setattr(mutation, "MIN_TIMEOUT", 1000.0)  # the budget, whatever the trace took
    everything = ["tests/test_guard.py"]
    outcomes = iter(
        [
            mutation.Outcome("killed", 1.0, 1, "a", "-a\n+b", everything, 1000.0, ""),
            mutation.Outcome("timeout", 1000.0, 1, "b", "-c\n+d", everything, 1000.0, ""),
        ]
    )
    real = mutation.run_tests

    def run_tests(worker, tests, budget, extra=None):
        if extra:  # the trace
            return real(worker, tests, budget, extra)
        if budget > 1500:
            return "passed", 1200.0, ""
        return "timeout", 1000.0, "pytest still running after 1000 s:\n"

    def run_mutant(*args, **kwargs):
        return next(outcomes, mutation.Outcome("survived", 1.0, 1, "z", "", everything, 1000.0))

    monkeypatch.setattr(mutation, "run_tests", run_tests)
    monkeypatch.setattr(mutation, "run_mutant", run_mutant)
    out = tmp_path / "results.json"
    mutation.main(["--root", str(toy), "--workers", "1", "--out", str(out), "--report-only"])
    statuses = {r.key: r.status for r in mutation.read_results(out).results}
    assert statuses["a"] == "killed" and statuses["b"] == "error"


def test_an_empty_pythonpath_adds_no_entry(tmp_path, monkeypatch):
    # An empty entry is the current directory, which would put the scratch root on sys.path.
    seen = {}

    def run_tests(worker, tests, budget, extra=None):
        seen.update(extra or {})
        return "passed", 0.1, ""

    monkeypatch.setattr(mutation, "run_tests", run_tests)
    monkeypatch.setenv("PYTHONPATH", "")
    (tmp_path / "w0").mkdir()
    mutation.trace(tmp_path / "w0", {"m.py": ["t.py"]}, ["m.py"])
    assert seen["PYTHONPATH"] == str(mutation.TRACE)


def test_merging_no_results_file_says_so(tmp_path):
    with pytest.raises(SystemExit, match=r"no results file at .*mutation-\*\.json"):
        mutation.main(["--merge", str(tmp_path / "mutation-*.json")])


def test_a_failed_baseline_points_at_each_failing_test():
    said = (
        "tests/conftest.py:12: in fixture\n"
        "tests/test_git_guards.py:1487: AssertionError\n"
        "=========================== short test summary info ============================\n"
        "FAILED tests/test_git_guards.py::test_budget - AssertionError: assert 20 <= 3\n"
        "ERROR tests/test_x.py - ImportError: 100% gone\n"
    )
    assert mutation.baseline_annotations(said) == [
        "::error file=tests/test_git_guards.py,line=1487::unmutated baseline failed: test_budget"
        " AssertionError: assert 20 <= 3",
        "::error file=tests/test_x.py::unmutated baseline failed: ImportError: 100%25 gone",
    ]
    assert mutation.baseline_annotations("1 passed in 0.1s\n") == []


def test_each_survivor_is_annotated_at_the_line_its_mutant_changed(tmp_path):
    (tmp_path / "g.py").write_text("def f(x):\n    y = 1\n    return x <= 0\n")
    survivor = mutation.Result(
        "g.x_f__mutmut_4", "g.py", "f", "survived", "k", 1.0, 1, "-return x <= 0\n+return x < 0"
    )
    lost = mutation.Result("g.x_h__mutmut_1", "g.py", "h", "survived", "k", 1.0, 1, "-pass")
    killed = mutation.Result("g.x_f__mutmut_5", "g.py", "f", "killed", "k", 1.0, 1, "-y = 1")
    assert mutation.survivor_annotations([survivor, lost, killed], tmp_path) == [
        "::error file=g.py,line=3::survived g.x_f__mutmut_4: -return x <= 0 / +return x < 0",
        "::error file=g.py::survived g.x_h__mutmut_1: -pass",
    ]


def _sample_result_dict(name: str = "m.x_f__mutmut_1", status: str = "killed") -> dict:
    return {
        "name": name,
        "module": "m.py",
        "function": "f",
        "status": status,
        "key": "k" * 64,
        "seconds": 1.0,
        "tests": 1,
        "diff": "-a\n+b",
        "reason": "",
    }


def test_out_file_records_planned_count_and_final_complete_record(toy, tmp_path):
    out = tmp_path / "results.json"
    code = mutation.main(["--root", str(toy), "--workers", "1", "--out", str(out), "--report-only"])
    assert code == 0
    raw = json.loads(out.read_text())
    assert isinstance(raw, list) and len(raw) >= 3
    assert raw[0] == {"planned": len(raw) - 2}
    assert raw[-1].get("complete") is True
    assert raw[-1].get("planned") == raw[0]["planned"]
    loaded = mutation.read_results(out)
    assert loaded.complete is True
    assert loaded.planned == raw[0]["planned"]
    assert len(loaded.results) == raw[0]["planned"]


@pytest.mark.parametrize(
    ("payload", "expected_complete", "expected_planned", "expected_count"),
    [
        ([], False, None, 0),
        ([_sample_result_dict()], False, None, 1),
        ([{"planned": True}], False, None, 0),
        ([{"planned": 5}], False, 5, 0),
        ([{"planned": 5}, _sample_result_dict()], False, 5, 1),
        ([{"planned": 5, "outside": 2}, _sample_result_dict()], False, 5, 1),
        ([{"planned": 1}, _sample_result_dict(), {"complete": False}], False, 1, 1),
        ([{"planned": 1}, _sample_result_dict(), {"complete": 1}], False, 1, 1),
        ([{"planned": 1}, {"complete": True}, _sample_result_dict()], False, 1, 1),
        (
            [{"planned": 0}, {"complete": True, "planned": 0, "results": 0, "outside": 0}],
            True,
            0,
            0,
        ),
        (
            [
                {"planned": 4},
                _sample_result_dict(),
                {"complete": True, "planned": 4, "results": 1, "outside": 3},
            ],
            True,
            4,
            1,
        ),
    ],
)
def test_read_results_parses_complete_incomplete_and_legacy_files(
    tmp_path, payload, expected_complete, expected_planned, expected_count
):
    path = tmp_path / "out.json"
    path.write_text(json.dumps(payload))
    loaded = mutation.read_results(path)
    assert loaded.complete is expected_complete
    assert loaded.planned == expected_planned
    assert len(loaded.results) == expected_count


def test_read_results_handles_zero_byte_and_invalid_json(tmp_path):
    empty = tmp_path / "empty.json"
    empty.write_text("")
    assert mutation.read_results(empty) == mutation.LoadedResults([], False, None, 0)

    bad = tmp_path / "bad.json"
    bad.write_text("{not json")
    with pytest.raises(SystemExit, match="invalid JSON"):
        mutation.read_results(bad)


def test_merge_reports_incomplete_with_outside_counts(tmp_path, capsys):
    partial = tmp_path / "partial.json"
    partial.write_text(
        json.dumps([{"planned": 5, "outside": 2}, _sample_result_dict("m.x_f__mutmut_1", "killed")])
    )
    assert mutation.main(["--merge", str(partial), "--report-only"]) == 0
    out = capsys.readouterr().out
    assert "incomplete" in out and "3/5 planned" in out


def test_merge_reports_incomplete_and_complete_runs(tmp_path, capsys):
    complete = tmp_path / "complete.json"
    complete.write_text(
        json.dumps(
            [
                {"planned": 1},
                _sample_result_dict("m.x_f__mutmut_1", "killed"),
                {"complete": True, "planned": 1, "results": 1, "outside": 0},
            ]
        )
    )
    summary_ok = tmp_path / "summary_ok.md"
    assert mutation.main(["--merge", str(complete), "--summary", str(summary_ok)]) == 0
    stdout_ok = capsys.readouterr().out
    assert "complete" in stdout_ok and "incomplete" not in stdout_ok
    assert "complete" in summary_ok.read_text() and "incomplete" not in summary_ok.read_text()

    cutoff = tmp_path / "cutoff.json"
    cutoff.write_text(
        json.dumps([{"planned": 5}, _sample_result_dict("m.x_f__mutmut_2", "killed")])
    )
    summary_bad = tmp_path / "summary_bad.md"
    assert (
        mutation.main(["--merge", str(complete), str(cutoff), "--summary", str(summary_bad)]) == 1
    )
    stdout_bad = capsys.readouterr().out
    assert "incomplete" in stdout_bad and "cutoff.json" in stdout_bad
    assert "incomplete" in summary_bad.read_text() and "cutoff.json" in summary_bad.read_text()
    assert mutation.main(["--merge", str(complete), str(cutoff), "--report-only"]) == 0
    capsys.readouterr()

    legacy = tmp_path / "legacy.json"
    legacy.write_text(json.dumps([_sample_result_dict("m.x_f__mutmut_3", "killed")]))
    assert mutation.main(["--merge", str(legacy), "--report-only"]) == 0
    stdout_legacy = capsys.readouterr().out
    assert "incomplete" in stdout_legacy
    assert "| `m.py` | 1 | 1 | 0 | 0 | 0 | 100.0% |" in stdout_legacy


def test_sigterm_after_partial_progress_leaves_out_incomplete(tmp_path, capsys):
    out = tmp_path / "partial.json"
    pidfile = tmp_path / "child.pid"
    test = textwrap.dedent(
        f"""\
        import json, os, pathlib, subprocess, sys, time

        HOOK = pathlib.Path(__file__).resolve().parent.parent / "hooks" / "guard.py"
        OUT = pathlib.Path({str(out)!r})

        def test_refuses_only_the_wipe():
            if not os.environ.get("MUTATION_TRACE_DIR") and OUT.exists():
                if len(json.loads(OUT.read_text())) >= 2:
                    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"])
                    pathlib.Path({str(pidfile)!r}).write_text(str(child.pid))
                    time.sleep(600)
            run = lambda text: subprocess.run([sys.executable, str(HOOK)], input=text, text=True)
            assert run("rm -rf /").returncode == 2
            assert run("ls").returncode == 0
        """
    )
    repo = _toy_repo(tmp_path, TOY_HOOK, test)
    script = str(ROOT / "scripts" / "mutation.py")
    driver = (
        "import importlib.util, sys\n"
        f"spec = importlib.util.spec_from_file_location('m', {script!r})\n"
        "m = importlib.util.module_from_spec(spec); sys.modules['m'] = m\n"
        "spec.loader.exec_module(m)\n"
        f"sys.exit(m.main(['--root', {str(repo)!r}, '--workers', '1', '--out', {str(out)!r}]))\n"
    )
    proc = subprocess.Popen(
        [sys.executable, "-c", driver],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.monotonic() + 120
        while not pidfile.exists() or not pidfile.read_text():
            assert proc.poll() is None and time.monotonic() < deadline
            time.sleep(0.1)
        proc.send_signal(signal.SIGTERM)
        assert proc.wait(timeout=15) == 128 + signal.SIGTERM
    finally:
        proc.kill()
    raw = json.loads(out.read_text())
    assert "planned" in raw[0] and raw[0]["planned"] > 1
    assert raw[-1].get("complete") is not True
    loaded = mutation.read_results(out)
    assert loaded.complete is False
    assert loaded.planned == raw[0]["planned"]
    assert len(loaded.results) >= 1
    assert mutation.main(["--merge", str(out)]) == 1
    assert "incomplete" in capsys.readouterr().out
    assert mutation.main(["--merge", str(out), "--report-only"]) == 0
    assert "incomplete" in capsys.readouterr().out


def test_a_complete_record_over_too_few_results_is_incomplete(tmp_path):
    spliced = tmp_path / "spliced.json"
    spliced.write_text(
        json.dumps(
            [
                {"planned": 5},
                _sample_result_dict("m.x_f__mutmut_1", "killed"),
                {"complete": True, "planned": 5, "results": 1, "outside": 0},
            ]
        )
    )
    assert mutation.read_results(spliced).complete is False


def test_merge_names_each_incomplete_file_by_its_path_and_keeps_the_table_a_table(tmp_path, capsys):
    for shard in ("a", "b"):
        (tmp_path / shard).mkdir()
        (tmp_path / shard / "out.json").write_text(
            json.dumps([{"planned": 3}, _sample_result_dict(f"m.x_f__mutmut_{shard}", "killed")])
        )
    summary = tmp_path / "summary.md"
    files = [str(tmp_path / s / "out.json") for s in ("a", "b")]
    mutation.main(["--merge", *files, "--summary", str(summary), "--report-only"])
    out = capsys.readouterr().out
    assert all(f in out for f in files)
    # A blank line after the status line, or GitHub renders the table as paragraph text.
    assert "\n\n|" in summary.read_text()


def test_an_unwritable_out_leaves_no_scratch_dir_and_restores_signals(toy, tmp_path, monkeypatch):
    scratch = tmp_path / "tmp"
    scratch.mkdir()
    monkeypatch.setattr(mutation.tempfile, "tempdir", str(scratch))
    before = signal.getsignal(signal.SIGTERM)
    with pytest.raises(OSError):
        mutation.main(["--root", str(toy), "--out", str(tmp_path / "missing" / "out.json")])
    assert list(scratch.iterdir()) == []
    assert signal.getsignal(signal.SIGTERM) is before


def test_a_run_that_mutates_nothing_leaves_no_earlier_out_file(toy, tmp_path):
    out = tmp_path / "out.json"
    out.write_text(json.dumps([{"planned": 1}, {"complete": True}]))  # an earlier run's
    assert mutation.main(["--root", str(toy), "--changed-since", "HEAD", "--out", str(out)]) == 0
    assert not out.exists()


def test_a_mistyped_argument_keeps_the_earlier_out_file(toy, tmp_path):
    out = tmp_path / "out.json"
    out.write_text("[]")
    with pytest.raises(SystemExit):
        mutation.main(["--root", str(toy), "--shard", "0/1", "--out", str(out)])
    assert out.exists()


def test_the_completeness_check_reads_a_node_id_entry_as_its_file(monkeypatch):
    config = mutation.load_config()
    module = next(m for m, tests in config.items() if "tests/test_git_guards.py" in tests)
    with_node = {
        **config,
        module: [
            "tests/test_git_guards.py::test_x" if t == "tests/test_git_guards.py" else t
            for t in config[module]
        ],
    }
    monkeypatch.setattr(mutation, "load_config", lambda *a, **k: with_node)
    test_every_test_that_imports_or_runs_a_mapped_module_is_mapped()
