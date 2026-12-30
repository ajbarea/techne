"""`make test-changed` picks the tests that belong to the changed files, says what it leaves out,
and never ends well when it did not run what it picked."""

from __future__ import annotations

import json
import os
import pathlib
import signal
import subprocess
import sys
import textwrap
import time

import pytest
from conftest import ROOT, _load, assert_gone

SCRIPTS = str(ROOT / "scripts")
sys.path.insert(0, SCRIPTS)  # it imports mutation.py, which is beside it
ct = _load("techne_changed_tests", ROOT / "scripts" / "changed_tests.py")
sys.path.remove(SCRIPTS)

FILES = {
    "pyproject.toml": """
        [tool.techne.mutation]
        "plugins/p/hooks/guard.py" = ["tests/test_mapped.py::test_a", "tests/test_mapped.py"]
        [tool.techne.test-changed]
        "docs/" = ["tests/test_docs.py"]
        "NOTES.md" = []
        "tests/durations.json" = []
        "all.lock" = ["tests/"]
    """,
    "Makefile": "test-unit:\n\t@{python} -m pytest -q -p no:cacheprovider $(TEST_FILES)\n",
    "NOTES.md": "x",
    "all.lock": "x",
    "docs/page.md": "x",
    "plugins/p/hooks/guard.py": "",
    "plugins/p/run.py": "",
    "plugins/q/run.py": "",
    "plugins/p/deep/engine.py": "",
    "plugins/p/front.py": "import engine\n",
    "plugins/p/used.py": "",
    "plugins/p/caller.py": "from . import (\n    used,\n)\n",
    "plugins/p/twin.py": "",
    "plugins/q/twin.py": "",
    "plugins/p/pair.py": "try: import twin\nexcept ImportError: pass\n",
    "plugins/p/started.py": "",
    "plugins/p/start.sh": "python3 started.py\n",
    "plugins/p/starter.py": "import started\n",
    "plugins/p/shapes/round.txt": "",
    "plugins/p/lib.py": "",
    "plugins/p/lost.py": "",
    "tests/conftest.py": """
        import pytest
        LIB = "plugins/p/lib.py"

        @pytest.fixture
        def lib():
            return LIB

        @pytest.fixture
        def other():
            return 1

        @pytest.fixture(autouse=True)
        def _every():
            return 2
    """,
    "tests/test_mapped.py": "def test_a(): pass\n",
    "tests/test_docs.py": "def test_a(): pass\n",
    "tests/test_run.py": "RUN = 'plugins/p/run.py'\ndef test_a(): pass\n",
    "tests/test_q.py": "RUN = 'plugins/q/run.py'\ndef test_a(): pass\n",
    "tests/test_front.py": "FRONT = 'front.py'\ndef test_a(): pass\n",
    "tests/test_used.py": "USED = 'used.py'\ndef test_a(): pass\n",
    "tests/test_caller.py": "CALLER = 'caller.py'\ndef test_a(): pass\n",
    "tests/test_twins.py": "TWINS = 'plugins/p/twin.py', 'plugins/q/twin.py'\ndef test_a(): pass\n",
    "tests/test_pair.py": "PAIR = 'pair.py'\ndef test_a(): pass\n",
    "tests/test_start.py": "START = 'start.sh'\ndef test_a(): pass\n",
    "tests/test_starter.py": "STARTER = 'starter.py'\ndef test_a(): pass\n",
    "tests/test_shapes.py": "SHAPES = 'shapes'\ndef test_a(): pass\n",
    "tests/test_lib.py": "def test_a(lib): pass\n",
    "tests/test_other.py": "def test_a(other): pass\n",
}


def stem(test: str) -> str:
    return test.removeprefix("tests/test_").removesuffix(".py")


EVERY = {stem(name) for name in FILES if "/test_" in name}


def git(repo: pathlib.Path, *args: str) -> None:
    who = ("-c", "user.name=t", "-c", "user.email=t@example.com")
    subprocess.run(["git", "-C", str(repo), *who, *args], check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path) -> pathlib.Path:
    top = tmp_path / "repo"
    for name, text in FILES.items():
        path = top / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(text).replace("{python}", sys.executable))
    git(top.parent, "init", "-q", "-b", "main", str(top))
    git(top, "add", "-A")
    git(top, "commit", "-qm", "x")
    git(top, "update-ref", "refs/remotes/origin/main", "HEAD")
    return top


