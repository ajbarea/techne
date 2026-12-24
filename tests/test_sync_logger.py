"""sync_logger.py: where a copy of the shared logger goes, and what --check reports."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SKILL = Path(__file__).resolve().parents[1] / "plugins" / "techne" / "skills" / "logging"
SYNC = SKILL / "scripts" / "sync_logger.py"
SHARED = SKILL / "templates" / "shared"
LOGGER = (SHARED / "applog.py").read_bytes()


def run(*args: object) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, SYNC, *map(str, args)], capture_output=True, text=True, check=False
    )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "app"
    root.mkdir()
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    return root


def test_a_copy_is_added_found_again_and_checked(repo: Path) -> None:
    assert run("--check", repo).returncode == 1  # no copy is not a pass
    assert "no copy" in run("--check", repo).stdout
    for rel in ("src/app/applog.py", "tests/log_samples.jsonl"):
        assert run("--add", rel, repo).stdout == f"app: {rel} added\n"
        assert (repo / rel).read_bytes() == (SHARED / Path(rel).name).read_bytes()
    done = run("--check", repo)
    assert (done.returncode, done.stdout) == (0, "shared logger copies match\n")


def test_drift_is_reported_then_repaired_in_every_copy(repo: Path) -> None:
    for rel in ("a/applog.py", "b/applog.py"):
        run("--add", rel, repo)
        with (repo / rel).open("a") as f:
            f.write("# local fix\n")
    done = run("--check", repo)
    assert (done.returncode, done.stdout) == (
        1,
        "app: a/applog.py differs\napp: b/applog.py differs\n",
    )
    assert b"local fix" in (repo / "a/applog.py").read_bytes()  # a check writes nothing
    assert run(repo).returncode == 0
    assert (repo / "a/applog.py").read_bytes() == (repo / "b/applog.py").read_bytes() == LOGGER


def test_a_reformatted_or_unmarked_copy_does_not_pass(repo: Path) -> None:
    (repo / "applog.py").write_bytes(LOGGER.replace(b"\n", b"\r\n"))
    assert run("--check", repo).returncode == 1


def test_a_repos_own_file_and_a_symlink_are_refused(repo: Path, tmp_path: Path) -> None:
    (repo / "applog.py").write_text("mine = 1\n")
    done = run(repo)
    assert done.returncode == 1 and "own version, refused" in done.stdout
    assert (repo / "applog.py").read_text() == "mine = 1\n"
    assert run("--force", repo).returncode == 0
    (repo / "applog.py").unlink()
    outside = tmp_path / "outside.py"
    outside.write_bytes(LOGGER + b"#\n")
    (repo / "applog.py").symlink_to(outside)
    done = run("--force", repo)
    assert done.returncode == 1 and "symlink" in done.stdout
    assert outside.read_bytes() == LOGGER + b"#\n"


@pytest.mark.parametrize("path", ["../applog.py", "/tmp/applog.py", "src/logger.py"])
def test_a_path_outside_the_repo_or_a_new_name_is_a_usage_error(repo: Path, path: str) -> None:
    assert run("--add", path, repo).returncode == 2


def test_a_folder_that_is_no_repository_is_named(tmp_path: Path) -> None:
    done = run("--check", tmp_path)
    assert done.returncode == 1 and str(tmp_path) in done.stderr


def test_techne_itself_is_never_overwritten_from_another_checkout(tmp_path: Path) -> None:
    """The plugin cache, or a second worktree, holds a script beside older canonical files."""
    plugin = SKILL.parents[1]
    cache = tmp_path / "cache" / "techne"
    for part in ("skills/logging", "_shared"):
        shutil.copytree(plugin / part, cache / part)
    source = (
        tmp_path / "work" / "plugins" / "techne" / "skills" / "logging" / "templates" / "shared"
    )
    source.mkdir(parents=True)
    newer = LOGGER + b"# a change not released yet\n"
    (source / "applog.py").write_bytes(newer)
    subprocess.run(["git", "init", "-q", str(tmp_path / "work")], check=True)
    for how in ([], ["--force"], ["--check"]):
        done = subprocess.run(
            [
                sys.executable,
                cache / "skills/logging/scripts/sync_logger.py",
                *how,
                tmp_path / "work",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        assert done.returncode == 1 and "no copy" in done.stdout
        assert (source / "applog.py").read_bytes() == newer


def test_a_deleted_or_renamed_copy_does_not_pass(repo: Path) -> None:
    for rel in ("src/applog.py", "tests/log_samples.jsonl"):
        run("--add", rel, repo)
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    (repo / "src/applog.py").rename(repo / "src/jsonlog.py")
    done = run("--check", repo)
    assert done.returncode == 1
    assert "src/applog.py missing" in done.stdout
    assert "src/jsonlog.py is a copy under another name" in done.stdout


def test_a_page_that_names_the_folder_is_no_copy(repo: Path) -> None:
    run("--add", "applog.py", repo)
    said = (
        "The canonical copy is in techne (plugins/techne/skills/logging/templates/shared/); edit it"
    )
    (repo / "README.md").write_text(said)
    assert run("--check", repo).stdout == "shared logger copies match\n"


@pytest.mark.parametrize("name", ["LITERAL", "NOGLOB", "GLOB", "ICASE"])
def test_gits_pathspec_variables_do_not_hide_a_renamed_copy(
    repo: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    (repo / "a").mkdir()
    (repo / "a/logger.py").write_bytes(LOGGER)
    monkeypatch.setenv(f"GIT_{name}_PATHSPECS", "1")
    assert "a/logger.py is a copy under another name" in run("--check", repo).stdout


def test_a_copy_git_calls_binary_or_seen_from_a_subfolder_is_found(repo: Path) -> None:
    (repo / "a").mkdir()
    (repo / "a/lines.jsonl").write_bytes((SHARED / "log_samples.jsonl").read_bytes())
    (repo / ".gitattributes").write_text("*.jsonl -diff\n")
    subprocess.run(["git", "-C", str(repo), "config", "grep.fullName", "true"], check=True)
    said = "lines.jsonl is a copy under another name"
    assert said in run("--check", repo).stdout and said in run("--check", repo / "a").stdout


@pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0, reason="needs a folder it cannot read")
def test_a_folder_git_cannot_read_does_not_stop_the_check(repo: Path) -> None:
    run("--add", "applog.py", repo)
    (repo / "closed").mkdir(mode=0)
    done = run("--check", repo)
    (repo / "closed").chmod(0o700)
    assert (done.returncode, done.stdout) == (0, "shared logger copies match\n")


def test_a_dangling_link_and_a_folder_in_the_way_are_refused(repo: Path) -> None:
    (repo / "applog.py").symlink_to("nowhere")
    assert "symlink, refused" in run("--check", repo).stdout
    (repo / "log_schema.json").mkdir()
    done = run("--add", "log_schema.json", repo)
    assert done.returncode == 1 and "is a folder, refused" in done.stdout


def test_a_mistyped_repo_makes_no_folder_and_stops_no_other(repo: Path, tmp_path: Path) -> None:
    done = run("--add", "src/applog.py", tmp_path / "no" / "such", repo)
    assert done.returncode == 1 and "no/such" in done.stderr
    assert not (tmp_path / "no").exists() and (repo / "src/applog.py").exists()


def test_a_git_variable_from_a_hook_does_not_pick_another_repo(repo: Path, tmp_path: Path) -> None:
    run("--add", "applog.py", repo)
    other = tmp_path / "other"
    subprocess.run(["git", "init", "-q", str(other)], check=True)
    done = subprocess.run(
        [sys.executable, SYNC, "--check", str(repo)],
        env={**os.environ, "GIT_DIR": str(other / ".git"), "GIT_WORK_TREE": str(other)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert (done.returncode, done.stdout) == (0, "shared logger copies match\n")


def test_an_ignored_copy_is_left_alone_and_techne_itself_is_not_its_own_copy(repo: Path) -> None:
    (repo / ".gitignore").write_text(".venv/\n")
    (repo / ".venv").mkdir()
    (repo / ".venv/applog.py").write_text("old\n")
    assert "no copy" in run("--check", repo).stdout
    assert "no copy" in run("--check", SKILL.parents[3]).stdout


def test_a_symlinked_folder_cannot_carry_a_copy_outside_the_repo(
    repo: Path, tmp_path: Path
) -> None:
    (tmp_path / "elsewhere").mkdir()
    (repo / "src").symlink_to(tmp_path / "elsewhere")
    assert run("--add", "src/applog.py", repo).returncode == 1
    assert not (tmp_path / "elsewhere/applog.py").exists()
