"""make test-unit and test-hooks-oldest run every test: the parallel pass deselects the cases
marked serial, so the serial pass must follow it, run even when the first pass failed, and fail
the target when it fails. The real recipes run here against a stub uv that records what each
pass was given and answers it with a chosen pytest exit code."""

from __future__ import annotations

import os
import pathlib
import re
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
# The files test-hooks-oldest names, read from the Makefile so the test follows the list.
HOOK_TESTS = re.search(r"^HOOK_TESTS := (.*?) \$\(wildcard", (ROOT / "Makefile").read_text(), re.M)

STUB = """#!/bin/sh
# `uv python find` (test-hooks-oldest) gets a python. Each pytest pass appends one line,
# "<pass> | <TECHNE_GUARD_PYTHON> | <argv>", and exits with the code chosen for it.
[ "$1" = python ] && { echo @PY@; exit 0; }
case "$*" in
  *" -n "*"--dist worksteal"*"not serial"*) pass=parallel code=$TECHNE_STUB_PARALLEL ;;
  *" -n "*) pass="workers on the serial pass" code=0 ;;
  *"-m serial"*) pass=serial code=$TECHNE_STUB_SERIAL ;;
  *) pass=unexpected code=99 ;;
esac
echo "$pass | ${TECHNE_GUARD_PYTHON-} | $*" >>"$TECHNE_STUB_LOG"
exit "$code"
"""


@pytest.mark.parametrize("target", ["test-unit", "test-hooks-oldest"])
@pytest.mark.parametrize(
    ("parallel", "serial", "passes", "ran"),
    [
        (0, 0, True, ["parallel", "serial"]),
        (1, 0, False, ["parallel", "serial"]),
        (0, 1, False, ["parallel", "serial"]),
        (1, 1, False, ["parallel", "serial"]),
        (0, 5, True, ["parallel", "serial"]),  # nothing marked serial among the paths
        (5, 0, False, ["parallel", "serial"]),  # nothing collected in the parallel pass
        (2, 0, False, ["parallel"]),  # interrupted: no second pass to interrupt again
    ],
)
def test_both_passes_run_and_either_failing_fails_the_target(
    tmp_path, target, parallel, serial, passes, ran
):
    assert HOOK_TESTS, "no HOOK_TESTS list in the Makefile"
    bindir = tmp_path / "bin"
    bindir.mkdir()
    (bindir / "uv").write_text(STUB.replace("@PY@", sys.executable))
    (bindir / "uv").chmod(0o755)
    log = tmp_path / "passes"
    # An outer make's flags (-i, -k) would change how this inner one treats a failed command.
    outer = ("MAKEFLAGS", "MFLAGS", "MAKELEVEL", "TECHNE_GUARD_PYTHON")
    env = {k: v for k, v in os.environ.items() if k not in outer}
    env |= {
        "PATH": f"{bindir}:{os.environ['PATH']}",
        "TECHNE_STUB_LOG": str(log),
        "TECHNE_STUB_PARALLEL": str(parallel),
        "TECHNE_STUB_SERIAL": str(serial),
    }
    # The stub answers in milliseconds; a real uv reached past it would start the whole suite.
    done = subprocess.run(
        ["make", "-s", target],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert (done.returncode == 0) is passes, done.stderr
    lines = [line.split(" | ") for line in (log.read_text() if log.exists() else "").splitlines()]
    assert [name for name, _, _ in lines] == ran, done.stderr
    for _, guard_python, argv in lines:
        if target == "test-hooks-oldest":
            # Both passes run the hooks on the oldest python, over the hook test files only.
            assert guard_python == sys.executable
            assert all(path in argv.split() for path in HOOK_TESTS.group(1).split())
        else:
            assert guard_python == "" and "tests/" not in argv
    if parallel not in (0, 2):
        assert f"parallel pass failed (exit {parallel})" in done.stderr
    if parallel == 2:
        assert "serial pass skipped" in done.stderr
    if serial not in (0, 5) and parallel != 2:
        assert f"serial pass failed (exit {serial})" in done.stderr


@pytest.mark.parametrize("target", ["test-unit", "test-hooks-oldest"])
@pytest.mark.parametrize("asked", [True, False])
def test_each_pass_keeps_its_own_results_file(tmp_path, target, asked):
    """CI's summary reads one JUnit file per pass, so the serial pass must not write over the
    parallel one's, and both take PYTEST_ARGS. Neither flag is there unless asked for."""
    results = tmp_path / "results"
    given = [f"PYTEST_JUNIT_DIR={results}", "PYTEST_ARGS=--durations=25"] if asked else []
    skip = ("MAKEFLAGS", "MFLAGS", "MAKELEVEL", "PYTEST_JUNIT_DIR", "PYTEST_ARGS")
    recipe = subprocess.run(
        ["make", "-n", target, *given],
        cwd=ROOT,
        env={k: v for k, v in os.environ.items() if k not in skip},
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    parallel, split, serial = recipe.partition(" || p=$?")
    assert split and "-m serial" in serial, recipe
    for name, line in (("parallel", parallel), ("serial", serial)):
        files = re.findall(r"--junitxml=(\S+)", line)
        assert files == ([f"{results}/{name}.xml"] if asked else []), line
        assert ("--durations=25" in line) is asked, line


def test_only_the_command_line_can_narrow_the_suite():
    """`make test-changed` passes TEST_FILES to test-unit. One that a shell exported must not make
    a full run, `make validate` or CI skip the rest."""
    env = {k: v for k, v in os.environ.items() if k not in ("MAKEFLAGS", "MFLAGS", "MAKELEVEL")}
    env["TEST_FILES"] = "tests/test_seele.py"

    def recipe(*given: str) -> str:
        argv = ["make", "-n", "test-unit", *given]
        return subprocess.run(
            argv, cwd=ROOT, env=env, capture_output=True, text=True, check=True
        ).stdout

    assert "test_seele" not in recipe()
    assert recipe("TEST_FILES=tests/test_mentor.py").count("tests/test_mentor.py") == 2


@pytest.mark.parametrize("setting", ["", "PYTEST_WORKERS=", "PYTEST_WORKERS= ", "PYTEST_WORKERS=3"])
def test_the_worker_count_is_never_empty(setting):
    """An unset or empty PYTEST_WORKERS falls back to the CPU count; a number is used as given.
    nproc would count OMP_NUM_THREADS instead, so the recipe clears it."""
    env = {k: v for k, v in os.environ.items() if k not in ("PYTEST_WORKERS", "MAKEFLAGS")}
    env["OMP_NUM_THREADS"] = "1"
    if setting:  # from the environment, which make does not strip as it does its command line
        env["PYTEST_WORKERS"] = setting.partition("=")[2]
    recipe = subprocess.run(
        ["make", "-n", "test-unit"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    workers = re.search(r" -n (\S+) --dist worksteal", recipe)
    assert workers, recipe
    given = setting.partition("=")[2].strip()
    if given:
        assert workers.group(1) == given
    elif hasattr(os, "sched_getaffinity"):
        assert workers.group(1) == str(len(os.sched_getaffinity(0)))
    else:  # macOS: nproc only where coreutils put it, else xdist's auto
        assert workers.group(1) in (str(os.cpu_count()), "auto")