def touch(repo: pathlib.Path, name: str) -> None:
    path = repo / name
    with path.open("a") as out:
        out.write("\n# changed\n")


def picked(repo: pathlib.Path, capsys) -> set[str]:
    with pytest.MonkeyPatch.context() as env:
        env.setenv("PYTEST_WORKERS", "8")  # with few CPUs, all the tests do not fit
        assert ct.main(["--list"], repo) == 0
    out = capsys.readouterr().out
    return {stem(line.split()[0]) for line in out.splitlines() if line.startswith("  ")}


@pytest.mark.parametrize(
    ("changed", "tests"),
    [
        ("plugins/p/hooks/guard.py", {"mapped"}),  # the selection CI's mutation shards use
        ("plugins/p/run.py", {"run"}),  # not q's run.py
        ("plugins/q/run.py", {"q"}),
        ("plugins/p/lib.py", {"lib"}),  # named by a fixture only
        ("plugins/p/deep/engine.py", {"front"}),  # through the code that imports it
        ("plugins/p/used.py", {"used", "caller"}),  # what imports it can break too
        ("plugins/p/caller.py", {"caller"}),
        ("plugins/p/twin.py", {"twins", "pair"}),  # its importer never says which twin
        ("plugins/q/twin.py", {"twins"}),
        (
            "plugins/p/started.py",
            {"start", "starter"},
        ),  # no test names it: who starts or imports it
        ("plugins/p/shapes/round.txt", {"shapes"}),  # by its folder
        ("docs/page.md", {"docs"}),
        ("tests/test_q.py", {"q"}),
        ("tests/test_new.py", {"new"}),  # not in git yet
        ("tests/test_dash-name.py", {"dash-name"}),  # pytest collects it
        ("NOTES.md", set()),
        ("all.lock", EVERY),
    ],
)
def test_the_tests_of_a_changed_file(repo, capsys, changed, tests):
    touch(repo, changed)
    assert picked(repo, capsys) == tests


@pytest.mark.parametrize("state", ["committed", "staged", "on disk", "gone"])
def test_a_change_counts_wherever_it_is(repo, capsys, state):
    touch(repo, "plugins/p/run.py")
    if state == "gone":
        (repo / "plugins/p/run.py").unlink()
    if state in ("committed", "staged"):
        git(repo, "add", "-A")
    if state == "committed":
        git(repo, "commit", "-qm", "y")
    assert picked(repo, capsys) == {"run"}


def test_what_main_got_since_the_branch_left_it_is_no_change(repo, capsys):
    git(repo, "checkout", "-qb", "work")
    git(repo, "checkout", "-q", "main")
    touch(repo, "plugins/q/run.py")
    git(repo, "commit", "-qam", "theirs")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    git(repo, "checkout", "-q", "work")
    touch(repo, "plugins/p/run.py")
    assert picked(repo, capsys) == {"run"}


def test_code_that_is_gone_with_its_only_test_needs_no_test(repo, capsys):
    (repo / "plugins/q/run.py").unlink()
    (repo / "tests/test_q.py").unlink()
    assert picked(repo, capsys) == set()


def test_a_test_file_brings_the_tests_that_import_it(repo, capsys):
    (repo / "tests/test_other.py").write_text("from test_q import RUN\ndef test_a(): pass\n")
    git(repo, "commit", "-qam", "y")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    touch(repo, "tests/test_q.py")
    assert picked(repo, capsys) == {"q", "other"}
    git(repo, "mv", "tests/test_q.py", "tests/test_moved.py")  # the import now fails
    assert picked(repo, capsys) == {"moved", "other"}


def test_a_fixture_with_another_name_than_its_function_reaches_its_tests(repo, capsys):
    path = repo / "tests/conftest.py"
    named = '@pytest.fixture(name="lib")\ndef _lib():'
    path.write_text(path.read_text().replace("@pytest.fixture\ndef lib():", named))
    git(repo, "commit", "-qam", "y")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    path.write_text(path.read_text().replace("return LIB", "return LIB * 2"))
    assert picked(repo, capsys) == {"lib"}


