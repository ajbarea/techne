"""ci_skips.py: which skips fail a CI run, most of it seen from outside a whole run."""

from __future__ import annotations

import os
import pathlib
import shutil
import subprocess
import sys
import textwrap

import ci_skips
import pytest

HERE = pathlib.Path(__file__).resolve().parent
SECTION = "skipped in CI, and not on the list"
BOTH = pytest.mark.parametrize("workers", ["0", "2"])
SKIPS = """
    import pytest
    def test_runs(): pass
    def test_skips(): pytest.skip("no [such] tool (yet)")
"""


def entry(test: str = "tests/test_it.py", reason: str = "no [such] tool (yet)") -> str:
    return f'[[skip]]\ntest = "{test}"\nreason = "{reason}"\nwhy = "the runner has none"\n'


@pytest.fixture
def run(tmp_path):
    """Runs a repo with the plugin, a list and its tests (one file's source, or {file: source});
    the exit code and the output."""

    def go(tests: str | dict[str, str], listed: str = "", *args: str, **env: str):
        repo = tmp_path / "repo"
        shutil.rmtree(repo, ignore_errors=True)
        (repo / "tests").mkdir(parents=True)
        shutil.copy(HERE / "ci_skips.py", repo / "tests")
        (repo / "tests" / "ci-skips.toml").write_text(listed)
        (repo / "pyproject.toml").write_text('[tool.pytest.ini_options]\npythonpath = ["tests"]\n')
        files = tests if isinstance(tests, dict) else {"test_it.py": tests}
        for name, source in {"conftest.py": 'pytest_plugins = ["ci_skips"]', **files}.items():
            (repo / "tests" / name).parent.mkdir(exist_ok=True)
            (repo / "tests" / name).write_text(textwrap.dedent(source))
        theirs = ("PYTEST_", "GITHUB_", "CI", "BUILD_NUMBER")
        kept = {k: v for k, v in os.environ.items() if not k.startswith(theirs)}
        done = subprocess.run(
            [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", *args],
            cwd=repo,
            env={**kept, "TMPDIR": str(tmp_path), "CI": "true", **env},
            capture_output=True,
            text=True,
            timeout=60,
        )
        return done.returncode, done.stdout + done.stderr

    return go


@BOTH
def test_an_unlisted_skip_fails_the_run_and_a_listed_one_does_not(run, workers):
    code, said = run(SKIPS, "", "-n", workers)
    assert code == 1 and said.count(SECTION) == 1, said
    assert "tests/test_it.py::test_skips: no [such] tool (yet)" in said
    assert "1 passed, 1 skipped" in said  # pytest's own count is unchanged
    assert "::error" not in said
    code, said = run(SKIPS, entry(), "-n", workers)
    assert code == 0 and SECTION not in said, said


def test_outside_ci_a_skip_is_no_fault(run):
    assert run(SKIPS, CI="")[0] == 0


def test_a_run_without_skips_passes(run):
    code, said = run("def test_a(): pass")
    assert code == 0 and SECTION not in said, said


def test_a_failure_stays_one_and_the_skip_is_still_named(run):
    code, said = run(SKIPS + "    def test_bad(): assert False\n")
    named = said.partition(SECTION)[2].partition("These fail")[0]
    assert code == 1 and "1 failed" in said, said
    assert "test_skips" in named and "test_bad" not in named, said


def test_a_run_that_is_stopped_keeps_its_exit_code(run):
    code, said = run(SKIPS + "    def test_stop(): raise KeyboardInterrupt\n")
    assert code == 2 and SECTION in said, said


def test_a_listed_reason_does_not_cover_another(run):
    code, said = run(SKIPS + '    def test_b(): pytest.skip("no fork here")\n', entry())
    assert code == 1 and "test_b: no fork here" in said and "test_skips:" not in said, said


def test_github_gets_one_annotation(run):
    more = SKIPS + '    def test_too(): pytest.skip("no [such] tool (yet)")\n'
    code, said = run({"test_a.py": SKIPS, "test_b.py": more}, GITHUB_ACTIONS="true")
    assert "tests/test_b.py::test_skips and 1 more: no [such]" in said, said
    lines = [line for line in said.splitlines() if line.startswith("::error")]
    assert code == 1 and len(lines) == 1 and "::3 not in ci-skips.toml" in lines[0], said


# --- every way a test can skip, each in a file of its own ---------------------------------

WAYS = {
    "mark": '@pytest.mark.skip(reason="why")\ndef test_a(): pass',
    "condition": '@pytest.mark.skipif(True, reason="why")\ndef test_a(): pass',
    "fixture": '@pytest.fixture\ndef f(): pytest.skip("why")\ndef test_a(f): pass',
    "file": 'pytest.skip("why", allow_module_level=True)',
    "marked_file": 'pytestmark = pytest.mark.skip(reason="why")\ndef test_a(): pass',
    "unittest": "import unittest\nclass TestA(unittest.TestCase):\n"
    '    @unittest.skip("why")\n    def test_a(self): pass',
    "raised": 'import unittest\ndef test_a(): raise unittest.SkipTest("why")',
    "subtest": 'def test_a(subtests):\n    with subtests.test("s"): pytest.skip("why")',
    "case": '@pytest.mark.parametrize("n", [1, pytest.param(2, marks=pytest.mark.skip("why"))])\n'
    "def test_a(n): pass",
    "not_run": '@pytest.mark.xfail(run=False, reason="why")\ndef test_a(): pass',
    "xfail_skips": '@pytest.mark.xfail\ndef test_a(): pytest.skip("why")',
    "teardown": 'def test_a(request): request.addfinalizer(lambda: pytest.skip("why"))',
}
PRINTED = {"not_run": "[NOTRUN] why"}


@BOTH
def test_each_way_to_skip_is_seen_and_can_be_listed(run, workers):
    files = {f"test_{way}.py": f"import pytest\n{source}\n" for way, source in WAYS.items()}
    code, said = run(files, "", "-n", workers)
    named = said.partition(SECTION)[2]
    assert code == 1 and [way for way in WAYS if f"tests/test_{way}.py" not in named] == [], said
    listed = [entry(f"tests/test_{way}.py", PRINTED.get(way, "why")) for way in WAYS]
    code, said = run(files, "".join(listed), "-n", workers)
    assert code == 0 and SECTION not in said, said


@BOTH
def test_two_files_that_skip_through_one_line_are_both_seen(run, workers):
    """pytest-xdist passes on only one report of each file, line and reason."""
    files = {
        "need.py": 'import pytest\ndef tool(): pytest.skip("why", allow_module_level=True)',
        "test_a.py": "import need\nneed.tool()",
        "test_b.py": "import need\nneed.tool()",
        "test_c.py": "def test_c(): pass",
    }
    code, said = run(files, entry("tests/test_a.py", "why"), "-n", workers)
    assert code == 1 and "tests/test_b.py: why" in said.partition(SECTION)[2], said
    code, said = run(files, "", "-n", workers, GITHUB_ACTIONS="true")
    assert code == 1 and "::2 not in ci-skips.toml" in said, said  # each once, not once a worker


def test_it_works_where_pytest_xdist_is_not_installed(run):
    code, said = run(SKIPS, "", "-p", "no:xdist")
    assert code == 1 and "test_skips: no [such] tool (yet)" in said, said


def test_a_worker_that_crashes_does_not_hide_a_skip(run):
    crash = SKIPS + "    def test_crash():\n        import os\n        os._exit(3)\n"
    code, said = run(crash, "", "-n", "2")
    assert code == 1 and "INTERNALERROR" not in said, said
    assert "test_skips: no [such] tool (yet)" in said.partition(SECTION)[2], said


def test_a_run_whose_only_file_skips_fails(run):
    """pytest ends it with 5, no tests collected, which some callers take for a pass."""
    source = 'import pytest\npytest.importorskip("no_such_module")\ndef test_a(): pass'
    code, said = run(source)
    assert code == 1 and "could not import 'no_such_module'" in said, said
    assert run(source, entry(reason="could not import 'no_such_module': *"))[0] == 5


def test_a_skip_without_a_reason_is_seen(run):
    code, said = run("import pytest\ndef test_a(): pytest.skip()")
    assert code == 1 and "tests/test_it.py::test_a: " in said, said


def test_a_test_that_fails_as_expected_did_run(run):
    code, said = run("import pytest\n@pytest.mark.xfail\ndef test_a(): assert False")
    assert code == 0 and "1 xfailed" in said, said


# --- the list -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("test", "reason", "covered"),
    [
        ("tests/sub/test_a.py::TestA::test_b[1]", "no fork here", True),
        ("tests/sub/test_a.py::TestA::test_b", "no fork here", True),
        ("tests/sub/test_a.py::TestA", "no fork here", True),
        ("tests/sub/test_a.py", "no fork here", True),
        ("tests/sub", "no fork here", True),
        ("tests/sub/", "no fork here", True),
        ("tests/sub/test_a.py", "no * here", True),
        ("tests/sub/test_a.py", "no fork*", True),
        ("tests/sub/test_a.py", "no fork", False),  # the whole text
        ("tests/sub/test_a.py", "fork here", False),
        ("tests/sub/test_a.py", "no .ork here", False),  # text, not a pattern
        ("tests/sub/test_a.py", "No fork here", False),
        ("tests/sub/test_a.py::TestA::test_", "no fork here", False),  # part of a name
        ("tests/sub/test_a", "no fork here", False),
        ("tests/su", "no fork here", False),
        ("test_a.py", "no fork here", False),
        ("tests/test_a.py", "no fork here", False),
    ],
)
def test_an_entry_covers_its_test_and_its_reason_only(tmp_path, test, reason, covered):
    (tmp_path / "list.toml").write_text(entry(test, reason))
    (one,) = ci_skips.read(tmp_path / "list.toml")
    assert one.covers("tests/sub/test_a.py::TestA::test_b[1]", "no fork here") is covered


