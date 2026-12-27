"""secret_check.py by itself: what counts as a verdict, and its limits. The scans it makes for a
whole run are in test_elenchus_foldback.py."""

from __future__ import annotations

import io
import subprocess
import sys

import pytest
from conftest import ROOT, _load, load_phylax_hooks

HOOKS = ROOT / "plugins" / "phylax" / "hooks"
SCRIPT = ROOT / "plugins" / "techne" / "skills" / "elenchus" / "scripts" / "secret_check.py"


@pytest.fixture
def check(tmp_path, monkeypatch):
    """Runs main() over a repo of three commits, with SCANNER as the body of gitleaks."""
    module = _load("secret_check", SCRIPT)
    load_phylax_hooks(monkeypatch, "secret_scan")
    repo = tmp_path / "repo"
    repo.mkdir()
    module.git(repo, "init", "-q")
    commits = []
    for n in range(3):
        (repo / "a.md").write_text(f"{n}\n")
        module.git(repo, "add", "a.md")
        module.git(repo, "commit", "-q", "-m", str(n))
        commits.append(module.git(repo, "rev-parse", "HEAD"))

    def run(scanner="", base=1, text="a title\n") -> int:
        tool = tmp_path / "bin" / "gitleaks"
        tool.parent.mkdir(exist_ok=True)
        tool.write_text(f"#!/bin/bash\necho ran >>{tmp_path}/ran\n{scanner}\n")
        tool.chmod(0o755)
        monkeypatch.setenv("PATH", str(tool.parent), prepend=":")
        monkeypatch.setattr(sys, "stdin", io.StringIO(text))
        argv = ["x", "--hooks", str(HOOKS), "--repo", str(repo)]
        argv += ["--base", commits[base], "--commit", commits[2]]
        monkeypatch.setattr(sys, "argv", argv)
        return module.main()

    return run


def test_the_commit_and_the_text_are_each_scanned(check, tmp_path, capsys):
    assert check() == 0
    assert (tmp_path / "ran").read_text().split() == ["ran", "ran"]
    assert capsys.readouterr().out.strip() == ""


@pytest.mark.parametrize("base", [0, 2])
def test_a_range_that_is_not_the_one_commit_is_no_verdict(check, base):
    with pytest.raises(ValueError, match="is not one commit on"):
        check(base=base)


def test_no_text_is_no_verdict(check):
    with pytest.raises(ValueError, match="no text to scan"):
        check(text="\n")


def test_a_scan_that_hangs_is_no_verdict(check, monkeypatch):
    (secret_scan,) = load_phylax_hooks(monkeypatch, "secret_scan")
    monkeypatch.setattr(secret_scan, "SCAN_TIMEOUT", 0.5)
    with pytest.raises(secret_scan.ScanError, match="timed out"):
        check("exec sleep 30")


def test_a_crash_does_not_end_as_a_refusal(tmp_path):
    out = subprocess.run(
        [sys.executable, str(SCRIPT), "--hooks", str(HOOKS), "--repo", str(tmp_path),
         "--base", "a", "--commit", "b"],
        input="x", capture_output=True, text=True, check=False,
    )  # fmt: skip
    assert out.returncode == 2 and out.stdout == "" and "no verdict" in out.stderr