def test_a_file_that_is_gone_and_no_test_names_is_said(repo, capsys):
    (repo / "plugins/p/lost.py").unlink()
    assert ct.main([], repo) == 0
    assert "gone, and no test names them: plugins/p/lost.py" in capsys.readouterr().out


def test_a_test_file_that_is_gone_is_not_run(repo, capsys):
    (repo / "tests/test_q.py").unlink()
    assert picked(repo, capsys) == set()


@pytest.mark.parametrize(
    ("old", "new", "tests"),
    [
        ("return 1", "return 3", {"other"}),
        ("p/lib.py", "p/lib.py2", {"lib"}),
        ("return 2", "return 3", EVERY),  # a fixture every test gets
        ("import pytest", "import os, pytest", EVERY),  # what the fixtures stand on
        ("def lib()", "def lib2()", {"lib"}),  # its tests still ask for the old name
        ("autouse=True", "autouse=False", EVERY),
        ("import pytest\n", "import pytest\n\n# a remark\n", set()),
    ],
)
def test_a_change_in_conftest_reaches_the_tests_that_use_it(repo, capsys, old, new, tests):
    git(repo, "config", "diff.external", "true")  # as difftastic is set up: it hides the diff
    path = repo / "tests/conftest.py"
    assert path.read_text().count(old) == 1
    path.write_text(path.read_text().replace(old, new))
    assert picked(repo, capsys) == tests


def test_a_conftest_that_cannot_be_parsed_is_named(repo, capsys):
    (repo / "tests/conftest.py").write_text("def broken(:\n")
    assert ct.main([], repo) == 2
    assert "conftest.py, line 1" in capsys.readouterr().err


def test_code_that_cannot_be_parsed_still_brings_its_tests(repo, capsys):
    (repo / "plugins/p/caller.py").write_text("from .used import thing\ndef broken(:\n")
    git(repo, "commit", "-qam", "y")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    touch(repo, "plugins/p/used.py")
    assert picked(repo, capsys) == {"used", "caller"}


def test_a_file_nothing_names_is_said_and_fails(repo, capsys):
    touch(repo, "plugins/p/lost.py")
    touch(repo, "plugins/p/run.py")
    assert ct.main([], repo) == 2
    said = capsys.readouterr()
    assert "no test names plugins/p/lost.py" in said.err and "test-changed" in said.err
    assert "run now" not in said.out


@pytest.mark.parametrize("text", ["<<<<<<< HEAD", "[]", '{"tests/test_q.py": "9"}', '{"a": NaN}'])
def test_times_that_cannot_be_read_are_said_and_fail(repo, capsys, text):
    (repo / "tests/durations.json").write_text(text)
    assert ct.main([], repo) == 2
    assert "durations.json" in capsys.readouterr().err


@pytest.mark.parametrize("name", ["PYTEST_ARGS", "PYTEST_ADDOPTS"])
def test_a_flag_left_in_the_shell_does_not_empty_the_run(repo, monkeypatch, capfd, name):
    recipe = "test-unit:\n\t@{python} -m pytest -q $(PYTEST_ARGS) $(TEST_FILES)\n"
    (repo / "Makefile").write_text(recipe.replace("{python}", sys.executable))
    git(repo, "commit", "-qam", "y")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    (repo / "tests/test_q.py").write_text("def test_a(): assert False\n")
    monkeypatch.setenv(name, "--collect-only")
    assert ct.main([], repo) == 1
    assert "1 failed" in capfd.readouterr().out


def test_a_base_that_is_not_there_fails(repo, capsys):
    git(repo, "update-ref", "-d", "refs/remotes/origin/main")
    assert ct.main([], repo) == 2
    assert "git fetch origin" in capsys.readouterr().err


@pytest.mark.parametrize(("body", "code"), [("pass", 0), ("assert False", 1)])
def test_the_run_ends_as_its_tests_do_and_names_what_it_left_out(repo, capfd, body, code):
    (repo / "tests/test_q.py").write_text(f"def test_a(): {body}\n")
    assert ct.main([], repo) == code
    out = capfd.readouterr().out
    assert ("1 passed" if code == 0 else "1 failed") in out
    left = next(line for line in out.splitlines() if line.startswith("left to CI"))
    assert "test_run" in left and "test_q" not in left