@pytest.mark.parametrize(
    "listed",
    [
        '[[skip]]\ntest = "t"\nreason = "r"',
        '[[skip]]\ntest = "t"\nreason = "r"\nwhy = " "',
        '[[skip]]\ntest = " "\nreason = "r"\nwhy = "w"',
        '[[skip]]\ntest = "t"\nreason = " * "\nwhy = "w"',
        '[[skip]]\ntest = "t"\nreason = "r"\nwhy = 3',
        '[[skip]]\ntest = "t"\nreason = "r"\nwhy = "w"\nos = "linux"',
        '[skip]\ntest = "t"\nreason = "r"\nwhy = "w"',
        '[[skips]]\ntest = "t"\nreason = "r"\nwhy = "w"',
        'skip = ["t"]',
        "skip = 3",
        "[[skip]",
    ],
)
def test_a_list_that_is_not_in_order_is_refused(tmp_path, listed):
    (tmp_path / "list.toml").write_text(listed)
    with pytest.raises(pytest.UsageError, match=r"list\.toml"):
        ci_skips.read(tmp_path / "list.toml")


def test_a_broken_list_stops_the_run_outside_ci_too(run):
    code, said = run("def test_a(): pass", "[[skip]]\n", CI="")
    assert code == 4 and "ci-skips.toml: a [[skip]] has test, reason and why" in said, said
    assert "Traceback" not in said


def test_an_entry_covers_its_test_in_an_xdist_group(tmp_path):
    """pytest-xdist up to 3.8 puts the group's name after the test's with --dist loadgroup."""
    (tmp_path / "list.toml").write_text(entry("tests/test_it.py::test_a", "no fork"))
    (one,) = ci_skips.read(tmp_path / "list.toml")
    assert one.covers("tests/test_it.py::test_a@group", "no fork")


def test_a_star_reaches_over_the_lines_of_a_reason(tmp_path):
    (tmp_path / "list.toml").write_text(entry(reason="no fork: *"))
    (one,) = ci_skips.read(tmp_path / "list.toml")
    assert one.covers("tests/test_it.py::test_a", "no fork: a\nb")


def test_no_list_allows_no_skip(tmp_path):
    assert ci_skips.read(tmp_path / "none.toml") == []


def test_this_suite_has_it_switched_on(pytestconfig):
    assert pytestconfig.pluginmanager.has_plugin("ci_skips")
