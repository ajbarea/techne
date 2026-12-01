"""The cleanup composite action (.github/actions/cleanup): its step run the way a runner runs it,
with GITHUB_ACTION_PATH set and the caller's checkout as the workspace."""

from __future__ import annotations

import os
import subprocess
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
ACTION = ROOT / ".github/actions/cleanup"


def step() -> str:
    """The action's one `run: |` block, dedented."""
    text = (ACTION / "action.yml").read_text(encoding="utf-8")
    body = text.split("      run: |\n", 1)[1]
    block = []
    for line in body.splitlines():
        if line.strip() and not line.startswith("        "):
            break
        block.append(line)
    return textwrap.dedent("\n".join(block)) + "\n"


def run_step(workspace: Path, directory: str = ".", dates: str = "false"):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env |= {"GITHUB_ACTION_PATH": str(ACTION), "CLEANUP_DIR": directory, "DATES": dates}
    return subprocess.run(
        ["bash", "-c", step()],
        cwd=workspace,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def checkout(tmp_path: Path, files: dict[str, str]) -> Path:
    repo = tmp_path / "workspace"
    repo.mkdir()
    for rel, text in files.items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text(text, encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    return repo


EXPIRED = {"notes/draft.md": "---\nowner: heph\nexpires: 2020-01-01\n---\nx\n"}
CONFIG = {".claude/skill-context.md": "## cleanup\n- transient: notes/*.md\n"}


def test_the_step_runs_the_script_beside_the_action(tmp_path):
    # ../../../ from the action folder is the techne checkout the caller pinned.
    repo = checkout(tmp_path, {"IMPL.md": "# I\n"})
    res = run_step(repo)
    assert res.returncode == 0, res.stderr
    assert "cleanup ✓" in res.stdout


@pytest.mark.parametrize(("dates", "code"), [("true", 1), ("false", 0)])
def test_dates_decides_whether_an_expired_file_fails(tmp_path, dates, code):
    repo = checkout(tmp_path, {**CONFIG, **EXPIRED})
    res = run_step(repo, dates=dates)
    assert res.returncode == code, res.stdout + res.stderr
    assert ("notes/draft.md" in res.stdout) is (dates == "true")


@pytest.mark.parametrize("dates", ["True", "yes", "", "1"])
def test_a_dates_value_other_than_true_or_false_fails(tmp_path, dates):
    # Composite inputs are strings: a typo must not silently skip the dated half.
    res = run_step(checkout(tmp_path, {**CONFIG, **EXPIRED}), dates=dates)
    assert res.returncode == 1
    assert "dates must be true or false" in res.stdout


@pytest.mark.parametrize("where", ["empty", "git-dir", "bare"])
def test_a_workspace_with_no_checkout_fails(tmp_path, where):
    # No actions/checkout before the step leaves an empty workspace: the gate must not pass.
    # Inside a .git folder or a bare repo git answers `false` with exit 0: no work tree either.
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    directory = "."
    if where == "git-dir":
        subprocess.run(["git", "init", "-q", str(workspace)], check=True)
        directory = ".git"
    elif where == "bare":
        subprocess.run(["git", "init", "-q", "--bare", str(workspace)], check=True)
    res = run_step(workspace, directory=directory)
    assert res.returncode == 1
    assert "run actions/checkout before this action" in res.stdout


def test_a_directory_input_is_checked_from_the_workspace(tmp_path):
    repo = checkout(tmp_path, {**CONFIG, **EXPIRED})
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    res = run_step(outside, directory=str(repo), dates="true")
    assert res.returncode == 1 and "notes/draft.md" in res.stdout


def test_the_action_keeps_expressions_out_of_its_shell():
    # An input interpolated into `run:` is shell text a caller controls (zizmor's
    # template-injection); the step reads inputs from env instead.
    assert "${{" not in step()


def test_techne_runs_the_action_on_every_pull_request():
    # A wrong script path then fails techne's own PR, not a sister's Monday run.
    validate = (ROOT / ".github/workflows/validate.yml").read_text(encoding="utf-8")
    assert "uses: $/.github/actions/cleanup\n" in validate
    weekly = (ROOT / ".github/workflows/cleanup-weekly.yml").read_text(encoding="utf-8")
    assert "uses: $/.github/actions/cleanup\n" in weekly and "dates: true" in weekly