def test_too_much_for_one_command_runs_nothing_and_gives_parts_that_cover_it(repo, capsys):
    touch(repo, "all.lock")
    every = {f"tests/test_{name}.py" for name in EVERY}
    (repo / "tests/durations.json").write_text(json.dumps(dict.fromkeys(every, 60 * ct.workers())))
    assert ct.main([], repo) == 3
    said = capsys.readouterr()
    assert "TOO BIG" in said.err and "run now" not in said.out
    parts = [line.split("PART=")[1] for line in said.err.splitlines() if "PART=" in line]
    ran: list[str] = []
    for part in parts:
        assert ct.main(["--list", "--part", part], repo) == 0
        out = capsys.readouterr().out
        ran += [line.split()[0] for line in out.splitlines() if line.startswith("  ")]
    assert sorted(ran) == sorted(every)


def test_a_file_too_long_for_any_command_is_named_and_the_rest_runs(repo, capfd):
    """Not a success: a test of the change did not run."""
    for name in ("q", "run"):
        (repo / f"tests/test_{name}.py").write_text("def test_a(): pass\n")
    (repo / "tests/durations.json").write_text(json.dumps({"tests/test_q.py": 9000}))
    assert ct.main([], repo) == 3
    said = capfd.readouterr()
    assert "NOT RUN" in said.err and "tests/test_q.py" in said.err and "1 passed" in said.out


@pytest.mark.parametrize("part", ["0/2", "3/2", "2", "1/0", "a/b"])
def test_a_part_that_is_none_is_refused(repo, part):
    with pytest.raises(SystemExit) as stopped:
        ct.main(["--part", part], repo)
    assert stopped.value.code == 2


SLOW = """
import pathlib, subprocess, time
def test_a():
    child = subprocess.Popen(["sleep", "60"])
    pathlib.Path({pid!r}).write_text(str(child.pid))
    time.sleep(60)
"""


def pid_in(path: pathlib.Path) -> int:
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if path.exists() and path.read_text():
            return int(path.read_text())
        time.sleep(0.05)
    raise AssertionError("the slow test never started")


def test_a_run_past_the_limit_is_stopped_with_all_it_started(repo, tmp_path, monkeypatch, capfd):
    pid = tmp_path / "pid"
    (repo / "tests/test_q.py").write_text(SLOW.format(pid=str(pid)))
    (repo / "tests/durations.json").write_text('{"tests/test_q.py": 0}')
    monkeypatch.setattr(ct, "LIMIT", 4.0)
    monkeypatch.setattr(ct, "START", 0.0)
    assert ct.main([], repo) == 4
    assert "STOPPED" in capfd.readouterr().err
    assert_gone(pid_in(pid))


@pytest.mark.parametrize("sent", [signal.SIGTERM, signal.SIGHUP])
def test_a_command_that_is_ended_leaves_no_test_running(repo, tmp_path, sent):
    """An agent's own time limit, or a closed terminal, ends this command, not a process group
    beside it."""
    pid = tmp_path / "pid"
    (repo / "tests/test_q.py").write_text(SLOW.format(pid=str(pid)))
    code = "import sys, changed_tests as c, pathlib as p; sys.exit(c.main([], p.Path(sys.argv[1])))"
    env = {**os.environ, "PYTHONPATH": SCRIPTS}
    with subprocess.Popen([sys.executable, "-c", code, str(repo)], env=env) as proc:
        child = pid_in(pid)
        proc.send_signal(sent)
        assert proc.wait(timeout=20) == 128 + sent
    assert_gone(child)


def test_the_times_come_from_the_results_of_a_run(repo, tmp_path):
    (repo / "tests/durations.json").write_text('{"tests/test_q.py": 9, "tests/test_gone.py": 1}')
    results = tmp_path / "results"
    results.mkdir()
    (results / "parallel.xml").write_text(
        '<testsuites><testsuite><testcase classname="tests.test_run" time="1.5"/>'
        '<testcase classname="tests.test_run.TestX" time="2"/></testsuite></testsuites>'
    )
    assert ct.main(["--record", str(results)], repo) == 0
    kept = json.loads((repo / "tests/durations.json").read_text())
    assert kept == {"tests/test_q.py": 9, "tests/test_run.py": 3.5}
    (results / "parallel.xml").unlink()
    assert ct.main(["--record", str(results)], repo) == 2


