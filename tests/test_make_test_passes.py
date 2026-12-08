"""make test-unit and test-hooks-oldest run every test: the parallel pass deselects the cases
marked serial, so the serial pass must follow it, and must run even when the first failed."""

from __future__ import annotations

import pathlib
import subprocess

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent


@pytest.mark.parametrize("target", ["test-unit", "test-hooks-oldest"])
def test_the_serial_pass_follows_the_parallel_one_whatever_it_returned(target):
    recipe = subprocess.run(
        ["make", "-n", target], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout
    parallel = recipe.index('-m "not serial"')
    assert " -n " in recipe[:parallel] and "--dist worksteal" in recipe[:parallel]
    after = recipe[parallel:]
    # "|| rc=" keeps the first pass's failure without stopping the shell before the second.
    assert "|| rc=$?;" in after and "-m serial" in after.split("|| rc=$?;", 1)[1]
