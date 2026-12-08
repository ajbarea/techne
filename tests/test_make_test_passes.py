"""make test-unit and test-hooks-oldest run every test: the parallel pass deselects the cases
marked serial, so the serial pass must follow it, run even when the first pass failed, and fail
the target when it fails. The real recipes run here against a stub uv that answers each pass with
a chosen pytest exit code."""

from __future__ import annotations

import os
import pathlib
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent

STUB = """#!/bin/sh
# `uv python find` (test-hooks-oldest) gets a python; each pytest pass records itself and
# exits with the code chosen for it.
[ "$1" = python ] && { echo PYTHON; exit 0; }
case "$*" in
  *"not serial"*) echo parallel >>"$LOG"; exit "$PARALLEL" ;;
  *"-m serial"*) echo serial >>"$LOG"; exit "$SERIAL" ;;
esac
exit 99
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
    bindir = tmp_path / "bin"
    bindir.mkdir()
    (bindir / "uv").write_text(STUB.replace("PYTHON", sys.executable))
    (bindir / "uv").chmod(0o755)
    log = tmp_path / "passes"
    env = {
        **os.environ,
        "PATH": f"{bindir}:{os.environ['PATH']}",
        "LOG": str(log),
        "PARALLEL": str(parallel),
        "SERIAL": str(serial),
    }
    done = subprocess.run(
        ["make", "-s", target], cwd=ROOT, env=env, capture_output=True, text=True, check=False
    )
    assert (done.returncode == 0) is passes, done.stderr
    assert log.read_text().split() == ran