# --- this repository -----------------------------------------------------------------------


@pytest.fixture(scope="module")
def here():
    return ct.Selection()


def test_every_file_of_the_repo_has_an_answer(here):
    """A new file that no test names needs a line in [tool.techne.test-changed], or a test. In a
    folder that has a line, such as plugins/, it gets the tests of that line and no more."""
    listed = tuple(at for at in here.folders if at.endswith("/"))
    for path in here.tracked:
        if not path.startswith((*listed, "tests/test_")) and path not in here.folders:
            here.of(path)  # raises Undecided


def test_the_table_names_files_that_exist(here):
    for at, tests in here.folders.items():
        assert list(ROOT.glob(at.rstrip("/"))), at
        assert all((ROOT / test).exists() for test in tests), at


@pytest.mark.parametrize(
    ("path", "test"),
    [
        ("plugins/techne/skills/elenchus/scripts/foldback.sh", "tests/test_elenchus_foldback.py"),
        ("plugins/techne/skills/sisters/scripts/hygiene.py", "tests/test_sisters_hygiene.py"),
        ("plugins/phylax/hooks/git_guards.py", "tests/test_phylax_reach.py"),
        ("plugins/graphe/skills/latex/scripts/latex.py", "tests/test_latex_gates.py"),
        ("plugins/epistole/epistole/mime.py", "tests/test_epistole_server.py"),  # server.py uses it
        ("plugins/techne/_shared/doctor_lib.py", "tests/test_repo_meta.py"),  # one of several
        ("pyproject.toml", "tests/test_changed_tests.py"),
        ("Makefile", "tests/test_make_test_passes.py"),
    ],
)
def test_known_files_reach_their_tests(here, path, test):
    assert test in here.of(path)


# --- make guards and the digests of phylax's hooks -----------------------------------------


@pytest.mark.parametrize("change", ["none", "edit", "new", "gone", "gone from the disk"])
def test_guards_compares_the_hooks_with_their_digests(tmp_path, change):
    hooks = tmp_path / "plugins" / "phylax" / "hooks"
    hooks.mkdir(parents=True)
    (tmp_path / "plugins/phylax/skills/setup/scripts").mkdir(parents=True)
    (tmp_path / "Makefile").write_text((ROOT / "Makefile").read_text())
    for name in ("a.py", "b.py"):
        (hooks / name).write_text(f"# {name}\n")
    git(tmp_path, "init", "-q")
    git(tmp_path, "add", "-A")
    # The other guards need the rest of the repo: here they pass at once.
    stubs = tmp_path / "bin"
    stubs.mkdir()
    for name in ("bash", "uv", "python3"):
        (stubs / name).write_text("#!/bin/sh\nexit 0\n")
        (stubs / name).chmod(0o755)
    outer = ("MAKEFLAGS", "MFLAGS", "MAKELEVEL")
    env = {k: v for k, v in os.environ.items() if k not in outer}
    env["PATH"] = f"{stubs}{os.pathsep}{env['PATH']}"

    def make(target: str) -> subprocess.CompletedProcess:
        return subprocess.run(["make", "-s", target], cwd=tmp_path, env=env, capture_output=True,
                              text=True, check=False, timeout=60)  # fmt: skip

    assert make("hook-digests").returncode == 0
    if change == "edit":
        (hooks / "a.py").write_text("# another word\n")
    elif change == "new":
        (hooks / "c.py").write_text("# c\n")
    elif change == "gone":
        git(tmp_path, "rm", "-qf", "plugins/phylax/hooks/b.py")
    elif change != "none":
        (hooks / "b.py").unlink()
    done = make("guards")
    assert (done.returncode == 0) is (change == "none"), done.stderr
    if change != "none":
        assert "run: make hook-digests" in done.stderr
        assert make("hook-digests").returncode == 0 and make("guards").returncode == 0
