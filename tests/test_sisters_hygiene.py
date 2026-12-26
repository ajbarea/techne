"""Tests for techne:sisters' hygiene survey and its clean mode.

The failure this script cannot recover from is deleting work: a branch with
commits nobody merged, a worktree another session is standing in, a branch that
moved between the plan being shown and being applied. Each test below builds
real repositories (a bare origin and a clone) so git itself decides ancestry,
and only the GitHub PR lookup is faked.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest
from conftest import HYGIENE_SCRIPT, REAL_ROSTER, ROOT

if TYPE_CHECKING:
    from collections.abc import Callable

    from hygiene import Item

ME = "ajbarea"
NO_ISSUES = {"data": {"repository": {"issues": {"nodes": []}}}}

DEV_LOG = "=" * 78 + "\ntechne dev runner — session log\n"  # how the dev runner opens a log


def sh(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


def commit(cwd: Path, name: str) -> str:
    (cwd / name).write_text(name)
    sh(cwd, "add", name)
    sh(cwd, "commit", "-q", "-m", name)
    return sh(cwd, "rev-parse", "HEAD")


def pr(number: int, state: str, head: str, author: str = ME, base: str = "main") -> dict:
    return {
        "number": number,
        "state": state,
        "headRefOid": head,
        "baseRefName": base,
        "author": {"login": author},
    }


@pytest.fixture(autouse=True)
def _private_cache(monkeypatch, tmp_path):
    """The log, lock and stamp of `--auto` are never this machine's."""
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg-cache"))


def test_no_test_can_reach_this_machines_repos(hy, tmp_path):
    """Breaking the guard against `--no-fetch --auto` once ran the real cleanup from its test."""
    assert not hy.TECHNE_TOML.exists()
    assert hy.cache_dir().is_relative_to(tmp_path)
    assert not list(Path.home().iterdir())
    assert not list(Path.cwd().iterdir())
    with pytest.raises(SystemExit):
        hy.run_auto([], [], 0)


@pytest.mark.parametrize("entry", ["run_auto", "auto_main", "apply", "remove_folder"])
def test_a_removal_on_the_real_roster_fails_its_test(hy, monkeypatch, entry):
    """Shown on a stand-in for the real one, and with the removal itself taken out."""
    monkeypatch.setattr(hy, "TECHNE_TOML", REAL_ROSTER)

    def went_on(*args, **kwargs):
        raise AssertionError("it went on")

    monkeypatch.setattr(hy, "load_sisters", went_on)
    monkeypatch.setattr(hy, "sp", went_on)
    args = {
        "run_auto": ([], [], 0),
        "auto_main": (hook_args(),),
        "apply": (Path("plan.json"),),
        "remove_folder": ("/repo", "/repo/wt", "/repo/.git/worktrees/wt"),
    }[entry]
    with pytest.raises(pytest.fail.Exception, match="this machine's own roster"):
        getattr(hy, entry)(*args)


@pytest.fixture
def fleet(tmp_path, monkeypatch, hy):
    """A clone of a bare origin, idle and unobserved unless a test says otherwise."""
    for key, value in {
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@t",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@t",
        "GIT_CONFIG_GLOBAL": str(tmp_path / "gitconfig"),
        "GIT_CONFIG_NOSYSTEM": "1",  # GitHub's runners set up Git LFS there
    }.items():
        monkeypatch.setenv(key, value)
    origin, clone = tmp_path / "origin.git", tmp_path / "repo"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    subprocess.run(["git", "clone", "-q", str(origin), str(clone)], check=True)
    sh(clone, "checkout", "-q", "-b", "main")
    commit(clone, "base")
    sh(clone, "push", "-q", "-u", "origin", "main")
    sh(clone, "remote", "set-head", "origin", "main")

    monkeypatch.setattr(hy, "busy_paths", lambda: [])
    monkeypatch.setattr(hy, "default_branch", lambda slug: "main")
    monkeypatch.setattr(hy, "IDLE_SECONDS", 0)
    monkeypatch.setattr(
        hy, "load_sisters", lambda names: ([("repo", f"{ME}/repo", str(clone))], ME)
    )

    class Fleet:
        path = clone

        def __init__(self) -> None:
            self.prs = hy.PRs()

        def branch(self, name: str, *files: str) -> str:
            sh(clone, "checkout", "-q", "-b", name, "main")
            tip = sh(clone, "rev-parse", "HEAD")
            for f in files:
                tip = commit(clone, f)
            sh(clone, "checkout", "-q", "main")
            return tip

        def survey(self) -> dict[tuple[str, str], Item]:
            (repo,) = hy.survey(hy.load_sisters([])[0], ME)
            assert not repo.error, repo.error
            return {(i.kind, i.name): i for i in repo.items}

        def plan(self, tmp: Path) -> Path:
            (repo,) = hy.survey(hy.load_sisters([])[0], ME)
            remove = [
                {"repo": "repo", "kind": i.kind, "name": i.name, "sha": i.sha}
                for i in repo.items
                if i.group == "remove"
            ]
            out = tmp / "plan.json"
            out.write_text(json.dumps({"remove": remove}))
            return out

    f = Fleet()

    def fetch_prs(slug: str):
        f.prs.heads |= {p["headRefOid"] for p in f.prs.values() if p["state"] != "OPEN"}
        return f.prs

    monkeypatch.setattr(hy, "fetch_prs", fetch_prs)
    monkeypatch.setattr(hy, "fetch_issue_links", lambda slug: NO_ISSUES)
    monkeypatch.setattr(hy, "canonical_slug", lambda slug: slug)
    return f


def local_branches(path: Path) -> set[str]:
    return set(sh(path, "for-each-ref", "--format=%(refname:short)", "refs/heads/").split())


# ------------------------------------------------------------- branches --


def test_a_squash_merged_branch_is_removable_although_main_lacks_its_commits(fleet):
    tip = fleet.branch("feat/a", "a1", "a2")
    fleet.prs["feat/a"] = pr(1, "MERGED", tip)
    item = fleet.survey()[("local-branch", "feat/a")]
    assert (item.group, item.reason) == ("remove", "PR #1 merged")


def test_commits_added_after_the_merge_hold_the_branch(fleet):
    merged = fleet.branch("feat/a", "a1")
    fleet.prs["feat/a"] = pr(1, "MERGED", merged)
    sh(fleet.path, "checkout", "-q", "feat/a")
    commit(fleet.path, "later")
    sh(fleet.path, "checkout", "-q", "main")
    item = fleet.survey()[("local-branch", "feat/a")]
    assert item.group == "review"
    assert "1 commit(s) added after PR #1 merged" in item.reason


def test_a_tip_the_pr_head_contains_is_finished(fleet):
    early = fleet.branch("feat/a", "a1")
    sh(fleet.path, "checkout", "-q", "feat/a")
    head = commit(fleet.path, "a2")
    sh(fleet.path, "checkout", "-q", "main")
    sh(fleet.path, "update-ref", "refs/heads/feat/a", early)  # local copy is behind the PR
    fleet.prs["feat/a"] = pr(1, "MERGED", head)
    assert fleet.survey()[("local-branch", "feat/a")].group == "remove"


def test_a_pr_head_that_is_not_in_the_clone_holds_the_branch(fleet):
    tip = fleet.branch("feat/a", "a1")
    fleet.prs["feat/a"] = pr(1, "MERGED", "0" * 40)
    assert tip
    item = fleet.survey()[("local-branch", "feat/a")]
    assert (item.group, item.reason) == ("review", "tip differs from PR #1's head")


def test_a_closed_unmerged_pr_is_for_a_person_to_decide(fleet):
    fleet.prs["feat/a"] = pr(1, "CLOSED", fleet.branch("feat/a", "a1"))
    assert fleet.survey()[("local-branch", "feat/a")].group == "review"


def test_an_open_pr_is_information_not_a_problem(fleet):
    fleet.prs["feat/a"] = pr(1, "OPEN", fleet.branch("feat/a", "a1"))
    assert fleet.survey()[("local-branch", "feat/a")].group == "info"


def test_a_branch_with_no_pr_and_unmerged_commits_is_held(fleet):
    fleet.branch("wip", "w1", "w2")
    item = fleet.survey()[("local-branch", "wip")]
    assert (item.group, item.reason) == ("review", "no PR; 2 commit(s) not in main")


def test_a_branch_with_no_pr_already_in_main_is_removable(fleet):
    fleet.branch("spent")
    assert fleet.survey()[("local-branch", "spent")].group == "remove"


def test_a_branch_checked_out_in_the_main_checkout_is_held(fleet):
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    sh(fleet.path, "checkout", "-q", "feat/a")
    item = fleet.survey()[("local-branch", "feat/a")]
    assert item.group == "review"
    assert "checked out in the main checkout" in item.reason


# ------------------------------------------------------------ worktrees --


def add_worktree(fleet, name: str, branch: str) -> Path:
    path = fleet.path / ".claude" / "worktrees" / name
    sh(fleet.path, "worktree", "add", "-q", str(path), branch)
    return path


def test_a_clean_idle_worktree_on_a_merged_branch_is_removable(fleet):
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    add_worktree(fleet, "a", "feat/a")
    items = fleet.survey()
    assert items[("worktree", ".claude/worktrees/a")].group == "remove"
    assert ("local-branch", "feat/a") not in items  # goes with its worktree


@pytest.mark.parametrize(
    ("setup", "expected"),
    [
        ("dirty", "1 uncommitted change(s)"),
        ("busy", "a live process is using it"),
        ("recent", "active 0 min ago"),
        ("locked", "locked"),
    ],
)
def test_a_worktree_someone_may_be_using_is_held(fleet, hy, monkeypatch, setup, expected):
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    path = add_worktree(fleet, "a", "feat/a")
    if setup == "dirty":
        (path / "a1").write_text("edited")
    elif setup == "busy":
        monkeypatch.setattr(hy, "busy_paths", lambda: [str(path / "src")])
    elif setup == "recent":
        monkeypatch.setattr(hy, "IDLE_SECONDS", 3600)
    else:
        sh(fleet.path, "worktree", "lock", str(path))
    item = fleet.survey()[("worktree", ".claude/worktrees/a")]
    assert item.group == "review"
    assert expected in item.reason


@pytest.mark.parametrize(
    ("setup", "flagged"),
    [
        ("stale", True),
        ("main-moved", True),  # main rewrote its IMPL.md after the branch left
        ("not-utf8", True),
        ("rewritten", False),
        ("squash-merged", False),  # main now carries the branch's own IMPL.md
        ("clean", False),
        ("recent", False),
        ("no-impl", False),
        ("detached", False),
        ("pr-merged", False),  # a finished branch's stray edits: held after merge instead
        ("unsure", False),  # too many ignored files to tell whether it is idle
    ],
)
def test_a_dirty_idle_worktree_that_never_described_itself_is_not_resumable(
    fleet, hy, monkeypatch, setup, flagged
):
    def on_main(text: bytes) -> None:
        (fleet.path / "IMPL.md").write_bytes(text)
        sh(fleet.path, "add", "IMPL.md")
        sh(fleet.path, "commit", "-q", "-m", "impl")
        sh(fleet.path, "push", "-q", "origin", "main")

    if setup != "no-impl":
        on_main(b"caf\xe9 slice\n" if setup == "not-utf8" else b"slice A\n")
    fleet.branch("feat/a")
    if setup == "detached":
        path = fleet.path / ".claude" / "worktrees" / "a"
        sh(fleet.path, "worktree", "add", "-q", "--detach", str(path), "main")
    else:
        path = add_worktree(fleet, "a", "feat/a")
    if setup != "clean":
        (path / "work.rs").write_text("unsaved")
    if setup == "rewritten":
        (path / "IMPL.md").write_text("Current slice: work.rs")
    elif setup == "squash-merged":
        commit(path, "IMPL.md")  # the branch's own IMPL.md, content "IMPL.md"
        on_main(b"IMPL.md")
    elif setup == "main-moved":
        on_main(b"slice B\n")
    elif setup == "recent":
        monkeypatch.setattr(hy, "IDLE_SECONDS", 3600)
    elif setup == "unsure":
        monkeypatch.setattr(hy, "ACTIVITY_FILE_CAP", 0)
        (fleet.path / ".git" / "info" / "exclude").write_text("build/\n")
        (path / "build").mkdir()
        (path / "build" / "out.o").write_text("x")
    elif setup == "pr-merged":
        fleet.prs["feat/a"] = pr(1, "MERGED", sh(fleet.path, "rev-parse", "feat/a"))
    item = fleet.survey()[("worktree", ".claude/worktrees/a")]
    assert (hy.UNRESUMABLE + "origin/main" in item.reason) is flagged, item.reason


def test_a_detached_worktree_with_its_own_commits_is_held(fleet):
    path = fleet.path / ".claude" / "worktrees" / "preview"
    sh(fleet.path, "worktree", "add", "-q", "--detach", str(path), "main")
    commit(path, "local-merge")
    assert fleet.survey()[("worktree", ".claude/worktrees/preview")].group == "review"


def test_a_worktree_whose_directory_is_gone_is_for_a_person(fleet):
    import shutil

    fleet.branch("x")
    path = add_worktree(fleet, "gone", "x")
    shutil.rmtree(path)
    assert fleet.survey()[("prune", ".claude/worktrees/gone")].group == "review"


# ---------------------------------------------------------- stale index --


def advance_branch_elsewhere(
    fleet, branch: str, files: dict[str, str], chmod=(), binary=None, remove=()
):
    """Commit FILES, BINARY, +x on CHMOD and the removal of REMOVE onto BRANCH from a detached
    main checkout."""
    old = sh(fleet.path, "rev-parse", branch)
    sh(fleet.path, "checkout", "-q", "--detach", old)
    for name in remove:
        sh(fleet.path, "rm", "-q", name)
    for name, data in (binary or {}).items():
        (fleet.path / name).write_bytes(data)
        sh(fleet.path, "add", name)
    for name, text in files.items():
        (fleet.path / name).write_text(text)
        sh(fleet.path, "add", name)
    for name in chmod:
        (fleet.path / name).chmod(0o755)
        sh(fleet.path, "add", name)
    sh(fleet.path, "commit", "-q", "-m", f"advance {branch}")
    new = sh(fleet.path, "rev-parse", "HEAD")
    sh(fleet.path, "checkout", "-q", "main")
    sh(fleet.path, "update-ref", f"refs/heads/{branch}", new)
    return new


def test_stale_index_flags_only_ref_moved_worktree(fleet, hy):
    fleet.prs["feat/clean"] = pr(1, "MERGED", fleet.branch("feat/clean", "c1"))
    add_worktree(fleet, "clean", "feat/clean")

    fleet.branch("feat/staged", "s1")
    staged_wt = add_worktree(fleet, "staged", "feat/staged")
    (staged_wt / "s1").write_text("real staged edit")
    sh(staged_wt, "add", "s1")

    fleet.branch("feat/moved", "m1", "m2")
    moved_wt = add_worktree(fleet, "moved", "feat/moved")
    advance_branch_elsewhere(fleet, "feat/moved", {"m1": "updated", "m3": "added"})

    items = fleet.survey()

    clean_item = items[("worktree", ".claude/worktrees/clean")]
    assert clean_item.group == "remove"
    assert hy.STALE_INDEX not in clean_item.reason

    staged_item = items[("worktree", ".claude/worktrees/staged")]
    assert staged_item.group == "review"
    assert "1 uncommitted change(s)" in staged_item.reason
    assert hy.STALE_INDEX not in staged_item.reason

    moved_item = items[("worktree", ".claude/worktrees/moved")]
    assert moved_item.group == "review"
    assert hy.STALE_INDEX in moved_item.reason
    assert "feat/moved" in moved_item.reason
    assert "2 file(s) still hold" in moved_item.reason
    assert "git add -A" in moved_item.reason
    assert "git stash push -u -m stale-feat/moved-" in moved_item.reason
    assert hy.UNCOMMITTED not in moved_item.reason
    assert hy.UNRESUMABLE not in moved_item.reason
    assert moved_wt.exists()
    assert (moved_wt / "m1").read_text() == "m1"
    assert not (moved_wt / "m3").exists()


def test_stale_index_flags_an_active_worktree_too(fleet, hy, monkeypatch):
    # A session at work on the old files is the one about to run `git add -A`.
    monkeypatch.setattr(hy, "IDLE_SECONDS", 3600)
    fleet.branch("feat/moved", "m1", "m2")
    wt = add_worktree(fleet, "moved", "feat/moved")
    advance_branch_elsewhere(fleet, "feat/moved", {"m1": "updated", "m2": "updated"})
    (wt / "m1").write_text("an edit made just now")

    item = fleet.survey()[("worktree", ".claude/worktrees/moved")]
    assert "active 0 min ago" in item.reason
    assert hy.STALE_INDEX in item.reason
    assert "2 file(s) still hold" in item.reason


def test_stale_index_never_suggests_removal_over_untracked_files(fleet, hy):
    fleet.branch("feat/moved", "m1")
    wt = add_worktree(fleet, "moved", "feat/moved")
    advance_branch_elsewhere(fleet, "feat/moved", {"m1": "updated"})
    (wt / "notes.txt").write_text("not in any commit")

    item = fleet.survey()[("worktree", ".claude/worktrees/moved")]
    assert hy.STALE_INDEX in item.reason
    assert "remove the worktree" not in item.reason
    assert "git stash push -u" in item.reason


def test_stale_index_is_not_flagged_without_a_reflog(fleet, hy):
    # Against an ancestor, an intended `git revert --no-commit HEAD` looks the same, and the
    # advice would throw it away.
    fleet.branch("feat/moved", "m1")
    moved_wt = add_worktree(fleet, "moved", "feat/moved")
    advance_branch_elsewhere(fleet, "feat/moved", {"m1": "updated"})
    gitdir = Path(sh(moved_wt, "rev-parse", "--absolute-git-dir"))
    (gitdir / "logs" / "HEAD").unlink()

    item = fleet.survey()[("worktree", ".claude/worktrees/moved")]
    assert hy.STALE_INDEX not in item.reason
    assert "1 uncommitted change(s)" in item.reason


def test_stale_index_survives_a_new_file_added_on_the_old_files(fleet, hy):
    fleet.branch("feat/moved", "m1")
    wt = add_worktree(fleet, "moved", "feat/moved")
    advance_branch_elsewhere(fleet, "feat/moved", {"m1": "updated"})
    (wt / "fresh.txt").write_text("new")
    sh(wt, "add", "fresh.txt")

    item = fleet.survey()[("worktree", ".claude/worktrees/moved")]
    assert hy.STALE_INDEX in item.reason


def test_the_stale_index_check_does_not_write_the_index(fleet, hy):
    fleet.branch("feat/moved", "m1")
    wt = add_worktree(fleet, "moved", "feat/moved")
    advance_branch_elsewhere(fleet, "feat/moved", {"m1": "updated"})
    (wt / "fresh.txt").write_text("new")
    sh(wt, "add", "fresh.txt")  # leaves the index's cached tree out of date, as write-tree fixes
    index = Path(sh(wt, "rev-parse", "--git-path", "index"))
    if not index.is_absolute():
        index = wt / index
    before = index.stat().st_mtime_ns
    assert hy.STALE_INDEX in fleet.survey()[("worktree", ".claude/worktrees/moved")].reason
    assert index.stat().st_mtime_ns == before


def test_stale_index_detects_non_ancestor_ref_move_such_as_rebase(fleet, hy):
    c1 = fleet.branch("feat/rebased", "r1")
    wt = add_worktree(fleet, "rebased", "feat/rebased")
    sh(fleet.path, "checkout", "-q", "--detach", f"{c1}~1")
    commit(fleet.path, "r2")
    new = sh(fleet.path, "rev-parse", "HEAD")
    sh(fleet.path, "checkout", "-q", "main")
    sh(fleet.path, "update-ref", "refs/heads/feat/rebased", new)

    item = fleet.survey()[("worktree", ".claude/worktrees/rebased")]
    assert hy.STALE_INDEX in item.reason
    assert "2 file(s) still hold" in item.reason
    assert wt.exists()


def test_stale_index_warns_before_reset_when_unstaged_edits_coexist(fleet, hy):
    fleet.branch("feat/moved", "m1", "m2")
    wt = add_worktree(fleet, "moved", "feat/moved")
    advance_branch_elsewhere(fleet, "feat/moved", {"m1": "updated", "m2": "updated"})
    (wt / "m1").write_text("local unsaved edit")

    item = fleet.survey()[("worktree", ".claude/worktrees/moved")]
    assert hy.STALE_INDEX in item.reason
    assert "2 file(s) still hold" in item.reason
    assert "1 uncommitted change(s)" in item.reason
    assert "git stash push -u" in item.reason
    assert "reset --hard" not in item.reason


def test_stale_index_with_a_real_edit_holds_merged_worktree_in_auto_and_execute(fleet, auto, hy):
    fleet.branch("feat/moved", "m1")
    wt = add_worktree(fleet, "moved", "feat/moved")
    new = advance_branch_elsewhere(fleet, "feat/moved", {"m1": "updated"})
    fleet.prs["feat/moved"] = pr(7, "MERGED", new)
    (wt / "mine.txt").write_text("a real staged edit on the old files")
    sh(wt, "add", "mine.txt")

    text = auto()
    assert wt.exists()
    assert "Held after merge (1):" in text
    assert hy.STALE_INDEX in text
    assert "1 uncommitted change(s)" in text
    assert "Removed" not in text

    repo = hy.Repo("repo", f"{ME}/repo", str(fleet.path))
    item = hy.Item(
        "worktree",
        ".claude/worktrees/moved",
        "remove",
        "",
        sha=new,
        path=str(wt),
        branch="feat/moved",
        pr_number=7,
        pr_head=new,
    )
    with pytest.raises(RuntimeError, match=hy.STALE_INDEX):
        hy.execute(repo, item)
    assert wt.exists()
    assert sh(wt, "symbolic-ref", "HEAD") == "refs/heads/feat/moved"


def test_stale_index_ignores_intentional_checkout_of_ancestor_tree(fleet, hy):
    fleet.branch("feat/local", "f1")
    wt = add_worktree(fleet, "local", "feat/local")
    write_and_commit(wt, "f1", "v2")
    sh(wt, "checkout", "HEAD~1", "--", "f1")

    item = fleet.survey()[("worktree", ".claude/worktrees/local")]
    assert item.group == "review"
    assert "1 uncommitted change(s)" in item.reason
    assert hy.STALE_INDEX not in item.reason


# --------------------------------------------------------- remote, info --


def test_a_merged_remote_branch_is_removable_only_when_it_is_yours(fleet):
    for name, author in (("mine", ME), ("theirs", "someone-else")):
        tip = fleet.branch(name, name)
        sh(fleet.path, "push", "-q", "origin", name)
        sh(fleet.path, "branch", "-q", "-D", name)
        fleet.prs[name] = pr(1, "MERGED", tip, author)
    items = fleet.survey()
    assert items[("remote-branch", "mine")].group == "remove"
    assert items[("remote-branch", "theirs")].group == "review"


def test_stashes_and_a_dirty_main_checkout_are_reported_not_touched(fleet):
    (fleet.path / "base").write_text("stashed")
    sh(fleet.path, "stash", "push", "-q", "-m", "keep me")
    (fleet.path / "base").write_text("uncommitted")
    items = fleet.survey()
    assert items[("stash", "stash@{0}")].group == "info"
    assert "keep me" in items[("stash", "stash@{0}")].reason
    assert items[("dirty-main", "main")].group == "info"


# ------------------------------------------------------------- --no-fetch --


def every_file(*roots: Path) -> dict[str, tuple]:
    """Each path under ROOTS with its time and content."""
    return {
        str(p): (p.lstat().st_mtime_ns, p.read_bytes() if p.is_file() else b"")
        for root in roots
        for p in (root, *root.rglob("*"))
    }


def test_no_fetch_writes_nothing_and_still_judges(fleet, hy, tmp_path):
    """Each branch below is a way the survey could write: a ref to drop, a merge tree and an
    index tree to store."""
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    fleet.prs["feat/open"] = pr(2, "OPEN", fleet.branch("feat/open", "o1"))
    fleet.prs["gone"] = pr(3, "CLOSED", fleet.branch("gone", "g1"))
    sh(fleet.path, "push", "-q", "origin", "feat/open", "gone")
    wt = add_worktree(fleet, "a", "feat/a")
    (wt / "base").write_text("staged")
    sh(wt, "add", "base")
    commit(fleet.path, "later")  # so that merging feat/open makes a tree nobody has
    sh(fleet.path, "push", "-q", "origin", "main")
    origin = tmp_path / "origin.git"
    sh(origin, "branch", "-q", "-D", "gone")

    before = every_file(fleet.path, origin)
    (repo,) = hy.survey(hy.load_sisters([])[0], ME, fetch=False)
    assert every_file(fleet.path, origin) == before
    assert not repo.error, repo.error
    groups = {(i.kind, i.name): i.group for i in repo.items}
    assert groups[("worktree", ".claude/worktrees/a")] == "review"
    assert ("remote-branch", "gone") not in groups  # there is nothing on GitHub to look at
    assert ("remote-branch", "gone") not in fleet.survey()


@pytest.mark.parametrize("split", [False, True], ids=["plain", "split index"])
def test_no_fetch_writes_nothing_beside_a_stale_index(fleet, hy, split):
    """git's diff and write-tree both renew the index they read, and a split one's shared part."""
    if split:
        for key, value in {
            "core.splitIndex": "true",
            "splitIndex.sharedIndexExpire": "now",
            "splitIndex.maxPercentChange": "0",
        }.items():
            sh(fleet.path, "config", key, value)
    fleet.branch("feat/moved", "m1", "m2")
    wt = add_worktree(fleet, "moved", "feat/moved")
    advance_branch_elsewhere(fleet, "feat/moved", {"m1": "updated", "m2": "updated"})
    (wt / "m1").write_text("local unsaved edit")
    os.utime(wt / "base", (1, 1))  # touched and the same, which is what diff renews
    fleet.prs["feat/staged"] = pr(1, "MERGED", fleet.branch("feat/staged", "s1"))
    staged = add_worktree(fleet, "staged", "feat/staged")
    advance_branch_elsewhere(fleet, "feat/staged", {"s1": "updated"})
    (staged / "new").write_text("x")
    sh(staged, "add", "new")  # its cached tree is out of date, so write-tree makes one
    hook = fleet.path / ".git/hooks/post-index-change"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text('#!/bin/sh\ntouch "$(git rev-parse --git-common-dir)/hook-ran"\n')
    hook.chmod(0o755)

    def but_dates():  # reading a split index renews the date of its shared part
        return {
            p: (0 if "sharedindex" in p else t, text)
            for p, (t, text) in every_file(fleet.path).items()
        }

    before = but_dates()
    items = survey_unfetched(hy)
    assert but_dates() == before
    assert hy.STALE_INDEX in items[("worktree", ".claude/worktrees/moved")].reason
    assert "2 file(s) still hold" in items[("worktree", ".claude/worktrees/moved")].reason
    sh(wt, "status")
    sh(staged, "status")


def test_no_fetch_takes_no_copy_of_a_main_that_moved_as_proof(fleet, hy, tmp_path):
    """The file in the build folder is main's, as this clone knows it; origin dropped it since."""
    (fleet.path / ".gitignore").write_text("build/\n")
    sh(fleet.path, "add", ".gitignore")
    kept = commit(fleet.path, "n.txt")
    sh(fleet.path, "push", "-q", "origin", "main")
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    wt = add_worktree(fleet, "a", "feat/a")
    (wt / "build").mkdir()
    (wt / "build/n.txt").write_text("n.txt")
    name = ("worktree", ".claude/worktrees/a")
    assert survey_unfetched(hy)[name].group == "remove"
    sh(tmp_path / "origin.git", "update-ref", "refs/heads/main", f"{kept}~1")
    item = survey_unfetched(hy)[name]
    assert (item.group, item.auto) == ("review", False)
    assert "build/n.txt" in item.reason


def test_an_edit_in_the_second_of_a_checkout_is_still_seen_as_stale(fleet, hy):
    """git reads a file again when it is no older than the index: a copy has to keep its time."""
    fleet.branch("feat/moved", "m1", "m2")
    wt = add_worktree(fleet, "moved", "feat/moved")
    advance_branch_elsewhere(fleet, "feat/moved", {"m1": "M1", "m2": "M2"})  # the same size
    sh(wt, "reset", "-q", "--hard")
    index = Path(sh(wt, "rev-parse", "--path-format=absolute", "--git-path", "index"))
    past = 1_700_000_000
    for name in ("m1", "m2"):
        (wt / name).write_text(name.upper())
        os.utime(wt / name, (past, past))
    sh(wt, "update-index", "--refresh")
    for name in ("m1", "m2"):
        (wt / name).write_text(name)  # the old version, in the very second of the checkout
        os.utime(wt / name, (past, past))
    os.utime(index, (past, past))
    reason = fleet.survey()[("worktree", ".claude/worktrees/moved")].reason
    assert "2 file(s) still hold" in reason


def test_no_fetch_stores_nothing_for_a_sparse_index(fleet, hy):
    (fleet.path / "d").mkdir()
    (fleet.path / "e").mkdir()
    for name in ("d/one", "e/two"):
        commit(fleet.path, name)
    sh(fleet.path, "push", "-q", "origin", "main")
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    wt = add_worktree(fleet, "a", "feat/a")
    sh(wt, "sparse-checkout", "set", "--cone", "--sparse-index", "d")
    (wt / "d/new").write_text("staged")
    sh(wt, "add", "d/new")
    (wt / "e").mkdir()
    (wt / "e/two").write_text("on disk where the sparse index has only a folder")
    before = set(every_file(fleet.path))
    assert survey_unfetched(hy)[("worktree", ".claude/worktrees/a")].group == "review"
    assert set(every_file(fleet.path)) == before


@pytest.mark.parametrize("kind", ["branch", "tag"])
def test_a_name_that_reads_like_origins_main_proves_nothing(fleet, hy, kind):
    """git takes a tag or a local branch called `origin/main` before the ref it knows origin by."""
    (fleet.path / ".gitignore").write_text("build/\n")
    sh(fleet.path, "add", ".gitignore")
    sh(fleet.path, "commit", "-q", "-m", "ignore")
    sh(fleet.path, "push", "-q", "origin", "main")
    tip = fleet.branch("feat/a", "a1")
    sh(fleet.path, "push", "-q", "origin", "feat/a")
    fleet.prs["feat/b"] = pr(2, "MERGED", fleet.branch("feat/b", "b1"))
    wt = add_worktree(fleet, "b", "feat/b")
    (wt / "build").mkdir()
    (wt / "build/a1").write_text("a1")  # a file of feat/a alone
    sh(fleet.path, kind, "origin/main", "feat/a")
    sh(fleet.path, kind, "origin/feat/a", "main")
    for survey in (lambda: survey_unfetched(hy), fleet.survey):
        items = survey()
        item = items[("local-branch", "feat/a")]
        assert (item.group, item.reason) == ("review", "no PR; 1 commit(s) not in main")
        item = items[("worktree", ".claude/worktrees/b")]
        assert (item.group, item.auto) == ("review", False), item.reason
        fleet.prs["feat/a"] = pr(1, "OPEN", tip)
        assert ("pr", "#1") not in survey(), "not landed: only the look-alike holds it"
        del fleet.prs["feat/a"]


def test_a_landed_pr_is_known_whatever_a_local_branch_is_called(fleet, hy):
    tip = fleet.branch("feat/a", "a1")
    sh(fleet.path, "push", "-q", "origin", "feat/a", "feat/a:main")
    fleet.prs["feat/a"] = pr(1, "OPEN", tip)
    sh(fleet.path, "checkout", "-q", "-b", "origin/feat/a", "main")
    commit(fleet.path, "other")
    sh(fleet.path, "checkout", "-q", "main")
    assert ("pr", "#1") in survey_unfetched(hy)


def test_the_landed_check_stores_no_merge_in_the_default_mode_either(fleet, hy):
    tip = fleet.branch("feat/a", "a1")
    sh(fleet.path, "push", "-q", "origin", "feat/a")
    fleet.prs["feat/a"] = pr(1, "OPEN", tip)
    commit(fleet.path, "moved-on")
    sh(fleet.path, "push", "-q", "origin", "main")  # so that the merge is a tree of its own
    objects = fleet.path / ".git/objects"
    before = {p for p in objects.rglob("*") if p.is_file()}
    fleet.survey()
    assert {p for p in objects.rglob("*") if p.is_file()} == before


def test_a_submodules_own_work_holds_a_merged_worktree(fleet, hy, tmp_path):
    """A commit on a branch of the submodule, with the recorded one checked out again: git status
    shows nothing, and the pull request never had it."""
    lib = tmp_path / "lib"
    subprocess.run(["git", "init", "-q", "-b", "main", str(lib)], check=True)
    commit(lib, "l1")
    fleet.branch("feat/a")
    wt = add_worktree(fleet, "a", "feat/a")
    sh(wt, "-c", "protocol.file.allow=always", "submodule", "--quiet", "add", str(lib), "sub")
    sh(wt, "commit", "-q", "-m", "sub")
    fleet.prs["feat/a"] = pr(1, "MERGED", sh(wt, "rev-parse", "HEAD"))
    sh(wt / "sub", "checkout", "-q", "-b", "mine")
    commit(wt / "sub", "only-here")
    sh(wt / "sub", "checkout", "-q", "main")
    assert not sh(wt, "status", "--porcelain")
    for items in (survey_unfetched(hy), fleet.survey()):
        item = items[("worktree", ".claude/worktrees/a")]
        assert (item.group, item.auto) == ("review", False)
        assert hy.SUBMODULE + hy.BY_FORCE in item.reason


def test_a_repo_git_cannot_name_owns_no_worktree(hy, monkeypatch):
    monkeypatch.setattr(hy, "common_dir", lambda path: "")
    assert hy.of_another_clone("/repo/wt", "/repo")


GONE = ("prune", ".claude/worktrees/a")


def surveys(fleet, hy) -> list[dict]:
    return [survey_unfetched(hy), fleet.survey()]


@pytest.mark.parametrize("state", ["MERGED", "OPEN", "", "detached", "no reflog"])
def test_the_record_of_a_gone_worktree_is_never_removed(fleet, hy, auto, tmp_path, state, capsys):
    """git calls it prunable, as nothing stands at the old path. Once pruned, `git worktree repair`
    could not link a moved folder again, and a detached commit would be on no ref."""
    if state == "no reflog":  # nor a HEAD file that says
        sh(fleet.path, "refs", "migrate", "--ref-format=reftable")
        sh(fleet.path, "config", "core.logAllRefUpdates", "false")
        state = "detached"
    tip = fleet.branch("feat/a", "a1")
    wt = add_worktree(fleet, "a", "feat/a")
    if state == "detached":
        sh(wt, "checkout", "-q", "--detach")
        commit(wt, "only-here")
    elif state:
        fleet.prs["feat/a"] = pr(1, state, tip)
    gone_at = sh(wt, "rev-parse", "HEAD")
    wt.rename(tmp_path / "moved")
    for items in surveys(fleet, hy):
        assert (items[GONE].group, items[GONE].auto, items[GONE].left) == ("review", False, "held")
        assert "git worktree repair" in items[GONE].reason
        last = f"; only this record still names {gone_at[:12]}: first `git branch NAME COMMIT`"
        assert (last in items[GONE].reason) is (state == "detached")
        if state != "detached":
            assert items[("local-branch", "feat/a")].group == "review", "its record uses it"
    text = auto()
    assert text.count("1 worktree record(s), `.claude/worktrees/a`") == 1
    plan = tmp_path / "old-plan.json"  # as an earlier version wrote one
    entry = {"repo": "repo", "kind": "prune", "name": GONE[1], "sha": ""}
    plan.write_text(json.dumps({"remove": [entry]}))
    hy.apply(plan)
    assert "kept prune" in capsys.readouterr().out
    assert "feat/a" in local_branches(fleet.path)
    sh(fleet.path, "worktree", "repair", str(tmp_path / "moved"))
    assert sh(tmp_path / "moved", "rev-parse", "HEAD")


def test_the_line_of_a_gone_worktree_leaves_out_what_the_branchs_reflog_has(fleet, hy):
    fleet.branch("feat/a", "a1")
    wt = add_worktree(fleet, "a", "feat/a")
    commit(wt, "two")
    sh(wt, "commit", "-q", "--amend", "-m", "again")
    shutil.rmtree(wt)
    for items in surveys(fleet, hy):
        assert "only this record" not in items[GONE].reason
    sh(fleet.path, "update-ref", "-d", "refs/heads/feat/a")  # and its reflog
    for items in surveys(fleet, hy):
        assert "only this record" in items[GONE].reason


def test_a_damaged_record_of_a_gone_worktree_does_not_hide_the_repo(fleet, hy):
    fleet.branch("feat/a", "a1")
    wt = add_worktree(fleet, "a", "feat/a")
    older = commit(wt, "two")
    commit(wt, "three")
    sh(wt, "reset", "-q", "--hard", "feat/a~2")
    sh(fleet.path, "update-ref", "-d", "refs/heads/feat/a")
    shutil.rmtree(wt)
    (fleet.path / ".git/objects" / older[:2] / older[2:]).unlink()
    for items in surveys(fleet, hy):
        assert "git cannot read every commit it names" in items[GONE].reason


@pytest.mark.parametrize("ref_format", ["files", "reftable"])
def test_the_line_of_a_gone_worktree_counts_its_reflog(fleet, hy, ref_format):
    if ref_format == "reftable":
        sh(fleet.path, "refs", "migrate", "--ref-format=reftable")
    fleet.branch("feat/a", "a1")
    wt = add_worktree(fleet, "a", "feat/a")
    sh(wt, "checkout", "-q", "--detach")
    lost = [commit(wt, "one")]
    sh(wt, "checkout", "-q", "--detach", "feat/a")
    lost.append(commit(wt, "two"))
    sh(wt, "checkout", "-q", "feat/a")
    shutil.rmtree(wt)
    for items in surveys(fleet, hy):
        reason = items[GONE].reason
        both = re.search(
            r"only this record still names (\w+), (\w+): first `git branch NAME", reason
        )
        assert both and set(both.groups()) == {sha[:12] for sha in lost}
    # Another worktree's commit has nothing to do with it.
    other = fleet.path / ".claude/worktrees/other"
    sh(fleet.path, "worktree", "add", "-q", "--detach", str(other))
    commit(other, "three")
    sh(other, "checkout", "-q", "--detach", "main")
    sh(fleet.path, "tag", "one", lost[0])
    sh(fleet.path, "update-ref", "refs/techne/removed/x", lost[1])
    for items in surveys(fleet, hy):
        assert "only this record" not in items[GONE].reason


def test_many_gone_records_are_one_line(fleet, auto):
    for n, name in enumerate("abcde"):
        fleet.prs[f"feat/{name}"] = pr(n + 1, "MERGED", fleet.branch(f"feat/{name}", name))
        shutil.rmtree(add_worktree(fleet, name, f"feat/{name}"))
    bare = add_worktree(fleet, "z", "--detach")
    (bare / ".git").unlink()
    lines = [ln for ln in auto().splitlines() if "worktrees/" in ln or "feat/" in ln]
    gone, stands = sorted(lines, key=lambda ln: "stands" in ln)
    assert gone.startswith("- repo: 5 worktree record(s), ")
    assert gone.count(".claude/worktrees/") == 3
    assert "repair NEW_FOLDER" in gone
    assert stands.startswith(
        "- repo: 1 worktree record(s), `.claude/worktrees/z`: its folder stands"
    )


@pytest.mark.parametrize("driver", ["strip", "lfs", "unused"])
def test_what_a_clean_filter_takes_out_of_a_file_holds_it(fleet, hy, auto, driver, monkeypatch):
    """As nbstripout does with a notebook's outputs: git status shows nothing."""
    monkeypatch.setenv("GIT_LITERAL_PATHSPECS", "1")  # a user's own setting
    if driver != "unused":
        (fleet.path / ".git/info/attributes").write_text(f"*.nb filter={driver}\n")
    sh(fleet.path, "config", f"filter.{driver}.clean", "sed /^out/d")
    sh(fleet.path, "config", f"filter.{driver}.smudge", "cat")
    fleet.branch("feat/a")
    wt = add_worktree(fleet, "a", "feat/a")
    write_and_commit(wt, "book.nb", "in\n")
    fleet.prs["feat/a"] = pr(1, "MERGED", sh(wt, "rev-parse", "HEAD"))
    if driver == "strip":
        (wt / "book.nb").write_text("in\nout: hours of work\n")
        sh(wt, "add", "book.nb")
    assert not sh(wt, "status", "--porcelain")
    for items in surveys(fleet, hy):
        found = items[("worktree", ".claude/worktrees/a")]
        assert (found.group == "review") is (driver == "strip"), found
        assert ("a clean filter may hide a change in book.nb (`strip`)" in found.reason) is (
            driver == "strip"
        )
    auto()
    assert wt.exists() is (driver == "strip")


@pytest.mark.parametrize("moved", ["the folder", "its parent"])
def test_a_worktree_reached_through_a_link_is_held(fleet, hy, auto, tmp_path, moved):
    """Moved, with a link left behind: a process inside it is seen under the new path only."""
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    wt = add_worktree(fleet, "a", "feat/a")
    place = wt if moved == "the folder" else wt.parent
    place.rename(tmp_path / "new")
    place.symlink_to(tmp_path / "new")
    for items in surveys(fleet, hy):
        found = items[("worktree", ".claude/worktrees/a")]
        assert (found.group, found.auto) == ("review", False)
        assert hy.LINKED in found.reason
    auto()
    assert (wt / "a1").exists()


@pytest.mark.parametrize("change", ["commit", "another"])
def test_a_worktree_that_is_no_longer_the_surveyed_one_stays(fleet, hy, change):
    """The plan waited for a yes, and what stands at the path is idle again."""
    wt = add_worktree(fleet, "a", "--detach")
    (repo,) = hy.survey(hy.load_sisters([])[0], ME)
    (item,) = [i for i in repo.items if i.kind == "worktree"]
    assert item.group == "remove"
    if change == "commit":
        commit(wt, "only-here")
    else:
        fleet.branch("feat/b", "b1")
        sh(fleet.path, "worktree", "remove", str(wt))
        add_worktree(fleet, "a", "feat/b")
    age(wt)
    with pytest.raises(RuntimeError, match="at the survey"):
        hy.execute(repo, item)
    assert wt.exists()


@pytest.mark.parametrize("name", ["a,b", "a\\b", "a)b"])
def test_a_filter_git_cannot_look_up_holds_the_worktree(fleet, name):
    sh(fleet.path, "config", f"filter.{name}.clean", "cat")
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    add_worktree(fleet, "a", "feat/a")
    found = fleet.survey()[("worktree", ".claude/worktrees/a")]
    assert found.group == "review"
    assert f"a clean filter may hide a change in files git cannot list (`{name}`)" in found.reason


@pytest.mark.parametrize("shared", [False, True])
def test_a_gone_worktree_does_not_silence_a_branch_in_use_elsewhere(fleet, hy, shared):
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    wt = add_worktree(fleet, "a", "feat/a")
    sh(wt, "-c", "sequence.editor=sed -i 1ibreak", "rebase", "-q", "-i", "main")
    shutil.rmtree(
        share_worktree(fleet, "z", "feat/a") if shared else add_worktree(fleet, "z", "--detach")
    )
    for items in surveys(fleet, hy):
        assert items[("local-branch", "feat/a")].left == "held"


def test_a_gone_worktree_does_not_silence_unmerged_commits(fleet, auto):
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    fleet.prs["feat/b"] = pr(2, "CLOSED", fleet.branch("feat/b", "b1"))
    for name in "ab":
        wt = add_worktree(fleet, name, f"feat/{name}")
        if name == "a":
            commit(wt, "later")
        shutil.rmtree(wt)
    text = auto()
    assert "`feat/a`: 1 commit(s) added after PR #1 merged" in text
    assert "`feat/b`: PR #2 closed without merging" in text
    assert "2 worktree record(s)" in text


def test_a_filter_that_is_a_process_counts(fleet, hy):
    (fleet.path / ".git/info/attributes").write_text("a1 filter=long\n")
    fleet.branch("feat/a", "a1")
    wt = add_worktree(fleet, "a", "feat/a")
    sh(fleet.path, "config", "filter.long.process", "long-running")
    assert hy.filtered(str(wt)) == "a1 (`long`)"


def test_an_alias_of_a_branch_is_never_removed(fleet, hy, auto, tmp_path):
    """`git update-ref -d` follows a symbolic ref, and `git worktree list` names the branch behind
    one, so nobody seems to use it."""
    tip = fleet.branch("feat/new", "n1")
    sh(fleet.path, "symbolic-ref", "refs/heads/feat/old", "refs/heads/feat/new")
    sh(fleet.path, "symbolic-ref", "refs/heads/master", "refs/heads/main")
    sh(fleet.path, "update-ref", "refs/odd", "main")
    sh(fleet.path, "symbolic-ref", "refs/heads/to-odd", "refs/odd")
    sh(fleet.path, "symbolic-ref", "HEAD", "refs/heads/master")
    add_worktree(fleet, "old", "feat/old")
    fleet.prs["feat/old"] = pr(1, "MERGED", tip)
    for items in surveys(fleet, hy):
        for name, of in (("feat/old", "feat/new"), ("master", "main"), ("to-odd", "refs/odd")):
            found = items[("local-branch", name)]
            assert (found.group, found.auto) == ("review", False)
            assert f"of `{of}`" in found.reason
    auto()
    assert hy.apply(fleet.plan(tmp_path)) == 0
    assert {"main", "master", "feat/new", "feat/old"} <= local_branches(fleet.path)
    alias = hy.Item("local-branch", "feat/old", "remove", "", sha=tip)  # made since the survey
    hy.execute(hy.Repo("repo", f"{ME}/repo", str(fleet.path)), alias)
    assert "feat/new" in local_branches(fleet.path)


def saved_commits(path: Path) -> set[str]:
    return set(sh(path, "rev-list", "--glob=refs/techne/removed/").split())


@pytest.mark.parametrize("ref_format", ["files", "reftable"])
@pytest.mark.parametrize("how", ["reset", "amend", "rebase", "detached", "ORIG_HEAD", "FETCH_HEAD"])
def test_a_commit_only_the_reflogs_name_is_saved_before_a_worktree_goes(
    fleet, auto, how, ref_format
):
    if ref_format == "reftable":
        sh(fleet.path, "refs", "migrate", "--ref-format=reftable")
    fleet.branch("feat/a", "a1")
    wt = add_worktree(fleet, "a", "feat/a")
    lost = commit(wt, "dropped")
    sh(wt, "push", "-q", "origin", "feat/a")
    if how == "amend":
        sh(wt, "commit", "-q", "--amend", "-m", "other words")
    elif how == "rebase":
        sh(fleet.path, "commit", "-q", "--allow-empty", "-m", "main goes on")
        sh(wt, "rebase", "-q", "main")
    else:
        sh(wt, "reset", "-q", "--hard", "HEAD^")
    if how == "detached":
        sh(wt, "checkout", "-q", "--detach")
        lost = commit(wt, "off the branch")
        sh(wt, "checkout", "-q", "feat/a")
    if how == "ORIG_HEAD":
        lost = sh(wt, "commit-tree", "-m", "in no reflog", "HEAD^{tree}")
        sh(wt, "update-ref", "ORIG_HEAD", lost)
    sh(wt, "push", "-q", "--force", "origin", "feat/a")
    if how == "FETCH_HEAD":
        lost = sh(wt, "commit-tree", "-m", "in no reflog", "HEAD^{tree}")
        gitdir = Path(sh(wt, "rev-parse", "--absolute-git-dir"))
        (gitdir / "FETCH_HEAD").write_text(f"{lost}\tnot-for-merge\tbranch 'x' of ../gone\n")
    fleet.prs["feat/a"] = pr(1, "MERGED", sh(wt, "rev-parse", "HEAD"))
    said = auto()
    assert ("remote-branch", "feat/a") not in fleet.survey()
    assert len(sh(fleet.path, "for-each-ref", "refs/techne/").splitlines()) == 1, "saved once"
    assert not wt.exists()
    assert "feat/a" not in local_branches(fleet.path)
    n = 1 if how in ("reset", "amend", "rebase") else 2  # the others keep the reset's too
    assert f"saved {n} commit(s) that no branch or tag named, such as " in said
    # The worktree and then its branch: one ref for both.
    commands = re.findall(r"`(git -C [^`]* branch back-[^`]*)`", said)
    (command,) = set(commands)
    today = f"{datetime.now():%Y-%m-%d}"
    assert re.search(rf"refs/techne/removed/repo/feat/a/{today}-[0-9a-f]{{12}}$", command)
    subprocess.run(shlex.split(command), check=True)
    back = shlex.split(command)[-2]
    assert re.fullmatch(r"back-[0-9a-f]{12}/feat/a", back)
    assert lost in sh(fleet.path, "rev-list", back).split()
    newest = re.search(r"such as ([0-9a-f]{12})", said)
    assert newest and not sh(fleet.path, "diff", newest[1], back)
    sh(fleet.path, "branch", "-q", "-D", back)
    assert lost in saved_commits(fleet.path)
    sh(fleet.path, "reflog", "expire", "--expire=now", "--expire-unreachable=now", "--all")
    sh(fleet.path, "gc", "-q", "--prune=now")
    sh(fleet.path, "cat-file", "-e", f"{lost}^{{commit}}")


@pytest.mark.parametrize("kind", ["local-branch", "remote-branch"])
def test_a_commit_only_a_branchs_reflog_names_is_saved_before_the_branch_goes(fleet, auto, kind):
    tip = fleet.branch("feat/a", "a1")
    sh(fleet.path, "checkout", "-q", "feat/a")
    lost = commit(fleet.path, "dropped")
    if kind == "remote-branch":
        sh(fleet.path, "push", "-q", "origin", "feat/a")
    sh(fleet.path, "reset", "-q", "--hard", tip)
    if kind == "remote-branch":
        sh(fleet.path, "push", "-q", "--force", "origin", "feat/a")
    sh(fleet.path, "checkout", "-q", "main")
    if kind == "remote-branch":
        sh(fleet.path, "branch", "-q", "-D", "feat/a")
    fleet.prs["feat/a"] = pr(1, "MERGED", tip)
    auto()
    assert (kind, "feat/a") not in fleet.survey()
    assert lost in saved_commits(fleet.path)


def test_what_was_saved_is_named_again_when_the_removal_comes_later(fleet, hy, auto, monkeypatch):
    """The report is all that tells of a saved ref: one from a run that then failed counts too."""
    fleet.branch("feat/a", "a1")
    wt = add_worktree(fleet, "a", "feat/a")
    commit(wt, "dropped")
    sh(wt, "reset", "-q", "--hard", "HEAD^")
    fleet.prs["feat/a"] = pr(1, "MERGED", sh(wt, "rev-parse", "HEAD"))

    def fails(*_a):
        raise RuntimeError("deadline passed")

    with monkeypatch.context() as m:
        m.setattr(hy, "remove_folder", fails)
        assert "saved" not in auto()
    refs = sh(fleet.path, "for-each-ref", "refs/techne/")
    assert refs.split()[2] in auto()
    assert not wt.exists()
    assert sh(fleet.path, "for-each-ref", "refs/techne/") == refs


def test_both_commits_of_a_reflog_entry_count(hy, tmp_path):
    """git expires the entry that made a commit before the one of the reset that left it."""
    (tmp_path / "logs").mkdir()
    (tmp_path / "logs/HEAD").write_text(f"{'a' * 40} {'b' * 40} t <t@t> 1 +0000\treset: moving\n")
    assert hy.logged("", str(tmp_path), "HEAD") == {"a" * 40, "b" * 40}


@pytest.mark.parametrize("kind", ["local-branch", "remote-branch"])
def test_what_goes_does_not_count_as_a_name_that_stays(fleet, hy, kind):
    """A session may move the branch between the look at its commits and its removal."""
    fleet.branch("feat/a", "a1")
    sh(fleet.path, "push", "-q", "origin", "feat/a")
    if kind == "remote-branch":
        sh(fleet.path, "branch", "-q", "-D", "feat/a")
        tip = sh(fleet.path, "rev-parse", "origin/feat/a")
    else:
        sh(fleet.path, "update-ref", "-d", "refs/remotes/origin/feat/a")
        tip = sh(fleet.path, "rev-parse", "feat/a")
    item = hy.Item(kind, "feat/a", "remove", "", sha=tip)
    assert hy.only_logged(str(fleet.path), item, (), {"feat/a": tip}) == [tip]


def test_nothing_is_saved_when_every_commit_is_still_named(fleet, auto):
    """By the PR's head, another branch, a tag; and one git has dropped cannot be saved."""
    fleet.branch("feat/a", "a1")
    wt = add_worktree(fleet, "a", "feat/a")
    on_github = ["push", "-q", "origin", "HEAD:refs/heads/theirs"]
    for keep in (["branch", "other"], ["tag", "v1"], on_github):
        commit(wt, keep[0])
        sh(wt, *keep)
        sh(wt, "reset", "-q", "--hard", "HEAD^")
    log = Path(sh(wt, "rev-parse", "--absolute-git-dir"), "logs/HEAD")
    entry = f"{'1' * 40} {'1' * 40} t <t@t> 1 +0000\tcommit: dropped by gc\n"
    log.write_text(entry + log.read_text())
    fleet.prs["feat/a"] = pr(1, "MERGED", sh(wt, "rev-parse", "HEAD"))
    auto()
    assert not wt.exists()
    assert not sh(fleet.path, "for-each-ref", "refs/techne/")


def test_each_item_of_one_run_has_a_restore_command_that_works(fleet, hy, tmp_path, capsys):
    """Two detached worktrees have no branch name to tell them apart, and `back` can be a branch."""
    sh(fleet.path, "branch", "back")
    lost = []
    for name in ("a", "b"):
        wt = fleet.path / ".claude/worktrees" / name
        sh(fleet.path, "worktree", "add", "-q", "--detach", str(wt))
        lost.append(commit(wt, name))
        sh(wt, "reset", "-q", "--hard", "HEAD^")
    hy.apply(fleet.plan(tmp_path))
    commands = re.findall(r"`(git -C [^`]* branch back-[^`]*)`", capsys.readouterr().out)
    assert len(commands) == 2
    for command in commands:
        subprocess.run(shlex.split(command), check=True)
    kept = sh(fleet.path, "for-each-ref", "--format=%(refname)", "refs/heads/back-*/**").split()
    assert set(lost) <= set(sh(fleet.path, "rev-list", *kept).split())


def test_the_heads_of_pull_requests_are_on_github(fleet, auto):
    """A plain fetch leaves every branch origin had in FETCH_HEAD, long after each was merged."""
    fleet.branch("feat/a", "a1")
    wt = add_worktree(fleet, "a", "feat/a")
    heads = [fleet.branch(name, name) for name in ("one", "two")]
    lines = "".join(f"{sha}\tnot-for-merge\tbranch 'x' of github.com:o/r\n" for sha in heads)
    Path(sh(wt, "rev-parse", "--absolute-git-dir"), "FETCH_HEAD").write_text(lines)
    sh(fleet.path, "branch", "-q", "-D", "one", "two")
    fleet.prs["feat/a"] = pr(1, "MERGED", sh(wt, "rev-parse", "HEAD"))
    fleet.prs.heads = {heads[0]}
    said = auto()
    assert f"saved 1 commit(s) that no branch or tag named, such as {heads[1][:12]} (" in said


def test_the_head_of_an_open_pull_request_is_saved(fleet, auto):
    """Its author can force-push it away at any time, and then nobody else has it."""
    fleet.branch("feat/a", "a1")
    wt = add_worktree(fleet, "a", "feat/a")
    fleet.prs["feat/a"] = pr(1, "MERGED", sh(wt, "rev-parse", "HEAD"))
    for number, state in enumerate(("OPEN", "MERGED", "CLOSED"), 2):
        fleet.prs[state] = pr(number, state, fleet.branch(state, state), "them")
        sh(fleet.path, "branch", "-q", "-D", state)
    heads = [fleet.prs[state]["headRefOid"] for state in ("OPEN", "MERGED", "CLOSED")]
    lines = "".join(f"{sha}\tnot-for-merge\t'refs/pull/N/head' of x\n" for sha in heads)
    Path(sh(wt, "rev-parse", "--absolute-git-dir"), "FETCH_HEAD").write_text(lines)
    said = auto()
    assert not wt.exists()
    assert f"saved 1 commit(s) that no branch or tag named, such as {heads[0][:12]} (" in said
    assert heads[0] in saved_commits(fleet.path)


def test_what_a_pull_requests_head_reaches_is_on_github(fleet, auto):
    """A fetch while the pull request was open left an older commit of it here."""
    fleet.branch("feat/a", "a1")
    wt = add_worktree(fleet, "a", "feat/a")
    fleet.prs["feat/a"] = pr(1, "MERGED", sh(wt, "rev-parse", "HEAD"))
    head = fleet.branch("other", "o1", "o2")
    older = sh(fleet.path, "rev-parse", "other~1")
    fleet.prs["other"] = pr(2, "MERGED", head)
    sh(fleet.path, "branch", "-q", "-D", "other")
    record = Path(sh(wt, "rev-parse", "--absolute-git-dir"), "FETCH_HEAD")
    record.write_text(f"{older}\tnot-for-merge\tbranch 'other' of github.com:o/r\n")
    assert "saved" not in auto()
    assert not wt.exists()


@pytest.mark.parametrize("odd", ["encoding", "signed", "no identity", "repo name"])
def test_nothing_about_the_commit_or_the_repo_stops_a_save(
    fleet, hy, monkeypatch, tmp_path, capsys, odd
):
    fleet.branch("feat/a", "a1")
    wt = add_worktree(fleet, "a", "feat/a")
    (wt / "x").write_text("x")
    sh(wt, "add", "x")
    if odd == "signed":  # `git log` then prints what gpg says before the subject
        gpg = tmp_path / "gpg"
        gpg.write_text(
            '#!/bin/sh\ncase "$*" in *--verify*) echo "gpg: Signature made" >&2; exit;; esac\n'
            "cat >/dev/null; printf '\\n[GNUPG:] SIG_CREATED \\n' >&2\n"
            "printf -- '-----BEGIN PGP SIGNATURE-----\\nx\\n-----END PGP SIGNATURE-----\\n'\n"
        )
        gpg.chmod(0o755)
        for key, value in (("gpg.program", gpg), ("commit.gpgSign", 1), ("log.showSignature", 1)):
            sh(fleet.path, "config", key, str(value))
    subprocess.run(["git", "-C", str(wt), "commit", "-qm", b"caf\xc3\xa9"], check=True)
    lost = sh(wt, "rev-parse", "HEAD")
    sh(wt, "reset", "-q", "--hard", "HEAD^")
    fleet.prs["feat/a"] = pr(1, "MERGED", sh(wt, "rev-parse", "HEAD"))
    name = "repo"
    if odd == "encoding":
        sh(fleet.path, "config", "i18n.logOutputEncoding", "ISO-8859-1")
    elif odd == "no identity":
        for who in ("AUTHOR", "COMMITTER"):
            for what in ("NAME", "EMAIL"):
                monkeypatch.delenv(f"GIT_{who}_{what}")
        sh(fleet.path, "config", "user.useConfigOnly", "true")
    elif odd == "repo name":
        name = "../my repo..lock~"
        target = (name, f"{ME}/repo", str(fleet.path))
        monkeypatch.setattr(hy, "load_sisters", lambda names: ([target], ME))
    entry = {"repo": name, "kind": "worktree", "name": ".claude/worktrees/a"}
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps({"remove": [entry | {"sha": sh(wt, "rev-parse", "HEAD")}]}))
    assert hy.apply(plan) == 0
    said = capsys.readouterr().out
    assert not wt.exists()
    assert f"such as {lost[:12]} (caf" in said
    (ref,) = set(re.findall(r"branch back-\w+/feat/a (\S+)`", said))
    assert ref.split("/")[3] == ("my-repo-lock" if odd == "repo name" else "repo")
    assert lost in sh(fleet.path, "rev-list", ref).split()


def test_a_saved_ref_with_only_some_of_the_commits_is_not_enough(fleet, auto):
    fleet.branch("feat/a", "a1")
    wt = add_worktree(fleet, "a", "feat/a")
    lost = []
    for name in ("one", "two"):
        lost.append(commit(wt, name))
        sh(wt, "reset", "-q", "--hard", "HEAD^")
    for n, sha in enumerate(lost):
        sh(fleet.path, "update-ref", f"refs/techne/removed/{n}", sha)
    fleet.prs["feat/a"] = pr(1, "MERGED", sh(wt, "rev-parse", "HEAD"))
    said = auto()
    assert not wt.exists()
    (ref,) = set(re.findall(r"branch back-\w+/feat/a (\S+)`", said))
    assert set(lost) <= set(sh(fleet.path, "rev-list", ref).split())


def test_a_run_out_of_time_does_not_say_that_nothing_can_be_saved(fleet, hy, auto, monkeypatch):
    fleet.branch("feat/a", "a1")
    wt = add_worktree(fleet, "a", "feat/a")
    fleet.prs["feat/a"] = pr(1, "MERGED", sh(wt, "rev-parse", "HEAD"))

    def late(*_):
        monkeypatch.setattr(hy, "over_deadline", lambda: True)
        raise RuntimeError("deadline passed")

    monkeypatch.setattr(hy, "only_logged", late)
    assert "cannot be saved" not in auto()
    assert wt.exists()


def test_a_saved_ref_is_no_branch_goes_nowhere_and_stays(fleet, hy, auto):
    fleet.branch("feat/a", "a1")
    wt = add_worktree(fleet, "a", "feat/a")
    commit(wt, "dropped")
    sh(wt, "reset", "-q", "--hard", "HEAD^")
    fleet.prs["feat/a"] = pr(1, "MERGED", sh(wt, "rev-parse", "HEAD"))
    auto()
    refs = sh(fleet.path, "for-each-ref", "refs/techne/")
    assert refs
    tip, _, ref = refs.split()
    sh(fleet.path, "update-ref", ref[:-23] + "2010-01-01-aaaaaaaaaaaa", tip)  # an old one
    refs = sh(fleet.path, "for-each-ref", "refs/techne/")
    for items in surveys(fleet, hy):
        assert not [i for i in items.values() if "techne" in f"{i.name} {i.branch} {i.reason}"]
    commit(fleet.path, "news")
    for how in ([], ["--all"], ["--tags"], ["--prune", "--all"]):
        sh(fleet.path, "push", "-q", *(["origin"] if how else []), *how)
    assert "techne" not in sh(fleet.path, "ls-remote", "origin")
    auto()
    sh(fleet.path, "reflog", "expire", "--expire=now", "--expire-unreachable=now", "--all")
    sh(fleet.path, "gc", "-q", "--prune=now")
    assert sh(fleet.path, "for-each-ref", "refs/techne/") == refs


@pytest.mark.parametrize("where", ["worktree", "bisect", "rewritten"])
def test_a_ref_of_its_own_holds_the_worktree(fleet, hy, auto, where):
    fleet.branch("feat/a", "a1")
    wt = add_worktree(fleet, "a", "feat/a")
    fleet.prs["feat/a"] = pr(1, "MERGED", sh(wt, "rev-parse", "HEAD"))
    sh(wt, "update-ref", f"refs/{where}/mine", "HEAD")
    for items in surveys(fleet, hy):
        found = items[("worktree", ".claude/worktrees/a")]
        assert found.group == "review"
        assert f"refs of its own, which go with it: refs/{where}/mine" in found.reason
    auto()
    assert wt.exists()


@pytest.mark.parametrize("ref_format", ["files", "reftable"])
@pytest.mark.parametrize("left", ["MERGE_AUTOSTASH", "CHERRY_PICK_HEAD", "REVERT_HEAD"])
def test_what_git_left_beside_head_holds_the_worktree(fleet, hy, auto, left, ref_format):
    if ref_format == "reftable":
        sh(fleet.path, "refs", "migrate", "--ref-format=reftable")
    fleet.branch("feat/a", "a1")
    wt = add_worktree(fleet, "a", "feat/a")
    fleet.prs["feat/a"] = pr(1, "MERGED", sh(wt, "rev-parse", "HEAD"))
    says = "a rebase, merge, cherry-pick, revert or bisect is in progress"
    if left == "MERGE_AUTOSTASH":
        fleet.branch("other", "b1")
        (wt / "a1").write_text("hours of work")
        sh(wt, "merge", "-q", "--squash", "--autostash", "other")
        sh(wt, "restore", "--staged", "--worktree", ".")
        says = "`git stash apply MERGE_AUTOSTASH` brings them back"
    else:
        sh(wt, "update-ref", left, "HEAD")
    assert not sh(wt, "status", "--porcelain")
    for items in surveys(fleet, hy):
        assert says in items[("worktree", ".claude/worktrees/a")].reason
    auto()
    assert wt.exists()
    if left == "MERGE_AUTOSTASH":
        sh(wt, "stash", "apply", "-q", left)
        assert (wt / "a1").read_text() == "hours of work"


def test_refs_of_its_own_that_git_cannot_list_hold_the_worktree(fleet, hy, monkeypatch):
    fleet.branch("feat/a", "a1")
    wt = add_worktree(fleet, "a", "feat/a")
    fleet.prs["feat/a"] = pr(1, "MERGED", sh(wt, "rev-parse", "HEAD"))
    real = hy.sp
    monkeypatch.setattr(
        hy, "sp", lambda cmd, *a, **k: real(["false"] if "refs/bisect/" in cmd else cmd, *a, **k)
    )
    for items in surveys(fleet, hy):
        assert "git cannot list them" in items[("worktree", ".claude/worktrees/a")].reason


@pytest.mark.parametrize(
    "trouble", ["commit-tree", "update-ref", "not there", "not them", "reflog"]
)
def test_what_cannot_be_saved_holds_the_worktree(fleet, hy, auto, monkeypatch, trouble):
    fleet.branch("feat/a", "a1")
    wt = add_worktree(fleet, "a", "feat/a")
    commit(wt, "dropped")
    sh(wt, "reset", "-q", "--hard", "HEAD^")
    fleet.prs["feat/a"] = pr(1, "MERGED", sh(wt, "rev-parse", "HEAD"))
    real = hy.sp
    if trouble == "reflog":
        log = Path(sh(wt, "rev-parse", "--absolute-git-dir"), "logs/HEAD")
        log.unlink()
        log.mkdir()
    elif trouble == "not them":  # a ref, but on some other commit
        tip = sh(wt, "rev-parse", "HEAD")
        monkeypatch.setattr(
            hy,
            "sp",
            lambda cmd, *a, **k: real([*cmd[:-1], tip] if "update-ref" in cmd else cmd, *a, **k),
        )
    else:
        named = "update-ref" if trouble == "not there" else trouble
        does = "true" if trouble == "not there" else "false"  # git says yes and wrote nothing
        monkeypatch.setattr(
            hy, "sp", lambda cmd, *a, **k: real([does] if named in cmd else cmd, *a, **k)
        )
    assert "it stays: the commits that no branch or tag names cannot be saved" in auto()
    assert wt.exists()
    assert "feat/a" in local_branches(fleet.path)


@pytest.mark.parametrize("hides", ["uninstalled", "the PR dropped it", "same times", "a link"])
def test_an_edit_git_status_does_not_show_holds_the_worktree(fleet, hy, auto, hides):
    """git trusts the times and the size it saved: whoever keeps them hides an edit."""
    fleet.branch("feat/a")
    wt = add_worktree(fleet, "a", "feat/a")
    long_ago = time.time() - 9 * 86400  # else git reads the file again, to be sure
    name = "to" if hides == "a link" else "book.nb"
    file, attributes = wt / name, fleet.path / ".git/info/attributes"
    if hides in ("uninstalled", "the PR dropped it"):
        attributes.write_text("*.nb filter=strip\n")
        sh(fleet.path, "config", "filter.strip.clean", "sed /^out/d")
    else:
        sh(fleet.path, "config", "core.checkStat", "minimal")
        sh(fleet.path, "config", "core.trustctime", "false")
    if hides == "a link":
        file.symlink_to("here")
    else:
        file.write_text("in\nout: hours of work\n")
    os.utime(file, (long_ago, long_ago), follow_symlinks=False)
    sh(wt, "add", name)
    sh(wt, "commit", "-qm", "it")
    if hides == "uninstalled":
        sh(fleet.path, "config", "--remove-section", "filter.strip")
    elif hides == "the PR dropped it":
        attributes.unlink()
    else:
        file.unlink()
        if hides == "a link":
            file.symlink_to("away")
        else:
            file.write_text("in\nout: other work !!\n")
        os.utime(file, (long_ago, long_ago), follow_symlinks=False)
    fleet.prs["feat/a"] = pr(1, "MERGED", sh(wt, "rev-parse", "HEAD"))
    assert not sh(wt, "status", "--porcelain")
    for items in surveys(fleet, hy):
        found = items[("worktree", ".claude/worktrees/a")]
        assert found.group == "review"
        assert f"a change that git status does not show: {name}" in found.reason
    auto()
    assert wt.exists()


@pytest.mark.parametrize("hides", ["in the second batch", "cannot be read", "cannot be filtered"])
def test_a_file_that_cannot_be_compared_holds_the_worktree(fleet, hy, auto, hides):
    if hides == "cannot be read" and os.geteuid() == 0:
        pytest.skip("root reads every file")
    fleet.branch("feat/a")
    wt = add_worktree(fleet, "a", "feat/a")
    long_ago = time.time() - 9 * 86400
    many = 201 if hides == "in the second batch" else 1
    names = [f"f{n:03}.txt" for n in range(many)]
    if many > 1:
        sh(fleet.path, "config", "core.autocrlf", "true")
        sh(fleet.path, "config", "core.safecrlf", "false")
    sh(fleet.path, "config", "core.checkStat", "minimal")
    sh(fleet.path, "config", "core.trustctime", "false")
    for name in names:
        (wt / name).write_bytes(b"as it was\r\n")
        os.utime(wt / name, (long_ago, long_ago))
    sh(wt, "add", ".")
    sh(wt, "commit", "-qm", "files")
    last = wt / names[-1]
    last.write_bytes(b"my edit !\r\n")
    os.utime(last, (long_ago, long_ago))
    if hides == "cannot be read":
        last.chmod(0)
    elif hides == "cannot be filtered":  # as LFS without its program
        (fleet.path / ".git/info/attributes").write_text("*.txt filter=lfs\n")
        sh(fleet.path, "config", "filter.lfs.clean", "/nowhere/git-lfs")
        sh(fleet.path, "config", "filter.lfs.required", "true")
    fleet.prs["feat/a"] = pr(1, "MERGED", sh(wt, "rev-parse", "HEAD"))
    if hides != "cannot be filtered":
        assert not sh(wt, "status", "--porcelain")
    assert last.name in hy.unlike_index(str(wt))
    auto()
    assert wt.exists()


def test_a_sparse_checkout_holds_nothing(fleet, auto):
    fleet.branch("feat/a", "a1")
    wt = add_worktree(fleet, "a", "feat/a")
    sh(wt, "sparse-checkout", "set", "--no-cone", "/a1")
    assert not (wt / "base").exists()
    fleet.prs["feat/a"] = pr(1, "MERGED", sh(wt, "rev-parse", "HEAD"))
    auto()
    assert not wt.exists()


def behind_a_cache(fleet, wt, tmp_path, hides) -> Callable[[], None]:
    """Sets up what makes git trust an old look at WT; what it returns then writes a file that a
    plain `git status` does not show."""
    long_ago = time.time() - 9 * 86400
    if hides == "another case":
        sh(fleet.path, "config", "core.ignoreCase", "true")
        return lambda: (wt / "A1").write_text("mine") and None
    if hides == "watcher":  # one that missed it: a hook that reports no change
        hook = tmp_path / "watcher"
        hook.write_text("#!/bin/sh\nprintf 'token\\0'\n")
        hook.chmod(0o755)
        sh(fleet.path, "config", "core.fsmonitor", str(hook))
    else:
        sh(fleet.path, "config", "core.untrackedCache", "true")
    sh(fleet.path, "config", "core.checkStat", "minimal")
    sh(fleet.path, "config", "core.trustctime", "false")
    (wt / "empty").mkdir()  # its place in the folder goes to the new file: the size stays
    os.utime(wt, (long_ago, long_ago))
    for _ in range(3):
        sh(wt, "status")

    def write() -> None:
        if hides == "watcher":
            (wt / "a1").write_text("hours of work")
            return
        (wt / "empty").rmdir()
        (wt / "mine.txt").write_text("hours of work")
        os.utime(wt, (long_ago, long_ago))

    return write


HIDES = ["another case", "watcher", "untracked cache"]


@pytest.mark.parametrize("hides", HIDES)
def test_a_file_that_a_cache_hides_holds_the_worktree(fleet, hy, tmp_path, hides):
    fleet.branch("feat/a", "a1")
    wt = add_worktree(fleet, "a", "feat/a")
    behind_a_cache(fleet, wt, tmp_path, hides)()
    fleet.prs["feat/a"] = pr(1, "MERGED", sh(wt, "rev-parse", "HEAD"))
    assert not sh(wt, "status", "--porcelain")
    for items in surveys(fleet, hy):
        assert items[("worktree", ".claude/worktrees/a")].group == "review"


@pytest.mark.parametrize("hides", HIDES)
def test_a_file_that_lands_at_the_last_moment_stops_git_itself(
    fleet, hy, monkeypatch, tmp_path, hides
):
    """`git worktree remove` looks once more, and must not trust such a cache either."""
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    wt = add_worktree(fleet, "a", "feat/a")
    write = behind_a_cache(fleet, wt, tmp_path, hides)
    (repo,) = hy.survey(hy.load_sisters([])[0], ME)
    (item,) = [i for i in repo.items if i.kind == "worktree"]
    monkeypatch.setattr(hy, "keep_commits", lambda *_: write() or "")
    with pytest.raises(RuntimeError, match="contains modified or untracked files"):
        hy.execute(repo, item)
    assert wt.exists()


def test_a_file_whose_name_differs_only_in_case_holds_the_worktree(fleet, hy, auto):
    """A clone copied from Windows keeps core.ignoreCase, and git takes one for the other."""
    sh(fleet.path, "config", "core.ignoreCase", "true")
    fleet.branch("feat/a", "a1")
    wt = add_worktree(fleet, "a", "feat/a")
    (wt / "A1").write_text("mine")
    fleet.prs["feat/a"] = pr(1, "MERGED", sh(wt, "rev-parse", "HEAD"))
    assert not sh(wt, "status", "--porcelain")
    for items in surveys(fleet, hy):
        assert items[("worktree", ".claude/worktrees/a")].group == "review"
    auto()
    assert (wt / "A1").exists()


@pytest.mark.parametrize("ends", ["true", "input"])
def test_line_ends_git_changes_itself_hold_nothing(fleet, auto, ends):
    sh(fleet.path, "config", "core.autocrlf", ends)
    sh(fleet.path, "config", "core.safecrlf", "false")
    fleet.branch("feat/a")
    wt = add_worktree(fleet, "a", "feat/a")
    (wt / "to").symlink_to("a.txt")  # git keeps where a link leads
    sh(wt, "add", "to")
    write_and_commit(wt, "a.txt", "one\r\ntwo\r\n")
    fleet.prs["feat/a"] = pr(1, "MERGED", sh(wt, "rev-parse", "HEAD"))
    auto()
    assert not wt.exists()


@pytest.mark.parametrize("why", ["a pull request's base", "an alias", "its name", "two releases"])
def test_a_branch_others_start_from_is_never_removed(fleet, hy, auto, why, tmp_path):
    name = "work" if why == "two releases" else "develop"
    tip = fleet.branch(name, "d1")
    sh(fleet.path, "push", "-q", "origin", name)
    fleet.prs[name] = pr(3, "MERGED", tip)
    if why == "an alias":
        sh(fleet.path, "symbolic-ref", "refs/heads/dev", "refs/heads/develop")
        says = "but `refs/heads/dev` is an alias of it"
    elif why == "its name":
        says = "but its name is one for a branch that lives on"
    elif why == "two releases":
        fleet.prs.merges = {name: 2}
        says = "but 2 pull requests of it have merged"
    else:
        fleet.prs.based = {"main": 3, "develop": 2}
        says = "but PR #2 was opened against it"
    wt = add_worktree(fleet, "d", name)
    for at in ("worktree", ".claude/worktrees/d"), ("remote-branch", name):
        for items in surveys(fleet, hy):
            assert (items[at].group, items[at].auto, items[at].left) == ("review", False, "")
            assert says in items[at].reason
    auto()
    assert hy.apply(fleet.plan(tmp_path)) == 0
    assert wt.exists()
    sh(fleet.path, "worktree", "remove", str(wt))
    for items in surveys(fleet, hy):
        found = items[("local-branch", name)]
        assert (found.group, found.auto, found.left) == ("review", False, "")
    auto()
    assert name in local_branches(fleet.path)
    assert ("remote-branch", name) in fleet.survey()


@pytest.mark.parametrize("at", ["remote-branch", "local-branch", "worktree"])
def test_commits_after_a_release_are_no_leftover_of_a_branch_that_lives_on(fleet, auto, at):
    """A `develop` on origin has some nearly always, and was listed as held at every session."""
    fleet.prs["develop"] = pr(1, "MERGED", fleet.branch("develop", "a1"))
    sh(fleet.path, "checkout", "-q", "develop")
    commit(fleet.path, "next")
    sh(fleet.path, "push", "-q", "origin", "develop")
    sh(fleet.path, "checkout", "-q", "main")
    if at == "remote-branch":
        sh(fleet.path, "branch", "-q", "-D", "develop")
    elif at == "worktree":
        add_worktree(fleet, "d", "develop")
    assert "added after PR #1 merged" in "".join(i.reason for i in fleet.survey().values())
    assert auto() == ""


def test_commits_after_a_release_are_reported_once_origin_lost_the_branch(fleet, auto, tmp_path):
    fleet.prs["develop"] = pr(1, "MERGED", fleet.branch("develop", "a1"))
    sh(fleet.path, "checkout", "-q", "develop")
    commit(fleet.path, "next")
    sh(fleet.path, "push", "-q", "origin", "develop")
    sh(fleet.path, "checkout", "-q", "main")
    sh(tmp_path / "origin.git", "branch", "-q", "-D", "develop")
    assert "local-branch `develop`: 1 commit(s) added after PR #1 merged" in auto()


def test_a_closed_pull_request_of_a_branch_that_lives_on_is_still_listed(fleet, auto):
    fleet.prs["develop"] = pr(1, "CLOSED", fleet.branch("develop", "a1"))
    sh(fleet.path, "push", "-q", "origin", "develop")
    text = auto()
    assert "- repo: local-branch `develop`: PR #1 closed without merging" in text
    assert "- repo: remote-branch `develop`: PR #1 closed without merging" in text


@pytest.mark.parametrize("why", ["based", "merges", "an alias"])
@pytest.mark.parametrize("at", ["remote-branch", "local-branch", "worktree"])
def test_commits_stranded_on_a_merged_feature_branch_are_listed(fleet, auto, at, why):
    """A PR stacked on it once does not make it a `develop`: nobody merges these again."""
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    if why == "an alias":
        sh(fleet.path, "symbolic-ref", "refs/heads/short", "refs/heads/feat/a")
    else:
        setattr(fleet.prs, why, {"feat/a": 2})
    sh(fleet.path, "checkout", "-q", "feat/a")
    commit(fleet.path, "stranded")
    sh(fleet.path, "push", "-q", "origin", "feat/a")
    sh(fleet.path, "checkout", "-q", "main")
    if at == "remote-branch":
        sh(fleet.path, "update-ref", "-d", "refs/heads/feat/a")
    elif at == "worktree":
        add_worktree(fleet, "a", "feat/a")
    text = auto()
    assert f"{at} `" in text
    assert "1 commit(s) added after PR #1 merged" in text


@pytest.mark.parametrize("name", ["feat/a", "develop"])
@pytest.mark.parametrize("at", ["worktree", "local-branch"])
def test_later_commits_on_a_branch_that_lives_on_are_still_reported(fleet, auto, at, name):
    fleet.prs[name] = pr(1, "MERGED", fleet.branch(name, "a1"))
    fleet.prs.based = {name: 2}
    wt = add_worktree(fleet, "a", name)
    commit(wt, "later")
    if at == "local-branch":
        sh(fleet.path, "worktree", "remove", str(wt))
    assert "1 commit(s) added after PR #1 merged" in auto()


@pytest.mark.parametrize(
    ("name", "lives"),
    [
        ("dev", True), ("release/1.2", True), ("release-notes", True), ("gh-pages", True),
        ("feat/develop", False), ("development-docs", False), ("fix/main", False),
    ],
)  # fmt: skip
def test_the_names_of_branches_that_live_on(fleet, name, lives):
    fleet.prs[name] = pr(1, "MERGED", fleet.branch(name, "a1"))
    fleet.prs.merges = {name: 1}
    assert fleet.survey()[("local-branch", name)].group == ("review" if lives else "remove")


@pytest.mark.parametrize("name", ["develop", "release/1.2", "gh-pages"])
def test_a_branch_that_lives_on_needs_no_pull_request(fleet, name):
    sh(fleet.path, "branch", name)
    add_worktree(fleet, "a", name)
    items = fleet.survey()
    assert {i.group for i in items.values() if name in (i.name, i.branch)} == {"review"}


def test_work_in_a_worktree_of_a_branch_that_lives_on_is_still_reported(fleet, auto):
    fleet.prs["develop"] = pr(1, "MERGED", fleet.branch("develop", "a1"))
    wt = add_worktree(fleet, "a", "develop")
    (wt / "mine").write_text("work")
    age(wt)
    text = auto()
    assert "1 uncommitted" in text
    assert "local-branch" not in text, "nothing to do about the branch itself"


def test_a_file_list_that_git_cannot_give_is_a_difference(hy, tmp_path):
    assert hy.unlike_index(str(tmp_path)) == "git cannot list them"


def test_deleting_a_remote_branch_publishes_no_tag(fleet, auto, tmp_path):
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    sh(fleet.path, "push", "-q", "origin", "feat/a")
    sh(fleet.path, "tag", "-a", "-m", "mine", "private", "main")
    sh(fleet.path, "config", "push.followTags", "true")
    auto()
    left = sh(tmp_path / "origin.git", "for-each-ref", "--format=%(refname)")
    assert "feat/a" not in left
    assert "private" not in left


@pytest.mark.parametrize("gone", [False, True])
@pytest.mark.parametrize("order", [("a", "live"), ("live", "a")])  # git may list either first
def test_a_folder_two_records_name_is_held(fleet, hy, tmp_path, order, gone):
    """LIVE was moved to where a finished worktree stood, and `git worktree repair` run there: the
    finished one's merged pull request must not speak for the work of the other."""
    for name in order:
        fleet.branch(f"feat/{name}", "a1")
        add_worktree(fleet, name, f"feat/{name}")
    done, live = (fleet.path / ".claude/worktrees" / name for name in ("a", "live"))
    # The same files as the finished one's, so that no look at the files tells them apart.
    sh(live, "commit", "-q", "--allow-empty", "-m", "only here")
    fleet.prs["feat/live"] = pr(2, "OPEN", sh(live, "rev-parse", "HEAD"))
    fleet.prs["feat/a"] = pr(1, "MERGED", sh(done, "rev-parse", "HEAD"))
    (repo,) = hy.survey(hy.load_sisters([])[0], ME)
    (item,) = [i for i in repo.items if i.name == ".claude/worktrees/a"]
    shutil.rmtree(done)
    live.rename(done)
    sh(fleet.path, "worktree", "repair", str(done))
    assert sh(fleet.path, "worktree", "list").count("worktrees/a ") == 2
    if gone:
        done.rename(tmp_path / "moved")
    for items in surveys(fleet, hy):
        for (kind, name), found in items.items():
            if name == ".claude/worktrees/a" or (kind, name) == ("local-branch", "feat/a"):
                assert found.group == "review", found
    with pytest.raises(RuntimeError, match="two of git's records"):
        hy.execute(repo, item)


@pytest.mark.parametrize("stands", ["edits", "notes", "a file"])
def test_a_folder_that_stands_without_its_git_file_is_not_gone(fleet, hy, stands):
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    wt = add_worktree(fleet, "a", "feat/a")
    if stands == "edits":
        (wt / ".git").unlink()
        (wt / "a1").write_text("half an idea")
    else:
        shutil.rmtree(wt)
        if stands == "notes":
            wt.mkdir()
        (wt / "notes" if stands == "notes" else wt).write_text("mine")
    for items in surveys(fleet, hy):
        assert (items[GONE].group, items[GONE].left) == ("review", "held")
        assert "directory is gone" not in items[GONE].reason
        assert items[("local-branch", "feat/a")].group == "review"


@pytest.mark.parametrize("own", [False, True])
def test_the_default_mode_leaves_an_old_record_to_be_judged(fleet, hy, tmp_path, own):
    """git's own maintenance, which a fetch or a commit starts, drops one after three months."""
    wt = add_worktree(fleet, "a", "--detach")
    commit(wt, "only-here")
    record = Path(sh(wt, "rev-parse", "--absolute-git-dir"))
    commit(fleet.path, "news")
    sh(fleet.path, "push", "-q", "origin", "main")
    sh(fleet.path, "update-ref", "refs/remotes/origin/main", "HEAD~1")  # for the fetch to bring
    sh(fleet.path, "config", "maintenance.autoDetach", "false")
    if own:  # the user's own settings, under which gc.auto=0 stops nothing
        sh(fleet.path, "config", "maintenance.auto", "true")
        sh(fleet.path, "config", "maintenance.worktree-prune.enabled", "true")
        sh(fleet.path, "config", "maintenance.worktree-prune.auto", "-1")
    wt.rename(tmp_path / "moved")
    old = time.time() - 200 * 86400
    for p in (*record.rglob("*"), record):
        os.utime(p, (old, old))
    assert fleet.survey()[GONE].group == "review"
    assert record.is_dir()


@pytest.mark.parametrize("unknown", [False, True])
def test_another_clones_worktree_at_a_finished_ones_place_is_held(fleet, hy, tmp_path, unknown):
    """Its folder was deleted by hand and git was not told, then the path was used again. UNKNOWN:
    that clone has a commit this one lacks, which must not hide the rest of the repo."""
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    fleet.prs["feat/b"] = pr(2, "MERGED", fleet.branch("feat/b", "b1"))
    sh(fleet.path, "push", "-q", "origin", "feat/a")
    wt = add_worktree(fleet, "a", "feat/a")
    shutil.rmtree(wt)
    other = tmp_path / "other"
    sh(tmp_path, "clone", "-q", str(tmp_path / "origin.git"), str(other))
    sh(other, "worktree", "add", "-q", str(wt), "feat/a")
    if unknown:
        commit(wt, "theirs")
    for survey in (lambda: survey_unfetched(hy), fleet.survey):
        items = survey()
        item = items[("worktree", ".claude/worktrees/a")]
        assert (item.group, item.auto) == ("review", False)
        assert hy.OTHER_CLONE in item.reason
        assert items[("local-branch", "feat/b")].group == "remove"


def test_a_worktree_without_an_index_does_not_stop_the_repo(fleet, hy):
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    wt = add_worktree(fleet, "a", "feat/a")
    Path(sh(wt, "rev-parse", "--path-format=absolute", "--git-path", "index")).unlink()
    left = survey_unfetched(hy)[("worktree", ".claude/worktrees/a")]
    assert left.group == "review"
    assert hy.UNREADABLE not in left.reason  # judged like any other, not given up on


def test_no_fetch_fetches_no_object_a_submodule_lacks(fleet, hy):
    with hy.read_only(str(fleet.path)):
        assert hy.git_base_env()["GIT_NO_LAZY_FETCH"] == "1"


def test_a_worktree_without_an_index_has_no_tree(fleet, hy):
    fleet.branch("feat/a", "a1")
    wt = add_worktree(fleet, "a", "feat/a")
    assert hy.index_tree(str(wt)) == sh(wt, "rev-parse", "HEAD^{tree}")
    Path(sh(wt, "rev-parse", "--path-format=absolute", "--git-path", "index")).unlink()
    assert hy.index_tree(str(wt)) == ""  # not the empty tree, which a commit can hold


def test_no_fetch_stops_when_git_cannot_say_where_the_objects_are(fleet, hy, monkeypatch):
    monkeypatch.setattr(hy, "scratch_objects", lambda *_: None)
    (repo,) = hy.survey(hy.load_sisters([])[0], ME, fetch=False)
    assert "cannot say where the objects" in repo.error


def test_no_fetch_does_not_wait_for_an_origin_that_hangs(fleet, hy, monkeypatch):
    monkeypatch.setattr(hy, "CALL_TIMEOUT", 0.5)
    sh(fleet.path, "config", "remote.origin.uploadpack", "sleep 5; git-upload-pack")
    began = time.monotonic()
    (repo,) = hy.survey(hy.load_sisters([])[0], ME, fetch=False)
    assert "timed out" in repo.error
    assert time.monotonic() - began < 4


def test_git_settings_of_the_users_own_stay(fleet, hy, monkeypatch):
    for key, value in {"COUNT": "1", "KEY_0": "x.mine", "VALUE_0": "kept"}.items():
        monkeypatch.setenv(f"GIT_CONFIG_{key}", value)
    with hy.read_only(str(fleet.path)):
        assert hy.git(str(fleet.path), "config", "x.mine").strip() == "kept"
        assert hy.git(str(fleet.path), "config", "core.fsmonitor").strip() == "false"


def test_no_fetch_only_renews_the_date_of_an_object_it_makes_again(fleet, hy):
    """The merge of a landed PR is a tree the repo has, and git touches it instead of storing it."""
    tip = fleet.branch("feat/a", "a1")
    sh(fleet.path, "push", "-q", "origin", "feat/a", "feat/a:main")
    fleet.prs["feat/a"] = pr(1, "OPEN", tip)
    before = {path: text for path, (_, text) in every_file(fleet.path).items()}
    assert ("pr", "#1") in survey_unfetched(hy)
    assert {path: text for path, (_, text) in every_file(fleet.path).items()} == before


def test_no_fetch_holds_what_landed_since_the_last_fetch(fleet, hy):
    fleet.branch("spent", "s1")
    sh(fleet.path, "push", "-q", "origin", "spent:main")  # landed, and this clone knows it
    sh(fleet.path, "update-ref", "refs/remotes/origin/main", "main")  # as if it did not
    (repo,) = hy.survey(hy.load_sisters([])[0], ME, fetch=False)
    assert {i.name: i.group for i in repo.items}["spent"] == "review"
    assert fleet.survey()[("local-branch", "spent")].group == "remove"


def survey_unfetched(hy) -> dict[tuple[str, str], Item]:
    (repo,) = hy.survey(hy.load_sisters([])[0], ME, fetch=False)
    assert not repo.error, repo.error
    return {(i.kind, i.name): i for i in repo.items}


def as_last_fetched(fleet, branch: str, sha: str) -> None:
    """Origin has moved on, and this clone still knows BRANCH at SHA."""
    sh(fleet.path, "update-ref", f"refs/remotes/origin/{branch}", sha)


def test_no_fetch_holds_a_remote_branch_pushed_to_after_its_merge(fleet, hy):
    tip = fleet.branch("feat/a", "a1")
    fleet.prs["feat/a"] = pr(1, "MERGED", tip)
    sh(fleet.path, "push", "-q", "origin", "feat/a")
    assert survey_unfetched(hy)[("remote-branch", "feat/a")].group == "remove"
    sh(fleet.path, "checkout", "-q", "feat/a")
    commit(fleet.path, "a2")
    sh(fleet.path, "push", "-q", "origin", "feat/a")
    sh(fleet.path, "reset", "-q", "--hard", tip)
    sh(fleet.path, "checkout", "-q", "main")
    as_last_fetched(fleet, "feat/a", tip)
    items = survey_unfetched(hy)
    held = items[("remote-branch", "feat/a")]
    assert (held.group, held.auto) == ("review", False)
    assert hy.MOVED in held.reason
    # The branch here is the very commit that merged: nothing on origin changes that.
    assert items[("local-branch", "feat/a")].group == "remove"


def test_a_remote_branch_that_is_gone_is_not_offered(fleet, hy, tmp_path):
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    sh(fleet.path, "push", "-q", "origin", "feat/a")
    sh(tmp_path / "origin.git", "branch", "-q", "-D", "feat/a")
    for items in surveys(fleet, hy):
        assert ("remote-branch", "feat/a") not in items
        assert items[("local-branch", "feat/a")].group == "remove"


def test_no_fetch_holds_what_a_rewritten_main_dropped(fleet, hy):
    base = sh(fleet.path, "rev-parse", "main")
    dropped = fleet.branch("spent", "s1")
    path = fleet.path / ".claude/worktrees/look"
    sh(fleet.path, "worktree", "add", "-q", "--detach", str(path), dropped)
    sh(fleet.path, "push", "-q", "origin", "spent:main")
    for kind, name in (("local-branch", "spent"), ("worktree", ".claude/worktrees/look")):
        assert survey_unfetched(hy)[(kind, name)].group == "remove"
    sh(fleet.path, "push", "-q", "--force", "origin", f"{base}:main")
    as_last_fetched(fleet, "main", dropped)
    items = survey_unfetched(hy)
    for kind, name in (("local-branch", "spent"), ("worktree", ".claude/worktrees/look")):
        assert items[(kind, name)].group == "review"
        assert hy.MOVED in items[(kind, name)].reason


def test_no_fetch_does_not_trust_an_orphans_proof_when_origin_moved(hy):
    def item(reason: str):
        return hy.Item("worktree", "w", "remove", reason, auto=True)

    plain, orphan, stale = item("PR #1 merged"), item(hy.ORPHANED + "x"), item("; stale index: x")
    hy.hold_moved([plain, orphan, stale], {"backup"})
    assert [i.group for i in (plain, orphan, stale)] == ["remove", "review", "review"]
    fresh = item(hy.ORPHANED + "x")
    hy.hold_moved([fresh], set())
    assert fresh.group == "remove"


def test_no_fetch_without_an_answer_from_origin_is_an_error(fleet, hy, tmp_path):
    fleet.branch("spent")
    sh(fleet.path, "remote", "set-url", "origin", str(tmp_path / "nowhere.git"))
    (repo,) = hy.survey(hy.load_sisters([])[0], ME, fetch=False)
    assert "ls-remote" in repo.error
    assert repo.items == []


def test_a_landed_pr_with_a_later_push_is_not_called_landed(fleet, hy):
    tip = fleet.branch("feat/a", "a1")
    sh(fleet.path, "push", "-q", "origin", "feat/a", "feat/a:main")
    fleet.prs["feat/a"] = pr(1, "OPEN", tip)
    assert ("pr", "#1") in survey_unfetched(hy)
    fleet.prs["feat/a"] = pr(1, "OPEN", "b" * 40)  # GitHub has a commit this clone lacks
    assert ("pr", "#1") not in survey_unfetched(hy)


def test_no_fetch_calls_no_pr_landed_on_a_main_that_moved(fleet, hy):
    base = sh(fleet.path, "rev-parse", "main")
    tip = fleet.branch("feat/a", "a1")
    sh(fleet.path, "push", "-q", "origin", "feat/a", "feat/a:main")
    fleet.prs["feat/a"] = pr(1, "OPEN", tip)
    assert ("pr", "#1") in survey_unfetched(hy)
    sh(fleet.path, "push", "-q", "--force", "origin", f"{base}:main")
    as_last_fetched(fleet, "main", tip)
    assert ("pr", "#1") not in survey_unfetched(hy)


def test_the_flag_reaches_the_survey_and_starts_no_watcher(
    fleet, hy, monkeypatch, capsys, tmp_path
):
    fleet.prs["gone"] = pr(1, "MERGED", fleet.branch("gone", "g1"))
    sh(fleet.path, "push", "-q", "origin", "gone")
    sh(tmp_path / "origin.git", "branch", "-q", "-D", "gone")
    sh(fleet.path, "config", "core.fsmonitor", "true")
    before = every_file(fleet.path)
    monkeypatch.setattr(sys, "argv", ["hygiene.py", "--json", "--no-fetch"])
    assert hy.main() == 0
    assert every_file(fleet.path) == before  # the watcher's files would show
    names = [i["name"] for i in json.loads(capsys.readouterr().out)[0]["items"]]
    assert "gone" in names
    assert hy._env is None


def test_no_fetch_reports_a_partial_clone_as_unknown(fleet, hy):
    sh(fleet.path, "config", "remote.origin.promisor", "true")
    (repo,) = hy.survey(hy.load_sisters([])[0], ME, fetch=False)
    assert "partial clone" in repo.error
    assert repo.items == []


@pytest.mark.parametrize("mode", [["--auto"], ["--hook"], ["--apply", "plan.json"]])
def test_no_fetch_never_goes_with_a_removal(hy, monkeypatch, capsys, mode):
    monkeypatch.setattr(sys, "argv", ["hygiene.py", "--no-fetch", *mode])
    with pytest.raises(SystemExit) as exc:
        hy.main()
    assert exc.value.code == 2
    assert "--no-fetch is for the report" in capsys.readouterr().err


# ------------------------------------------- the survey's own fetch drops nothing --


def other_clone(tmp_path: Path) -> Path:
    """Somebody else's clone, which pushes while ours looks away."""
    there = tmp_path / "other-clone"
    if not there.exists():
        sh(tmp_path, "clone", "-q", str(tmp_path / "origin.git"), str(there))
    return there


def news(tmp_path: Path) -> None:
    """Origin has something to fetch."""
    commit(other_clone(tmp_path), "news")
    sh(other_clone(tmp_path), "push", "-q", "origin", "HEAD:main")


def force_pushed_away(fleet, name: str) -> tuple[str, str]:
    """(the commit that only the reflog of origin/NAME names now, the tip of origin/NAME)"""
    tip = fleet.branch(name, "one")
    sh(fleet.path, "checkout", "-q", name)
    lost = commit(fleet.path, "lost")
    sh(fleet.path, "push", "-q", "origin", name)
    sh(fleet.path, "push", "-q", "--force", "origin", f"{tip}:{name}")
    sh(fleet.path, "checkout", "-q", "main")
    sh(fleet.path, "branch", "-q", "-D", name)
    Path(fleet.path, ".git/logs/HEAD").unlink()
    return lost, tip


def named_somewhere(path: Path) -> set[str]:
    """What gc keeps: every commit a ref or a reflog reaches."""
    return set(sh(path, "rev-list", "--all", "--reflog").split())


@pytest.mark.parametrize("mode", ["survey", "auto", "apply"])
@pytest.mark.parametrize(
    "setting", ["", "fetch.prune", "remote.origin.prune", "fetch.pruneTags", "all"]
)
def test_no_setting_makes_the_survey_prune(fleet, hy, auto, tmp_path, mode, setting):
    lost, tip = force_pushed_away(fleet, "theirs")
    sh(tmp_path / "origin.git", "branch", "-q", "-D", "theirs")
    sh(fleet.path, "tag", "mine", tip)
    sh(fleet.path, "tag", "v1", tip)
    sh(tmp_path / "origin.git", "tag", "v1", "main")  # another one: git would not take it
    settings = ("fetch.prune", "remote.origin.prune", "fetch.pruneTags", "remote.origin.pruneTags")
    for name in settings if setting == "all" else filter(None, [setting]):
        sh(fleet.path, "config", name, "true")
    news(tmp_path)
    before = named_somewhere(fleet.path)
    assert lost in before
    if mode == "survey":
        items = fleet.survey()
        assert ("remote-branch", "theirs") not in items, "it would be offered at every survey"
    elif mode == "auto":
        assert auto() == ""
    else:
        hy.apply(fleet.plan(tmp_path))
    assert before <= named_somewhere(fleet.path)
    assert sh(fleet.path, "rev-parse", "origin/theirs") == tip
    assert "mine" in sh(fleet.path, "tag").split()
    there = sh(tmp_path / "origin.git", "rev-parse", "main")
    assert sh(fleet.path, "rev-parse", "origin/main") == there, "it did fetch"


def test_the_survey_does_not_prune_in_a_submodule(fleet, tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "protocol.file.allow")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "always")
    lib = tmp_path / "lib"
    subprocess.run(["git", "init", "-q", "-b", "main", str(lib)], check=True)
    commit(lib, "l1")
    sh(lib, "branch", "old")
    sh(fleet.path, "submodule", "--quiet", "add", str(lib), "lib")
    sh(fleet.path, "commit", "-q", "-m", "a submodule")
    sh(fleet.path, "push", "-q", "origin", "main")
    sh(fleet.path, "config", "fetch.recurseSubmodules", "true")
    sh(fleet.path / "lib", "config", "fetch.prune", "true")
    sh(lib, "branch", "-q", "-D", "old")
    sh(lib, "branch", "new")
    news(tmp_path)
    fleet.survey()
    assert sh(fleet.path / "lib", "branch", "-r", "--list", "origin/old")
    assert not sh(fleet.path / "lib", "branch", "-r", "--list", "origin/new"), "not even fetched"


def test_a_branch_the_survey_moves_gets_a_reflog(fleet, tmp_path):
    """Where the user keeps no reflogs, the old tip would be on nothing."""
    tip = fleet.branch("theirs", "one")
    sh(fleet.path, "push", "-q", "origin", "theirs")
    sh(fleet.path, "branch", "-q", "-D", "theirs")
    sh(fleet.path, "config", "core.logAllRefUpdates", "false")
    shutil.rmtree(fleet.path / ".git/logs")
    commit(other_clone(tmp_path), "two")
    sh(other_clone(tmp_path), "push", "-q", "--force", "origin", "HEAD:theirs")
    fleet.survey()
    assert sh(fleet.path, "rev-parse", "origin/theirs") != tip
    assert tip in named_somewhere(fleet.path)


def test_the_survey_leaves_what_a_fetch_by_hand_noted(fleet, tmp_path):
    note = fleet.path / ".git/FETCH_HEAD"
    note.write_text(f"{'a' * 40}\t\t'refs/pull/9/head' of github.com:o/r\n")
    news(tmp_path)
    fleet.survey()
    assert note.read_text().startswith("a" * 40)


def test_nothing_is_fetched_when_origin_has_nothing_new(fleet, hy, monkeypatch, tmp_path):
    sh(fleet.path, "push", "-q", "origin", "main:gone")
    sh(tmp_path / "origin.git", "branch", "-q", "-D", "gone")
    calls = spy_runs(hy, monkeypatch)
    fleet.survey()
    assert not [c for c, _ in calls if "fetch" in c]
    news(tmp_path)
    fleet.survey()
    assert len([c for c, _ in calls if "fetch" in c]) == 1


@pytest.mark.parametrize("kind", ["worktree", "orphan", "gone record"])
@pytest.mark.parametrize(
    "now",
    [
        "still there",
        "deleted",
        "moved",
        "moved, and not fetched",
        "on another remote",
        "deleted, and an alias leads to it",
        "deleted, but tagged",
        "tagged, and tags are pruned",
        "tagged, and a refspec takes tags",
        "tagged, and another remote prunes them",
        "deleted, but a branch here has it",
        "a branch here, and a refspec takes branches",
        "a branch here, and a refspec takes it",
    ],
)
@pytest.mark.parametrize("head", ["", "origin/HEAD leads to it"])
def test_a_branch_origin_no_longer_has_so_is_no_name_that_keeps_a_commit(
    fleet, hy, auto, tmp_path, kind, now, head
):
    """Its ref stays here, but the user's own next `git fetch --prune` drops or moves it.
    origin/HEAD goes on leading to a default branch that was renamed on GitHub."""
    still = now == "still there" or ", but " in now
    origin, remote = tmp_path / "origin.git", "origin"
    if now == "on another remote":  # which the survey does not ask
        remote = "upstream"
        sh(tmp_path, "clone", "-q", "--bare", str(origin), "up.git")
        sh(fleet.path, "remote", "add", remote, str(tmp_path / "up.git"))
    if now == "moved, and not fetched":  # `x` beside `x/y` stops git, so the survey goes on
        sh(fleet.path, "push", "-q", "origin", "main:x")
    tip = fleet.branch("feat/a", "a1")
    wt = add_worktree(fleet, "a", "feat/a")
    fleet.prs["feat/a"] = pr(1, "MERGED", tip)
    lost = commit(wt, "lost")
    sh(wt, "push", "-q", remote, "HEAD:refs/heads/theirs")
    if "tagged" in now:
        sh(wt, "tag", "t")
    if "a branch here" in now:
        sh(wt, "branch", "mine")
    for said, key, value in (
        ("are pruned", "fetch.pruneTags", "true"),
        ("prunes them", "remote.up.pruneTags", "yes"),
        ("takes tags", "remote.origin.fetch", "+refs/tags/*:refs/tags/*"),
        ("takes branches", "remote.origin.fetch", "+refs/heads/*:refs/heads/*"),
        ("takes it", "remote.origin.fetch", "+main:mine"),
    ):
        if said in now:
            sh(fleet.path, "config", "--add", key, value)
    if "alias" in now:
        sh(fleet.path, "symbolic-ref", "refs/heads/short", "refs/remotes/origin/theirs")
    sh(wt, "reset", "-q", "--hard", tip)
    if head:
        sh(fleet.path, "symbolic-ref", "refs/remotes/origin/HEAD", f"refs/remotes/{remote}/theirs")
    if kind != "worktree":
        sh(fleet.path, "update-ref", "-d", "refs/heads/feat/a")
    if kind == "gone record":
        shutil.rmtree(wt)
    if now.startswith("deleted") or "tagged" in now or "a branch here" in now:
        sh(origin, "branch", "-q", "-D", "theirs")
    elif not still and remote == "origin":
        sh(origin, "update-ref", "refs/heads/theirs", "main")
    if now == "moved, and not fetched":
        sh(origin, "branch", "-q", "-D", "x")
        sh(origin, "branch", "x/y", "main")
        (fleet.path / ".git/refs/remotes/origin/theirs.lock").touch()
    at = GONE if kind == "gone record" else ("worktree", ".claude/worktrees/a")
    for items in surveys(fleet, hy):
        if kind == "gone record":
            assert ("only this record still names" in items[at].reason) is not still
            assert ("nobody asked upstream" in items[at].reason) is (remote == "upstream")
        else:
            finished = kind == "worktree" or still
            assert items[at].group == ("remove" if finished else "review"), items[at].reason
            assert (f"names commit {lost[:12]}, which neither" in items[at].reason) is not finished
    auto()
    if kind == "worktree":
        assert not wt.exists()
        assert (lost in saved_commits(fleet.path)) is not still
    elif kind == "orphan":
        assert wt.exists() is not still


@pytest.mark.parametrize("side", ["here", "on origin"])
def test_the_branch_that_goes_is_no_name_that_keeps_its_commits(fleet, hy, side):
    tip = fleet.branch("feat/a", "a1")
    if side == "on origin":
        sh(fleet.path, "push", "-q", "origin", "feat/a")
        sh(fleet.path, "update-ref", "-d", "refs/heads/feat/a")
    there = {"feat/a": tip} if side == "on origin" else {}
    assert hy.unnamed(str(fleet.path), {tip}, (), there, "feat/a") == [tip]
    assert hy.unnamed(str(fleet.path), {tip}, (), there) == []


def test_a_removal_does_not_count_a_branch_gone_from_origin_either(fleet, hy):
    """What the orphan's reflog names may have grown since the survey."""
    wt, tip = orphan(fleet)
    sh(wt, "update-ref", "refs/heads/feat/o", tip)
    sh(wt, "update-ref", "refs/remotes/origin/theirs", commit(wt, "lost"))
    sh(wt, "reset", "-q", "--hard", tip)
    sh(fleet.path, "update-ref", "-d", "refs/heads/feat/o")
    base, at = "refs/remotes/origin/main", str(wt)
    repo = hy.Repo("repo", f"{ME}/repo", str(fleet.path), base=base)
    null = "0" * 40
    item = hy.Item("worktree", "o", "remove", "", null, at, "feat/o", pr_number=9, pr_head=tip)
    with pytest.raises(RuntimeError, match="held: its HEAD reflog names commit"):
        hy.execute(repo, item)
    repo.at_origin = {"theirs": sh(fleet.path, "rev-parse", "origin/theirs")}
    hy.execute(repo, item)
    assert not wt.exists()


def test_the_line_of_a_gone_worktree_says_when_origin_moved(fleet, hy, tmp_path):
    """Read only, nobody can tell whether the branch there still has the commit."""
    wt = fleet.path / ".claude/worktrees/a"
    sh(fleet.path, "worktree", "add", "-q", "--detach", str(wt), "main")
    lost = commit(wt, "lost")
    sh(wt, "push", "-q", "origin", "HEAD:refs/heads/theirs")
    shutil.rmtree(wt)
    assert "still names" not in survey_unfetched(hy)[GONE].reason
    sh(tmp_path / "origin.git", "update-ref", "refs/heads/theirs", "main")
    reason = survey_unfetched(hy)[GONE].reason
    assert f"only this record still names {lost[:12]}: first" in reason
    assert hy.MOVED in reason
    reason = fleet.survey()[GONE].reason
    assert f"only this record still names {lost[:12]}: first" in reason
    assert hy.MOVED not in reason, "it was fetched"


def test_an_empty_repo_on_github_does_not_stop_the_others(hy, monkeypatch):
    monkeypatch.setattr(hy, "run", lambda *a, **k: '{"defaultBranchRef":null}')
    with pytest.raises(RuntimeError, match="me/new has no default branch"):
        hy.default_branch("me/new")


def test_a_branch_gone_from_origin_does_not_hold_the_rest(fleet, hy, tmp_path):
    """Nothing prunes it any more, so it would hold them at every survey from then on."""
    sh(fleet.path, "push", "-q", "origin", "main:gone")
    sh(tmp_path / "origin.git", "branch", "-q", "-D", "gone")
    fleet.branch("spent")
    for items in surveys(fleet, hy):
        assert items[("local-branch", "spent")].group == "remove"


def test_a_default_branch_that_origin_lacks_holds_what_rests_on_it(fleet, hy, tmp_path):
    fleet.branch("spent")
    sh(tmp_path / "origin.git", "branch", "-q", "-m", "main", "renamed")
    for items in surveys(fleet, hy):
        assert items[("local-branch", "spent")].group == "review"
        assert hy.MOVED in items[("local-branch", "spent")].reason


@pytest.mark.parametrize(("old", "new"), [("x", "x/y"), ("x/y", "x")])
def test_an_old_ref_in_the_way_of_a_new_branch_is_reported(fleet, hy, auto, tmp_path, old, new):
    """git cannot store both, and its own advice, `git remote prune`, would lose the commits."""
    lost, tip = force_pushed_away(fleet, old)
    origin = tmp_path / "origin.git"
    sh(origin, "branch", "-q", "-D", old)
    news(tmp_path)
    sh(origin, "branch", new, "main")
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    items = fleet.survey()
    item = items[("old-ref", f"origin/{old}")]
    assert (item.group, item.auto, item.left) == ("review", False, "held")
    assert f"keeps git from fetching `{new}`;" in item.reason
    assert f"only it still names {lost[:12]}: first `git branch NAME COMMIT`" in item.reason
    assert items[("local-branch", "feat/a")].group == "remove", "the rest goes on"
    assert sh(fleet.path, "rev-parse", "origin/main") == sh(origin, "rev-parse", "main")
    assert f"old-ref `origin/{old}`" in auto()
    assert sh(fleet.path, "rev-parse", f"origin/{old}") == tip
    # What the line says to do works, and ends it.
    sh(fleet.path, "branch", "kept", lost)
    (command,) = re.findall(r"`(git -C [^`]* update-ref --no-deref -d [^`]*)`", item.reason)
    subprocess.run(shlex.split(command), check=True)
    after = fleet.survey()
    assert ("old-ref", f"origin/{old}") not in after
    assert ("remote-branch", new) in after


def test_an_old_ref_in_the_way_says_no_more_than_is_so(fleet, tmp_path):
    """Its commits are in main, or a pull request's: nothing to keep first."""
    origin = tmp_path / "origin.git"
    sh(fleet.path, "push", "-q", "origin", "main:x")
    sh(origin, "branch", "-q", "-D", "x")
    for n in range(4):
        sh(origin, "branch", f"x/{n}", "main")
    sh(origin, "branch", "xy", "main")
    reason = fleet.survey()[("old-ref", "origin/x")].reason
    assert "`x/0`, `x/1`, `x/2` and more; `git -C" in reason
    assert "still names" not in reason
    tip = fleet.branch("p", "p1")
    sh(fleet.path, "update-ref", "refs/remotes/origin/x", tip)
    sh(fleet.path, "branch", "-q", "-D", "p")
    said = f"only it still names {tip[:12]}: first"
    assert said in fleet.survey()[("old-ref", "origin/x")].reason
    fleet.prs["p"] = pr(1, "MERGED", tip)
    assert "still names" not in fleet.survey()[("old-ref", "origin/x")].reason


@pytest.mark.parametrize("space", ["tags", "heads"])
def test_the_survey_moves_no_tag_and_no_branch_here(fleet, tmp_path, space):
    """A refspec of the user's may say so, and a tag that moves leaves no trace of where it was."""
    tip = fleet.branch("mine", "m1")
    sh(fleet.path, "update-ref", f"refs/{space}/it", tip)
    sh(fleet.path, "config", "--add", "remote.origin.fetch", f"+refs/{space}/*:refs/{space}/*")
    sh(fleet.path, "config", "remote.origin.tagOpt", "--tags")
    sh(tmp_path / "origin.git", "update-ref", f"refs/{space}/it", "main")
    news(tmp_path)
    fleet.survey()
    assert sh(fleet.path, "rev-parse", f"refs/{space}/it") == tip
    there = sh(tmp_path / "origin.git", "rev-parse", "main")
    assert sh(fleet.path, "rev-parse", "origin/main") == there, "it did fetch"


def test_a_clone_that_fetches_no_branch_is_an_error(fleet, hy, tmp_path):
    sh(fleet.path, "config", "remote.origin.fetch", "+refs/heads/*:refs/other/*")
    news(tmp_path)
    (repo,) = hy.survey(hy.load_sisters([])[0], ME)
    assert "writes origin's branches to refs/remotes/origin/*" in repo.error


def test_names_that_a_fetch_has_taken_say_so(fleet):
    """A tag may have the commit, but one that the user's next fetch may drop."""
    wt = fleet.path / ".claude/worktrees/a"
    sh(fleet.path, "worktree", "add", "-q", "--detach", str(wt), "main")
    commit(wt, "lost")
    sh(wt, "tag", "t")
    shutil.rmtree(wt)
    assert "still names" not in fleet.survey()[GONE].reason
    sh(fleet.path, "config", "remote.origin.pruneTags", "true")
    assert "(a fetch here may move or drop refs/tags/*)" in fleet.survey()[GONE].reason


@pytest.mark.parametrize("to", ["refs/*", "refs/techne/*", "refs/techne/removed/repo/*"])
def test_what_cannot_be_kept_is_not_removed(fleet, auto, to):
    """The next fetch with a prune would drop the ref that holds the commits, too."""
    tip = fleet.branch("feat/a", "a1")
    fleet.prs["feat/a"] = pr(1, "MERGED", tip)
    wt = add_worktree(fleet, "a", "feat/a")
    commit(wt, "lost")
    sh(wt, "reset", "-q", "--hard", tip)
    sh(fleet.path, "config", "--add", "remote.up.fetch", f"+refs/*:{to}")
    assert "cannot be saved (a fetch here may drop refs/techne/removed/ too" in auto()
    assert wt.exists()


@pytest.mark.parametrize("target", ["refs/heads/work", "refs/remotes/origin/main"])
def test_the_advice_for_an_old_alias_leaves_what_it_leads_to(fleet, tmp_path, target):
    fleet.branch("work", "w1")
    sh(fleet.path, "symbolic-ref", "refs/remotes/origin/x", target)
    sh(tmp_path / "origin.git", "branch", "x/y", "main")
    reason = fleet.survey()[("old-ref", "origin/x")].reason
    drop = re.findall(r"`(git -C [^`]*update-ref[^`]*)`", reason)[-1]
    subprocess.run(shlex.split(drop), check=True)
    assert sh(fleet.path, "rev-parse", "--verify", target)
    assert not sh(fleet.path, "for-each-ref", "refs/remotes/origin/x")
    assert ("remote-branch", "x/y") in fleet.survey()


def test_an_alias_among_origins_branches_is_no_branch_of_origins(fleet, hy, auto, tmp_path):
    """A delete, or a fetch, of `foo` would go through it, to a branch that lives only here."""
    tip = fleet.branch("work", "w1")
    sh(fleet.path, "push", "-q", "origin", "work:foo")
    sh(fleet.path, "update-ref", "-d", "refs/remotes/origin/foo")
    sh(fleet.path, "symbolic-ref", "refs/remotes/origin/foo", "refs/heads/work")
    fleet.prs["foo"] = pr(1, "MERGED", tip)
    news(tmp_path)
    for fetch in (True, False):
        (repo,) = hy.survey(hy.load_sisters([])[0], ME, fetch=fetch)
        assert "`refs/remotes/origin/foo` is an alias here" in repo.error
    assert "is an alias here" in auto()
    assert sh(fleet.path, "rev-parse", "work") == tip
    assert sh(tmp_path / "origin.git", "rev-parse", "foo") == tip
    sh(tmp_path / "origin.git", "branch", "-q", "-D", "foo")
    assert ("remote-branch", "foo") not in fleet.survey(), "an old alias, as after a rename"


def test_a_new_default_branch_that_is_kept_out_is_told(fleet, hy, auto, tmp_path, monkeypatch):
    sh(fleet.path, "push", "-q", "origin", "main:trunk/old")
    sh(tmp_path / "origin.git", "branch", "-q", "-D", "trunk/old")
    sh(tmp_path / "origin.git", "branch", "trunk", "main")
    fleet.branch("idea", "i1")
    monkeypatch.setattr(hy, "default_branch", lambda slug: "trunk")
    (item,) = fleet.survey().values()
    assert (item.kind, item.name) == ("old-ref", "origin/trunk/old")
    assert "until `trunk` is here, nothing else in this repo is judged" in item.reason
    assert "origin/trunk/old" in auto()
    (repo,) = hy.survey(hy.load_sisters([])[0], ME, fetch=False)
    assert "has not fetched `trunk`, the default branch, yet" in repo.error


@pytest.mark.parametrize(
    "what", ["a repo", "a damaged repo", "a text file", "a folder", "a link", "in an unread folder"]
)
@pytest.mark.parametrize("mode", ["auto", "apply"])
def test_a_repo_inside_that_git_does_not_show_holds_the_worktree(
    fleet, hy, auto, tmp_path, what, mode
):
    """In a tracked folder git walks past its `.git`; its commits are nowhere else."""
    (fleet.path / "proj").mkdir()
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "proj/file"))
    wt = add_worktree(fleet, "a", "feat/a")
    plan = fleet.plan(tmp_path)
    proj, new = wt / "proj", wt / "new"
    if what == "a repo":
        sh(proj, "init", "-q")
        sh(proj, "add", "file")
        sh(proj, "commit", "-q", "-m", "only here")
    elif what == "a folder":
        (proj / ".git").mkdir()
        (proj / ".git/notes").write_text("only here")
    elif what == "a link":
        (proj / ".git").symlink_to("/nowhere")
    else:
        new.mkdir()
        if what == "a text file":
            (new / ".git").write_text("only here")
        else:
            sh(new, "init", "-q")
            (new / ".git/HEAD").write_text("")
    if what == "in an unread folder":
        monkey = pytest.MonkeyPatch()
        real = os.walk

        def walk(top, **kw):
            if os.path.basename(top) != "refs":
                kw["onerror"](PermissionError(13, "no", f"{top}/new"))
            yield from ((at, d, f) for at, d, f in real(top) if not at.startswith(f"{top}/new"))

        monkey.setattr(hy.os, "walk", walk)
    try:
        at = ("worktree", ".claude/worktrees/a")
        assert "that git status does not show: " in fleet.survey()[at].reason
        auto() if mode == "auto" else hy.apply(plan)
    finally:
        if what == "in an unread folder":
            monkey.undo()
    assert wt.exists()


def test_a_folder_of_plain_files_holds_nothing(fleet, auto):
    (fleet.path / "proj").mkdir()
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "proj/file"))
    wt = add_worktree(fleet, "a", "feat/a")
    auto()
    assert not wt.exists()


def first_refspec(path: Path, spec: str) -> None:
    """Git goes by the first one that matches."""
    old = sh(path, "config", "--get-all", "remote.origin.fetch").split("\n")
    sh(path, "config", "--unset-all", "remote.origin.fetch")
    for each in (spec, *old):
        sh(path, "config", "--add", "remote.origin.fetch", each)


def all_refs(path: Path) -> dict[str, str]:
    rows = sh(path, "for-each-ref", "--format=%(refname) %(objectname)").split("\n")
    return dict(row.split(" ") for row in rows)


@pytest.mark.parametrize("mode", ["auto", "apply"])
@pytest.mark.parametrize("first", [True, False])
@pytest.mark.parametrize(
    "spec",
    [
        "refs/heads/feat/*:refs/heads/feat/*", "+refs/heads/feat/r:refs/heads/mine",
        "+refs/heads/*:refs/remotes/all/*", "+refs/heads/*:refs/backup/*",
        "+refs/heads/*:refs/tags/*", None,
    ],
)  # fmt: skip
def test_a_run_touches_no_ref_but_those_it_names(fleet, hy, auto, tmp_path, spec, first, mode):
    """Every step that writes here, at once: the fetch, a worktree, a branch, a push that deletes.
    What a refspec of the user's maps a deleted branch to holds a commit that is nowhere else."""
    for name in ("wt", "local", "r"):
        fleet.prs[f"feat/{name}"] = pr(len(name), "MERGED", fleet.branch(f"feat/{name}", name))
    wt = add_worktree(fleet, "a", "feat/wt")
    tip = sh(fleet.path, "rev-parse", "feat/r")
    sh(fleet.path, "push", "-q", "origin", "feat/r")
    lost = sh(fleet.path, "commit-tree", "-m", "unpushed", "-p", tip, f"{tip}^{{tree}}")
    mapped = ("heads/feat/r", "heads/mine", "remotes/all/feat/r", "backup/feat/r", "tags/feat/r")
    for ref in mapped:
        sh(fleet.path, "update-ref", "--create-reflog", f"refs/{ref}", lost)
    if spec and first:
        first_refspec(fleet.path, spec)
    elif spec:
        sh(fleet.path, "config", "--add", "remote.origin.fetch", spec)
    news(tmp_path)
    before = all_refs(fleet.path)
    auto() if mode == "auto" else hy.apply(fleet.plan(tmp_path))
    after = all_refs(fleet.path)
    assert not wt.exists()
    named = {"refs/heads/feat/wt", "refs/heads/feat/local"}
    named |= set() if spec else {"refs/remotes/origin/feat/r"}
    assert before.keys() - after.keys() == named
    moved = {ref for ref in after if after[ref] != before.get(ref)}
    assert moved == {"refs/remotes/origin/main", "refs/remotes/origin/HEAD"}, "HEAD leads to main"
    # With such a refspec the branch stays on origin: the user's own next prune would do the same.
    assert bool(sh(tmp_path / "origin.git", "for-each-ref", "refs/heads/feat/r")) == bool(spec)


def test_a_branch_on_origin_is_held_only_while_its_copy_is_here(fleet, auto, tmp_path):
    tip = fleet.branch("feat/r", "r")
    sh(fleet.path, "push", "-q", "origin", "feat/r")
    sh(fleet.path, "branch", "-q", "-D", "feat/r")
    fleet.prs["feat/r"] = pr(1, "MERGED", tip)
    first_refspec(fleet.path, "+refs/heads/*:refs/backup/*")
    sh(fleet.path, "update-ref", "refs/backup/feat/r", tip)
    item = fleet.survey()[("remote-branch", "feat/r")]
    assert (item.group, item.auto, item.left) == ("review", False, "held")
    assert "ties `refs/backup/feat/r` here to it" in item.reason
    sh(fleet.path, "update-ref", "-d", "refs/backup/feat/r")
    auto()
    assert not sh(tmp_path / "origin.git", "for-each-ref", "refs/heads/feat/r")


@pytest.mark.parametrize("url", ["the same", "another spelling"])
@pytest.mark.parametrize("log", [True, False])
def test_what_only_another_remotes_ref_names_is_saved_too(fleet, auto, tmp_path, url, log):
    """It can be the same repository, whose next prune drops that ref once the branch is gone."""
    sh(fleet.path, "config", f"url.{tmp_path}/.insteadOf", "mine:")
    same = sh(fleet.path, "config", "remote.origin.url")
    sh(fleet.path, "remote", "add", "again", same if url == "the same" else "mine:origin.git")
    other = other_clone(tmp_path)
    sh(other, "checkout", "-q", "-b", "feat/r")
    olds = []
    for n in range(2):
        sh(other, "reset", "-q", "--hard", "origin/main")
        olds.append(commit(other, f"old{n}"))
        sh(other, "push", "-q", "-f", "origin", "feat/r")
        sh(fleet.path, "fetch", "-q", "again")
    if not log:
        (fleet.path / ".git/logs/refs/remotes/again/feat/r").unlink()
    sh(other, "reset", "-q", "--hard", "origin/main")
    fleet.prs["feat/r"] = pr(1, "MERGED", commit(other, "new"))
    sh(other, "push", "-q", "-f", "origin", "feat/r")
    auto()
    assert not sh(tmp_path / "origin.git", "for-each-ref", "refs/heads/feat/r")
    sh(fleet.path, "fetch", "-q", "--all", "--prune")
    assert "refs/remotes/again/feat/r" not in all_refs(fleet.path)
    assert set(olds if log else olds[1:]) <= set(saved_commits(fleet.path))


@pytest.mark.parametrize("form", ["files", "reftable"])
def test_the_tip_the_surveys_own_fetch_moved_a_branch_from_is_saved(fleet, auto, tmp_path, form):
    """With reflogs off, that fetch writes the first entry, and only its old side names the tip."""
    sh(fleet.path, "config", "core.logAllRefUpdates", "false")
    old = fleet.branch("feat/r", "old")
    sh(fleet.path, "push", "-q", "origin", "feat/r")
    sh(fleet.path, "branch", "-q", "-D", "feat/r")
    shutil.rmtree(fleet.path / ".git/logs")
    if form == "reftable":
        sh(fleet.path, "refs", "migrate", "--ref-format=reftable")
    other = other_clone(tmp_path)
    sh(other, "checkout", "-q", "-B", "feat/r", "origin/main")
    new = commit(other, "new")
    sh(other, "push", "-q", "-f", "origin", "feat/r")
    fleet.survey()
    fleet.prs["feat/r"] = pr(1, "MERGED", new)
    auto()
    assert "refs/remotes/origin/feat/r" not in all_refs(fleet.path)
    assert old in saved_commits(fleet.path)


def at_days_ago(path: Path, days: int, *args: str) -> None:
    when = f"{int(time.time()) - days * 86400} +0000"
    env = {**os.environ, "GIT_COMMITTER_DATE": when, "GIT_AUTHOR_DATE": when}
    subprocess.run(["git", "-C", str(path), *args], check=True, capture_output=True, env=env)


@pytest.mark.parametrize("form", ["files", "reftable"])
@pytest.mark.parametrize("renamed", [False, True])
def test_the_commit_that_the_oldest_entry_left_names_is_saved(fleet, auto, form, renamed):
    """Git has expired that commit's own entry, and does not list each entry of a rename."""
    if form == "reftable":
        sh(fleet.path, "refs", "migrate", "--ref-format=reftable")
    at_days_ago(fleet.path, 100, "checkout", "-q", "-b", "wip")
    at_days_ago(fleet.path, 40, "commit", "-q", "--allow-empty", "-m", "lost")
    lost = sh(fleet.path, "rev-parse", "HEAD")
    at_days_ago(fleet.path, 5, "commit", "-q", "--amend", "--allow-empty", "-m", "kept")
    tip = sh(fleet.path, "rev-parse", "HEAD")
    name = "feat/z" if renamed else "wip"
    if renamed:
        at_days_ago(fleet.path, 3, "branch", "-m", name)
    at_days_ago(fleet.path, 3, "checkout", "-q", "main")
    sh(fleet.path, "gc", "-q", "--prune=now")
    assert lost not in sh(fleet.path, "reflog", "show", "--format=%H", name)
    fleet.prs[name] = pr(1, "MERGED", tip)
    auto()
    assert name not in local_branches(fleet.path)
    assert lost in saved_commits(fleet.path)


def left_in_the_middle(fleet, form: str) -> tuple[Path, str]:
    """A worktree whose HEAD log names a commit as an old side only: another checkout moved its
    branch there, and then it left. The branch, and so its log, is gone since."""
    if form == "reftable":
        sh(fleet.path, "refs", "migrate", "--ref-format=reftable")
    fleet.branch("x", "x1")
    wt = add_worktree(fleet, "a", "x")
    lost = sh(fleet.path, "commit-tree", "-m", "lost", "-p", "x", "x^{tree}")
    sh(fleet.path, "update-ref", "refs/heads/x", lost)
    sh(wt, "reset", "-q", "--hard", "main")
    sh(wt, "checkout", "-q", "-b", "feat/y")
    tip = commit(wt, "y")
    sh(fleet.path, "branch", "-q", "-D", "x")
    sh(wt, "update-ref", "ORIG_HEAD", tip)
    assert lost not in sh(wt, "reflog", "show", "--format=%H", "HEAD")
    fleet.prs["feat/y"] = pr(1, "MERGED", tip)
    return wt, lost


@pytest.mark.parametrize("form", ["files", "reftable"])
def test_a_commit_that_an_entry_only_left_is_saved(fleet, auto, form):
    wt, lost = left_in_the_middle(fleet, form)
    auto()
    assert not wt.exists()
    assert lost in saved_commits(fleet.path)


def names_last(wt: Path, where: str, lost: str) -> None:
    """The one name of LOST is in what goes with the worktree WT."""
    record = Path(sh(wt, "rev-parse", "--absolute-git-dir"))
    if where == "the log of ORIG_HEAD":
        sh(wt, "config", "core.logAllRefUpdates", "always")
        sh(wt, "update-ref", "ORIG_HEAD", lost)
        sh(wt, "update-ref", "ORIG_HEAD", "HEAD")
    elif where == "a file of a tool":
        (record / "tool").mkdir()
        (record / "tool/state").write_text(f"was={lost};\n")
    else:
        sh(wt, "update-ref", where, lost)


@pytest.mark.parametrize("gone", [False, True])
@pytest.mark.parametrize("form", ["files", "reftable"])
@pytest.mark.parametrize(
    "where",
    ["the log of ORIG_HEAD", "a file of a tool", "ORIG_HEAD", "REBASE_HEAD", "AUTO_MERGE"],
)  # fmt: skip
def test_whatever_names_a_commit_in_a_worktrees_record_counts(fleet, auto, where, form, gone):
    """All of the record goes with it: no list of git's files can be complete."""
    if form == "reftable":
        sh(fleet.path, "refs", "migrate", "--ref-format=reftable")
    tip = fleet.branch("feat/a", "a1")
    wt = add_worktree(fleet, "a", "feat/a")
    lost = sh(fleet.path, "commit-tree", "-m", "lost", "-p", tip, f"{tip}^{{tree}}")
    names_last(wt, where, lost)
    if gone:
        shutil.rmtree(wt)
        assert lost[:12] in fleet.survey()[GONE].reason
        return
    fleet.prs["feat/a"] = pr(1, "MERGED", tip)
    auto()
    assert not wt.exists()
    assert lost in saved_commits(fleet.path)


def test_a_shared_ref_is_not_said_to_be_the_gone_worktrees(fleet):
    sh(fleet.path, "refs", "migrate", "--ref-format=reftable")
    fleet.branch("feat/a", "a1")
    wt = add_worktree(fleet, "a", "feat/a")
    other = sh(fleet.path, "commit-tree", "-m", "other", "-p", "main", "main^{tree}")
    sh(fleet.path, "update-ref", "refs/x/other", other)
    shutil.rmtree(wt)
    assert other[:12] not in fleet.survey()[GONE].reason


@pytest.mark.parametrize("what", ["a missing commit", "a file", "a pipe", "a checksum"])
def test_what_is_no_commit_of_this_repo_in_the_record_changes_nothing(fleet, auto, what):
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    wt = add_worktree(fleet, "a", "feat/a")
    record = Path(sh(wt, "rev-parse", "--absolute-git-dir"))
    if what == "a pipe":
        os.mkfifo(record / "pipe")
    else:
        ids = {"a file": sh(wt, "rev-parse", "HEAD:base"), "a checksum": "3" * 64}
        (record / "note").write_text(f"{ids.get(what, '1' * 40)}\n{'2' * 41}\n{'0' * 40}\n")
    auto()
    assert not wt.exists()
    assert not sh(fleet.path, "for-each-ref", "refs/techne/")


@pytest.mark.parametrize("form", ["files", "reftable"])
def test_a_commit_that_an_entry_of_a_gone_worktree_only_left_is_listed(fleet, form):
    wt, lost = left_in_the_middle(fleet, form)
    del fleet.prs["feat/y"]
    shutil.rmtree(wt)
    assert lost[:12] in fleet.survey()[GONE].reason


@pytest.mark.parametrize("form", ["files", "reftable"])
def test_a_live_log_is_not_said_to_be_the_gone_worktrees(fleet, form):
    """What the entries of another worktree lead to is that one's, not the gone record's."""
    if form == "reftable":
        sh(fleet.path, "refs", "migrate", "--ref-format=reftable")
    fleet.branch("feat/a", "a1")
    fleet.branch("feat/b", "b1")
    gone, live = add_worktree(fleet, "a", "feat/a"), add_worktree(fleet, "b", "feat/b")
    other = commit(live, "other")
    sh(live, "reset", "-q", "--hard", "HEAD^")
    shutil.rmtree(gone)
    assert other[:12] not in fleet.survey()[GONE].reason


@pytest.mark.parametrize("form", ["files", "reftable"])
def test_a_commit_that_the_log_of_an_old_ref_only_left_is_listed(fleet, tmp_path, form):
    if form == "reftable":
        sh(fleet.path, "refs", "migrate", "--ref-format=reftable")
    lost = sh(fleet.path, "commit-tree", "-m", "lost", "-p", "main", "main^{tree}")
    sh(fleet.path, "config", "core.logAllRefUpdates", "false")
    sh(fleet.path, "update-ref", "refs/remotes/origin/x", lost)
    sh(fleet.path, "update-ref", "--create-reflog", "refs/remotes/origin/x", "main")
    sh(tmp_path / "origin.git", "branch", "x/y", "main")
    assert f"only it still names {lost[:12]}" in fleet.survey()[("old-ref", "origin/x")].reason


def test_an_ordinary_clean_up_in_a_reftable_repo_saves_nothing(fleet, auto):
    sh(fleet.path, "refs", "migrate", "--ref-format=reftable")
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    fleet.branch("feat/b", "b1")
    wt = add_worktree(fleet, "a", "feat/a")
    commit(add_worktree(fleet, "b", "feat/b"), "more")
    auto()
    assert not wt.exists()
    assert not sh(fleet.path, "for-each-ref", "refs/techne/")


def test_a_stash_that_git_cannot_list_says_why(fleet, hy):
    (fleet.path / "base").write_text("edited")
    sh(fleet.path, "stash")
    sha = sh(fleet.path, "rev-parse", "refs/stash")
    (fleet.path / ".git/objects" / sha[:2] / sha[2:]).unlink()
    (repo,) = hy.survey(hy.load_sisters([])[0], ME)
    assert f"missing object {sha} for refs/stash" in repo.error


def test_a_failing_stash_list_is_an_error(fleet, hy, monkeypatch):
    real = hy.sp
    monkeypatch.setattr(
        hy, "sp", lambda cmd, *a, **k: real(["false"] if "stash" in cmd else cmd, *a, **k)
    )
    (repo,) = hy.survey(hy.load_sisters([])[0], ME)
    assert "git stash list in " in repo.error


def test_a_signature_shown_in_the_log_is_no_commit(fleet, hy, tmp_path):
    if not shutil.which("ssh-keygen"):
        pytest.skip("no ssh-keygen")
    key = tmp_path / "key"
    make = ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)]
    subprocess.run(make, check=True)
    sh(fleet.path, "refs", "migrate", "--ref-format=reftable")
    for name, value in {
        "gpg.format": "ssh", "user.signingkey": f"{key}.pub", "commit.gpgsign": "true",
        "log.showSignature": "true",
    }.items():  # fmt: skip
        sh(fleet.path, "config", name, value)
    shas = {commit(fleet.path, n) for n in ("one", "two")}
    git_dir = str(fleet.path / ".git")
    assert shas <= hy.logged(str(fleet.path), git_dir, "refs/heads/main")
    here = sh(fleet.path, "rev-parse", "HEAD")
    assert hy._reflog_tip_from_git(str(fleet.path)) == here
    stayed = "checkout: moving from a\u2028b to a\u2028b"  # what another checkout moved is no move
    sh(fleet.path, "update-ref", "-m", stayed, "HEAD", "HEAD^")
    assert hy._reflog_tip_from_git(str(fleet.path)) == here


def test_a_stash_message_that_is_not_utf8_does_not_hide_the_repo(fleet):
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    (fleet.path / "base").write_text("edited")
    subprocess.run(
        ["git", "-C", str(fleet.path), "stash", "push", "-q", "-m", b"caf\xe9"], check=True
    )
    items = fleet.survey()
    assert "caf\\xe9" in items[("stash", "stash@{0}")].reason
    assert items[("local-branch", "feat/a")].group == "remove"


@pytest.mark.parametrize("to", ["heads", "tags"])
def test_another_remote_that_writes_my_own_refs_holds_the_branch(fleet, auto, to):
    """Its next prune would delete my branch, checked out or not."""
    tip = fleet.branch("feat/r", "r")
    sh(fleet.path, "push", "-q", "origin", "feat/r")
    sh(fleet.path, "remote", "add", "again", sh(fleet.path, "config", "remote.origin.url"))
    sh(fleet.path, "config", "remote.again.fetch", f"+refs/heads/feat/*:refs/{to}/feat/*")
    mine = sh(fleet.path, "commit-tree", "-m", "mine", "-p", tip, f"{tip}^{{tree}}")
    sh(fleet.path, "update-ref", f"refs/{to}/feat/r", mine)
    fleet.prs["feat/r"] = pr(1, "MERGED", tip)
    assert f"ties `refs/{to}/feat/r` here" in fleet.survey()[("remote-branch", "feat/r")].reason
    auto()
    assert all_refs(fleet.path)[f"refs/{to}/feat/r"] == mine
    sh(fleet.path, "fetch", "-q", "--prune", "again")
    assert f"refs/{to}/feat/r" in all_refs(fleet.path)


@pytest.mark.parametrize("end", ["\u2028", "\x85", "\x0b", "\x0c", "\x1c"])
def test_a_stash_message_with_an_odd_line_end_is_one_line(fleet, end):
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    (fleet.path / "base").write_text("edited")
    sh(fleet.path, "stash", "push", "-q", "-m", f"one{end}two")
    items = fleet.survey()
    assert ("stash", "stash@{0}") in items
    assert items[("local-branch", "feat/a")].group == "remove"


@pytest.mark.parametrize("how", ["rebase", "bisect", "update-refs"])
def test_a_branch_whose_name_ends_in_a_space_is_in_use_too(fleet, hy, how):
    name = "trail\u00a0"
    fleet.branch(name, "a1")
    wt = add_worktree(fleet, "a", name)
    gitdir = Path(sh(wt, "rev-parse", "--absolute-git-dir"))
    sh(wt, "checkout", "-q", "--detach")
    if how == "bisect":
        (gitdir / "BISECT_START").write_text(f"{name}\n", encoding="utf-8")
    else:
        (gitdir / "rebase-merge").mkdir()
        file = "head-name" if how == "rebase" else "update-refs"
        (gitdir / "rebase-merge" / file).write_text(f"refs/heads/{name}\n", encoding="utf-8")
    assert hy.branches_in_use(str(fleet.path))[f"refs/heads/{name}"] == [str(wt)]


@pytest.mark.parametrize("alias", ["refs/heads/al", "refs/tags/t", "refs/remotes/up/HEAD"])
def test_a_branch_on_origin_that_an_alias_here_leads_to_stays(fleet, auto, tmp_path, alias):
    tip = fleet.branch("feat/r", "r")
    sh(fleet.path, "push", "-q", "origin", "feat/r")
    sh(fleet.path, "branch", "-q", "-D", "feat/r")
    fleet.prs["feat/r"] = pr(1, "MERGED", tip)
    sh(fleet.path, "symbolic-ref", alias, "refs/remotes/origin/feat/r")
    item = fleet.survey()[("remote-branch", "feat/r")]
    assert (item.group, item.auto) == ("review", False)
    assert f"`{alias}` here is an alias of it" in item.reason
    auto()
    assert sh(fleet.path, "rev-parse", alias) == tip
    sh(fleet.path, "symbolic-ref", "--delete", alias)
    sh(fleet.path, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/feat/r")
    auto()
    assert not sh(tmp_path / "origin.git", "for-each-ref", "refs/heads/feat/r"), "git's own alias"


@pytest.mark.parametrize(
    "spec",
    [
        "+refs/heads/*:refs/remotes/origin/*", "refs/heads/feat/*:refs/heads/feat/*",
        "+refs/heads/fe*/r:refs/x/*/y", "feat/r:mine", "+heads/feat/r:tags/t", "refs/heads/feat/r",
        "refs/heads/feat/r:", "^refs/heads/feat/*", "refs/heads/f*at/r:refs/x/*",
        "refs/heads/feat/r*:refs/x/a*", "refs/heads/feat/r*r:refs/x/*", "refs/tags/*:refs/tags/*",
        "+refs/*:refs/mirror/*", "main:mine", "refs/heads/f*/main:refs/x/*",
    ],
)  # fmt: skip
def test_where_a_refspec_writes_a_branch_is_where_git_writes_it(fleet, hy, tmp_path, spec):
    tip = sh(fleet.path, "commit-tree", "-m", "r", "-p", "HEAD", "HEAD^{tree}")
    sh(fleet.path, "push", "-q", str(tmp_path / "origin.git"), f"{tip}:refs/heads/feat/r")
    sh(fleet.path, "update-ref", "-d", "refs/remotes/origin/feat/r")  # git knows origin's URL
    sh(fleet.path, "config", "--unset-all", "remote.origin.fetch")
    subprocess.run(["git", "-C", str(fleet.path), "fetch", "-q", "--no-tags", "origin", spec])
    wrote = [ref for ref, sha in all_refs(fleet.path).items() if sha == tip]
    assert [ref for ref in [hy.lands(spec, "refs/heads/feat/r")] if ref] == wrote


@pytest.mark.parametrize("spec", [":mine", "main", "main:", "HEAD:mine", "+main:heads/mine"])
def test_what_a_refspec_writes_to_is_what_git_writes_to(fleet, hy, spec):
    before = all_refs(fleet.path).keys()
    sh(fleet.path, "config", "--unset-all", "remote.origin.fetch")
    sh(fleet.path, "fetch", "-q", "--no-tags", "origin", spec)
    new = all_refs(fleet.path).keys() - before
    assert {ref for ref in [hy.written_by(spec)] if ref} == new


@pytest.mark.parametrize("how", ["replace", "graft"])
def test_a_commit_that_only_a_replacement_ties_in_is_saved(fleet, auto, how):
    """The next fetch may drop the replacement, and GitHub never had it."""
    tip = fleet.branch("feat/a", "a1")
    fleet.prs["feat/a"] = pr(1, "MERGED", tip)
    wt = add_worktree(fleet, "a", "feat/a")
    lost = commit(wt, "lost")
    sh(wt, "reset", "-q", "--hard", tip)
    top = commit(fleet.path, "top")
    sh(fleet.path, "push", "-q", "origin", "main")
    if how == "replace":
        sh(fleet.path, "replace", "--graft", top, lost)
    else:
        (fleet.path / ".git/info/grafts").write_text(f"{top} {lost}\n")
    assert f"such as {lost[:12]}" in auto()
    assert not wt.exists()


@pytest.mark.parametrize("space", ["\u00a0", "\u3000", "\u2028", "\x85"])
@pytest.mark.parametrize("where", ["here", "on origin"])
def test_a_name_with_a_space_git_allows_is_one_name(fleet, auto, space, where):
    name = f"feat{space}x"
    fleet.branch(name, "a1")
    fleet.prs["feat"] = pr(1, "MERGED", fleet.branch("feat", "b1"))
    if where == "on origin":
        sh(fleet.path, "push", "-q", "origin", name)
        sh(fleet.path, "branch", "-q", "-D", name)
    kind = "local-branch" if where == "here" else "remote-branch"
    assert (kind, name) in fleet.survey()
    auto()
    assert "refs/heads/feat" not in all_refs(fleet.path)


def test_a_damaged_ref_in_the_way_does_not_hide_the_repo(fleet, hy, tmp_path):
    lost, _ = force_pushed_away(fleet, "x")
    sh(tmp_path / "origin.git", "branch", "-q", "-D", "x")
    sh(tmp_path / "origin.git", "branch", "x/y", "main")
    damaged = sh(fleet.path, "commit-tree", "-m", "d", "-p", lost, f"{lost}^{{tree}}")
    sh(fleet.path, "update-ref", "refs/remotes/origin/x", damaged)
    (fleet.path / f".git/objects/{lost[:2]}/{lost[2:]}").unlink()
    fleet.branch("spent")
    items = fleet.survey()
    assert "git cannot read every commit it names" in items[("old-ref", "origin/x")].reason
    assert items[("local-branch", "spent")].group == "remove"


def test_a_fetch_that_fails_for_another_reason_is_an_error(fleet, hy, auto, tmp_path):
    sh(fleet.path, "push", "-q", "origin", "main:gone")
    sh(tmp_path / "origin.git", "branch", "-q", "-D", "gone")
    news(tmp_path)
    sh(tmp_path / "origin.git", "branch", "gone-too", "main")  # no conflict with `gone`
    (fleet.path / ".git/refs/remotes/origin/gone-too.lock").touch()
    (repo,) = hy.survey(hy.load_sisters([])[0], ME)
    assert "git fetch in " in repo.error
    assert "gone-too.lock" in repo.error
    assert repo.items == []
    text = auto()
    assert "Not cleaned: this repo cannot be read (1):\n- repo: git fetch in " in text


@pytest.mark.parametrize("how", ["origin went away", "too slow"])
def test_an_origin_lost_in_the_middle_ends_quietly(fleet, hy, auto, tmp_path, monkeypatch, how):
    """It named its branches, and then the network went: no fault of the repo."""
    news(tmp_path)
    if how == "too slow":
        real = hy.sp

        def slow(cmd, *args, **kwargs):
            if "fetch" in cmd:
                raise RuntimeError("git fetch: timed out")
            return real(cmd, *args, **kwargs)

        monkeypatch.setattr(hy, "sp", slow)
    else:
        once = tmp_path / "once"
        serve = f"mkdir {once} 2>/dev/null && git-upload-pack"
        sh(fleet.path, "config", "remote.origin.uploadpack", serve)
    (repo,) = hy.survey(hy.load_sisters([])[0], ME)
    assert repo.error and repo.away
    if how != "too slow":
        once.rmdir()
    assert auto() == ""


def test_the_audits_own_fetch_drops_nothing_either(hy):
    """checks.md has a fetch of its own, and it needs every option of the survey's."""
    text = (Path(hy.__file__).parents[1] / "references/checks.md").read_text().replace("\\\n", "")
    (command,) = re.findall(r"git -C [^\n]*\bfetch\b[^\n]*", text)
    assert [w for w in command.split() if w in hy.FETCH] == list(hy.FETCH)


def test_a_partial_clone_fetches_no_pull_request_head(fleet, hy, tmp_path):
    """One fetch for each that it lacks, with hundreds of them merged by a squash."""
    origin = tmp_path / "origin.git"
    for key in ("allowFilter", "allowAnySHA1InWant"):
        sh(origin, "config", f"uploadpack.{key}", "true")
    partial = tmp_path / "partial"
    subprocess.run(
        ["git", "clone", "-q", "--filter=blob:none", f"file://{origin}", str(partial)], check=True
    )
    head = fleet.branch("feat/a", "a1")
    sh(fleet.path, "push", "-q", "origin", f"{head}:refs/pull/1/head")
    lost = commit(partial, "lost")
    sh(partial, "reset", "-q", "--hard", "HEAD~1")
    assert hy.unnamed(str(partial), {lost}, {head}, {}) == [lost]
    batch = ["git", "-C", str(partial), "cat-file", "--batch-all-objects", "--batch-check"]
    assert head not in subprocess.run(batch, capture_output=True, text=True, check=True).stdout


# ----------------------------------------- one repo or worktree that cannot be read --


def without_git_lfs(path: Path) -> None:
    """Git LFS is set up, and its program is not on PATH: git then cannot compare its files."""
    for key, value in {
        "filter.lfs.process": "no-such-git-lfs filter-process",  # git asks this one first
        "filter.lfs.clean": "no-such-git-lfs clean -- %f",
        "filter.lfs.smudge": "cat",
        "filter.lfs.required": "true",
    }.items():
        sh(path, "config", key, value)
    exclude = path / ".git/info/attributes"
    exclude.write_text("*.bin filter=lfs\n")


def test_a_worktree_git_cannot_read_is_named_and_hides_nothing(fleet, hy, auto):
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a.bin"))
    fleet.prs["feat/b"] = pr(2, "MERGED", fleet.branch("feat/b", "b1"))
    a, b = (add_worktree(fleet, name, f"feat/{name}") for name in "ab")
    without_git_lfs(fleet.path)
    os.utime(a / "a.bin", (1, 1))  # so that git has to read it again
    for items in surveys(fleet, hy):
        held = items[("worktree", ".claude/worktrees/a")]
        assert (held.group, held.left) == ("review", "held")
        assert hy.UNREADABLE in held.reason
        assert "no-such-git-lfs" in held.reason
        assert "\n" not in held.reason
    text = auto()
    assert "- repo: worktree `.claude/worktrees/a`: PR #1 merged; git cannot read it: " in text
    assert a.exists()
    assert not b.exists(), "the other one goes"


def test_a_main_checkout_git_cannot_read_is_named_and_hides_nothing(fleet, hy, auto):
    commit(fleet.path, "m.bin")
    sh(fleet.path, "push", "-q", "origin", "main")
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    without_git_lfs(fleet.path)
    os.utime(fleet.path / "m.bin", (1, 1))
    for items in surveys(fleet, hy):
        assert "no-such-git-lfs" in items[("dirty-main", "unknown")].reason
    text = auto()
    assert "local-branch `feat/a`" in text
    assert "the main checkout: git cannot read it: " in text


@pytest.mark.parametrize("what", ["worktree_blockers", "main checkout"])
def test_a_run_out_of_time_blames_no_worktree(fleet, hy, auto, monkeypatch, what):
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    add_worktree(fleet, "a", "feat/a")
    real = hy.git

    def late(*args, **_):
        if what != "main checkout" or args[1:] == ("status", "--porcelain"):
            monkeypatch.setattr(hy, "over_deadline", lambda: True)
            raise RuntimeError("deadline passed")
        return real(*args)

    monkeypatch.setattr(hy, "git" if what == "main checkout" else what, late)
    assert auto() == ""


@pytest.mark.parametrize("silent", ["gh", "origin", "default branch"])
def test_no_answer_from_github_or_origin_ends_a_run_without_a_word(
    fleet, hy, auto, monkeypatch, tmp_path, silent
):
    def off(*_):
        raise RuntimeError("error connecting to api.github.com")

    if silent == "origin":
        sh(fleet.path, "remote", "set-url", "origin", str(tmp_path / "nowhere.git"))
    else:
        monkeypatch.setattr(hy, "fetch_prs" if silent == "gh" else "default_branch", off)
    (repo,) = hy.survey(hy.load_sisters([])[0], ME)
    assert repo.error
    assert auto() == ""


def test_a_surprise_in_one_repo_is_named(fleet, hy, auto, monkeypatch):
    def surprise(*_a, **_k):
        raise KeyError

    monkeypatch.setattr(hy, "collect", surprise)
    assert auto() == "Not cleaned: this repo cannot be read (1):\n- repo: KeyError"


def test_a_folder_name_that_is_not_utf8_costs_its_own_repo_only(fleet, hy):
    sh(fleet.path, "branch", "x")
    odd = os.path.join(os.fsencode(fleet.path), b".claude", b"caf\xe9")
    add = ["git", "-C", str(fleet.path), "worktree", "add", "-q"]
    subprocess.run([*map(os.fsencode, add), odd, b"x"], check=True)
    (repo,) = hy.survey(hy.load_sisters([])[0], ME)
    assert "utf-8" in repo.error


def test_the_json_has_no_field_for_the_run_itself(fleet, hy, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["hygiene.py", "--json"])
    assert hy.main() == 0
    (repo,) = json.loads(capsys.readouterr().out)
    assert set(repo) == {"name", "slug", "path", "items", "error", "base"}


# ---------------------------------------------------- what git does not show --


@pytest.mark.parametrize("flag", ["--skip-worktree", "--assume-unchanged"])
@pytest.mark.parametrize("was", ["file", "link"])
def test_a_pipe_in_place_of_a_file_holds_and_does_not_hang(fleet, hy, monkeypatch, flag, was):
    """`git hash-object` waits for ever for somebody to write into it."""
    fleet.branch("feat/a", "a1")
    a = add_worktree(fleet, "a", "feat/a")
    if was == "link":
        (a / "to").symlink_to("a1")
        sh(a, "add", "to")
        sh(a, "commit", "-q", "-m", "a link")
    name = "to" if was == "link" else "a1"
    fleet.prs["feat/a"] = pr(1, "MERGED", sh(a, "rev-parse", "HEAD"))
    sh(a, "update-index", flag, name)
    assert fleet.survey()[("worktree", ".claude/worktrees/a")].group == "remove"
    (a / name).unlink()
    os.mkfifo(a / name)
    monkeypatch.setattr(hy, "_deadline", time.time() + 20)  # a call that hangs is cut there
    held = fleet.survey()[("worktree", ".claude/worktrees/a")]
    assert held.group == "review"
    assert f"a change git was told to hide: {name}" in held.reason


@pytest.mark.parametrize("stands", ["a file in it", "a link", "a file", "nothing", "no folder"])
@pytest.mark.parametrize("told", [False, True])
def test_work_in_the_folder_of_a_submodule_nobody_checked_out_is_held(
    fleet, auto, tmp_path, stands, told
):
    """`git status` is silent about it, and `git worktree remove` deletes it."""
    fleet.branch("feat/a", "a1")
    a = add_worktree(fleet, "a", "feat/a")
    sh(a, "update-index", "--add", "--cacheinfo", f"160000,{sh(a, 'rev-parse', 'HEAD')},lib")
    sh(a, "commit", "-q", "-m", "a submodule")
    if told:
        sh(a, "update-index", "--assume-unchanged", "lib")
    if stands == "a file in it":
        (a / "lib").mkdir()
        (a / "lib/notes.txt").write_text("mine")
    elif stands == "a link":
        (tmp_path / "empty").mkdir()
        (a / "lib").symlink_to(tmp_path / "empty")
    elif stands == "a file":
        (a / "lib").write_text("mine")
    elif stands == "nothing":
        (a / "lib").mkdir()
    fleet.prs["feat/a"] = pr(1, "MERGED", sh(a, "rev-parse", "HEAD"))
    auto()
    # A folder that is not there is a change that git shows, unless it was told not to.
    assert a.exists() is not (stands == "nothing" or (stands == "no folder" and told))


@pytest.mark.parametrize("ref_format", ["files", "reftable"])
@pytest.mark.parametrize("ends", ["--abort", "--commit"])
def test_a_notes_merge_holds_until_it_ends(fleet, hy, ref_format, ends):
    """git leaves the folder of a finished one, which held the worktree for good."""
    if ref_format == "reftable":
        sh(fleet.path, "refs", "migrate", "--ref-format=reftable")
    fleet.branch("feat/a", "a1")
    a = add_worktree(fleet, "a", "feat/a")
    fleet.prs["feat/a"] = pr(1, "MERGED", sh(a, "rev-parse", "HEAD"))
    sh(a, "notes", "add", "-m", "ours")
    sh(a, "notes", "--ref=other", "add", "-m", "theirs")
    merge = subprocess.run(["git", "-C", str(a), "notes", "merge", "other"], capture_output=True)
    assert merge.returncode == 1, "a conflict"
    at = ("worktree", ".claude/worktrees/a")
    for items in surveys(fleet, hy):
        assert hy.IN_PROGRESS_HOLD in items[at].reason
    sh(a, "notes", "merge", ends)
    assert Path(sh(a, "rev-parse", "--absolute-git-dir"), "NOTES_MERGE_WORKTREE").is_dir()
    for items in surveys(fleet, hy):
        assert items[at].group == "remove"


# --------------------------------------------------------- the line of a gone worktree --


def test_the_line_of_a_gone_worktree_leaves_out_what_github_has(fleet, hy):
    """After a plain fetch it listed the head of every pull request merged since."""
    fleet.branch("feat/a", "a1")
    wt = add_worktree(fleet, "a", "feat/a")
    heads = {s: fleet.branch(s, f"{s}1", f"{s}2") for s in ("MERGED", "OPEN")}
    for number, (state, sha) in enumerate(heads.items(), 1):
        fleet.prs[state] = pr(number, state, sha)
    older = sh(fleet.path, "rev-parse", "MERGED~1")
    seen = (older, *heads.values())
    lines = "".join(f"{sha}\tnot-for-merge\tbranch 'x' of o/r\n" for sha in seen)
    Path(sh(wt, "rev-parse", "--absolute-git-dir"), "FETCH_HEAD").write_text(lines)
    sh(fleet.path, "branch", "-q", "-D", *heads)
    shutil.rmtree(wt)
    for items in surveys(fleet, hy):
        assert f"only this record still names {heads['OPEN'][:12]}: first" in items[GONE].reason


@pytest.mark.parametrize("where", ["refs/worktree/mine", "refs/bisect/bad", "MERGE_AUTOSTASH"])
def test_the_line_of_a_gone_worktree_counts_its_own_refs(fleet, hy, where):
    fleet.branch("feat/a", "a1")
    wt = add_worktree(fleet, "a", "feat/a")
    lost = sh(wt, "commit-tree", "-m", "aside", "-p", "HEAD", "HEAD^{tree}")
    sh(wt, "update-ref", where, lost)
    shutil.rmtree(wt)
    for items in surveys(fleet, hy):
        assert f"only this record still names {lost[:12]}: first" in items[GONE].reason


def test_the_line_of_a_gone_worktree_counts_what_a_rebase_set_aside(fleet, hy):
    fleet.branch("feat/a", "a1")
    commit(fleet.path, "later")
    wt = add_worktree(fleet, "a", "feat/a")
    (wt / "base").write_text("hours of work")
    stop = ["-c", "sequence.editor=echo break >", "rebase", "-q", "-i", "--autostash", "main"]
    sh(wt, *stop)
    aside = Path(sh(wt, "rev-parse", "--absolute-git-dir"), "rebase-merge/autostash")
    lost = aside.read_text().strip()
    shutil.rmtree(wt)
    for items in surveys(fleet, hy):
        assert lost[:12] in items[GONE].reason


@pytest.mark.parametrize("form", ["files", "reftable"])
@pytest.mark.parametrize("since", ["", "moved", "deleted", "no log"])
@pytest.mark.parametrize("name", ["notes.md", "a1"])
def test_the_line_of_a_gone_worktree_names_staged_files(fleet, auto, tmp_path, name, since, form):
    """git drops the record without a word, and its index is the last to name what they hold."""
    if form == "reftable":
        sh(fleet.path, "refs", "migrate", "--ref-format=reftable")
    if since == "no log":  # none of the branch either, which git shows in its place
        sh(fleet.path, "config", "core.logAllRefUpdates", "false")
    fleet.branch("feat/a", "a1")
    wt = add_worktree(fleet, "a", "feat/a")
    (wt / name).write_text("hours of work")
    sh(wt, "add", name)
    shutil.rmtree(wt)
    if since in ("moved", "deleted"):
        ref = ["refs/heads/feat/a", "main"] if since == "moved" else ["-d", "refs/heads/feat/a"]
        sh(fleet.path, "update-ref", *ref)
    reason = fleet.survey()[GONE].reason
    if (since, form) == ("deleted", "reftable"):  # git shows no log of a HEAD that leads nowhere
        assert "git cannot tell whether files are staged in it" in reason
        return
    assert f"it holds 1 staged file(s), such as {name}, and they go with it" in reason
    assert "such as " + name in auto()
    assert "in conflict" not in reason
    assert rescued(fleet, tmp_path)[name] == "hours of work"


def rescued(fleet, tmp_path: Path) -> dict[str, str]:
    """The files that the commands in the line of the gone worktree write to an empty folder."""
    out = tmp_path / "out"
    out.mkdir()
    for part in fleet.survey()[GONE].reason.split("`")[1::2]:
        if "checkout-index" in part:
            command = shlex.split(part.replace("EMPTY_FOLDER", str(out)))
            subprocess.run(command, cwd=tmp_path, check=True)
    return {f.relative_to(out).as_posix(): f.read_text() for f in out.rglob("*") if f.is_file()}


def test_a_staged_file_that_a_sparse_checkout_leaves_out_is_written_too(fleet, tmp_path):
    fleet.branch("feat/a", "a1")
    wt = add_worktree(fleet, "a", "feat/a")
    (wt / "d").mkdir()
    (wt / "d/x").write_text("hours of work")
    sh(wt, "add", "d/x")
    sh(wt, "sparse-checkout", "set", "e")
    assert not (wt / "d/x").exists()
    shutil.rmtree(wt)
    assert rescued(fleet, tmp_path)["d/x"] == "hours of work"


def test_every_version_of_a_file_in_conflict_is_written(fleet, tmp_path):
    """After `git apply -3` or `git stash pop` nothing is in progress."""
    fleet.branch("feat/a", "a1")
    wt = add_worktree(fleet, "a", "feat/a")
    (wt / "a1").write_text("hours of work\n")
    sh(wt, "add", "a1")
    patch = tmp_path / "patch"
    patch.write_text(sh(wt, "diff", "--cached", "--full-index") + "\n")
    (wt / "a1").write_text("something else\n")
    sh(wt, "add", "a1")
    sh(wt, "commit", "-q", "-m", "else")
    subprocess.run(["git", "-C", str(wt), "apply", "-3", str(patch)], capture_output=True)
    assert sh(wt, "ls-files", "--unmerged")
    shutil.rmtree(wt)
    assert "is in progress" not in fleet.survey()[GONE].reason
    assert "hours of work\n" in rescued(fleet, tmp_path).values()


def test_a_file_that_is_in_a_commit_is_not_said_to_be_staged(fleet):
    fleet.branch("feat/a", "a1")
    fleet.branch("feat/b", "a1", "b1")
    wt = add_worktree(fleet, "a", "feat/a")
    sh(fleet.path, "update-ref", "refs/heads/feat/a", "feat/b")
    sh(wt, "reset", "-q")
    (wt / "new").write_text("mine")
    sh(wt, "add", "new")
    shutil.rmtree(wt)
    assert "it holds 1 staged file(s), such as new, " in fleet.survey()[GONE].reason


@pytest.mark.parametrize("form", ["files", "reftable"])
@pytest.mark.parametrize(
    "since", ["", "moved", "deleted", "no log", "a file removed", "never checked out"]
)
def test_a_gone_worktree_with_nothing_staged_adds_no_words(fleet, since, form):
    if form == "reftable":
        sh(fleet.path, "refs", "migrate", "--ref-format=reftable")
    if since == "no log":  # none of the branch either, which git shows in its place
        sh(fleet.path, "config", "core.logAllRefUpdates", "false")
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    wt = add_worktree(fleet, "a", "feat/a")
    (wt / "a1").write_text("not staged")
    if since == "a file removed":
        sh(wt, "rm", "-q", "--cached", "base")
    elif since == "never checked out":
        Path(sh(wt, "rev-parse", "--absolute-git-dir"), "index").unlink()
    shutil.rmtree(wt)
    if since == "moved":
        sh(fleet.path, "update-ref", "refs/heads/feat/a", "main")
    elif since == "deleted":
        sh(fleet.path, "update-ref", "-d", "refs/heads/feat/a")
    reason = fleet.survey()[GONE].reason
    if (since, form) == ("deleted", "reftable"):
        assert "git cannot tell whether files are staged in it" in reason
        return
    assert "staged" not in reason
    assert "goes with it" not in reason


def test_the_line_of_a_gone_worktree_says_when_its_index_cannot_be_read(fleet):
    fleet.branch("feat/a", "a1")
    wt = add_worktree(fleet, "a", "feat/a")
    Path(sh(wt, "rev-parse", "--absolute-git-dir"), "index").write_text("damaged")
    shutil.rmtree(wt)
    assert "git cannot tell whether files are staged in it" in fleet.survey()[GONE].reason


def test_the_line_of_a_gone_worktree_names_a_submodules_repository(fleet, tmp_path):
    lib = tmp_path / "lib"
    lib.mkdir()
    sh(lib, "init", "-q", "-b", "main")
    commit(lib, "l1")
    fleet.branch("feat/a", "a1")
    wt = add_worktree(fleet, "a", "feat/a")
    sh(wt, "-c", "protocol.file.allow=always", "submodule", "--quiet", "add", str(lib), "sub")
    sh(wt, "commit", "-q", "-m", "sub")
    record = sh(wt, "rev-parse", "--absolute-git-dir")
    shutil.rmtree(wt)
    reason = fleet.survey()[GONE].reason
    assert f"a submodule's repository goes with it: look in `{record}/modules` first" in reason


@pytest.mark.parametrize("form", ["files", "reftable"])
@pytest.mark.parametrize("kind", ["cherry-pick", "rebase"])
def test_the_line_of_a_gone_worktree_says_what_it_was_stopped_in(fleet, kind, form):
    """A sequencer's list has short ids, which are not read as commits."""
    if form == "reftable":
        sh(fleet.path, "refs", "migrate", "--ref-format=reftable")
    fleet.branch("feat/a", "a1")
    fleet.branch("feat/b", "a1", "b2")
    wt = add_worktree(fleet, "a", "feat/a")
    (wt / "a1").write_text("other")
    sh(wt, "commit", "-q", "-a", "-m", "other")
    args = ["main..feat/b"] if kind == "cherry-pick" else ["--exec", "false", "feat/b"]
    subprocess.run(["git", "-C", str(wt), kind, *args], capture_output=True)
    shutil.rmtree(wt)
    assert "is in progress, and its state goes with it" in fleet.survey()[GONE].reason


# ------------------------------------------------------- whatever a damaged file raises --


@pytest.mark.parametrize("error", [RuntimeError, OSError, ValueError])
def test_what_stops_a_save_or_a_look_never_stops_the_run(
    fleet, hy, auto, monkeypatch, tmp_path, error, capsys
):
    def damaged(*_a, **_k):
        raise error("damaged")

    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    wt = add_worktree(fleet, "a", "feat/a")
    fleet.branch("feat/b", "b1")
    shutil.rmtree(add_worktree(fleet, "b", "feat/b"))
    plan = fleet.plan(tmp_path)
    with monkeypatch.context() as m:
        m.setattr(hy, "only_recorded", damaged)
        reason = fleet.survey()[("prune", ".claude/worktrees/b")].reason
        assert "git cannot read every commit it names" in reason
    with monkeypatch.context() as m:
        m.setattr(hy, "only_logged", damaged)
        assert "cannot be saved (damaged)" in auto()
    with monkeypatch.context() as m:
        m.setattr(hy, "execute", damaged)
        assert hy.apply(plan) == 1
        assert "failed worktree `.claude/worktrees/a`: damaged" in capsys.readouterr().out
    assert wt.exists()


# ----------------------------------------------------------------- apply --


def test_apply_removes_exactly_what_was_approved(fleet, hy, tmp_path, capsys):
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    fleet.prs["feat/b"] = pr(2, "MERGED", fleet.branch("feat/b", "b1"))
    wt = add_worktree(fleet, "b", "feat/b")
    tip = fleet.branch("remote-only", "r1")
    sh(fleet.path, "push", "-q", "origin", "remote-only")
    sh(fleet.path, "branch", "-q", "-D", "remote-only")
    fleet.prs["remote-only"] = pr(3, "MERGED", tip)
    fleet.branch("wip", "w1")

    assert hy.apply(fleet.plan(tmp_path)) == 0
    assert local_branches(fleet.path) == {"main", "wip"}
    assert not wt.exists()
    assert sh(fleet.path, "ls-remote", "--heads", "origin", "remote-only") == ""


def test_apply_keeps_a_branch_that_moved_after_the_plan(fleet, hy, tmp_path, capsys):
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    plan = fleet.plan(tmp_path)
    sh(fleet.path, "checkout", "-q", "feat/a")
    commit(fleet.path, "late")
    sh(fleet.path, "checkout", "-q", "main")

    assert hy.apply(plan) == 0
    assert "feat/a" in local_branches(fleet.path)
    assert "no longer safe or it moved" in capsys.readouterr().out


def test_apply_keeps_a_worktree_that_became_dirty(fleet, hy, tmp_path):
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    wt = add_worktree(fleet, "a", "feat/a")
    plan = fleet.plan(tmp_path)
    (wt / "notes.txt").write_text("new work")

    assert hy.apply(plan) == 0
    assert (wt / "notes.txt").exists()
    assert "feat/a" in local_branches(fleet.path)


def test_the_remote_delete_is_leased_on_the_planned_tip(fleet, hy):
    tip = fleet.branch("r", "r1")
    sh(fleet.path, "push", "-q", "origin", "r")
    other = fleet.branch("r2", "r2")
    sh(fleet.path, "push", "-q", "--force", "origin", "r2:r")  # someone pushed since
    repo = hy.Repo("repo", f"{ME}/repo", str(fleet.path))
    item = hy.Item("remote-branch", "r", "remove", "", sha=tip)
    with pytest.raises(RuntimeError):
        hy.execute(repo, item)
    assert sh(fleet.path, "ls-remote", "--heads", "origin", "r").split()[0] == other


def test_a_file_created_between_survey_and_removal_stops_the_removal(fleet, hy):
    tip = fleet.branch("feat/a", "a1")
    wt = add_worktree(fleet, "a", "feat/a")
    (wt / "notes.txt").write_text("written after the survey")
    repo = hy.Repo("repo", f"{ME}/repo", str(fleet.path))
    item = hy.Item("worktree", "a", "remove", "", sha=tip, path=str(wt), branch="feat/a")
    with pytest.raises(RuntimeError):
        hy.execute(repo, item)
    assert (wt / "notes.txt").exists()


# ------------------------------------------------------- held and removed --


def test_a_remote_branch_with_no_pr_is_never_removed_even_inside_main(fleet):
    sh(fleet.path, "push", "-q", "origin", "main:develop")  # a long-lived branch, or a teammate's
    item = fleet.survey()[("remote-branch", "develop")]
    assert (item.group, item.reason) == ("review", "no PR")


def test_a_pr_merged_into_another_branch_is_not_finished(fleet):
    fleet.prs["feat/child"] = pr(2, "MERGED", fleet.branch("feat/child", "c1"), base="feat/parent")
    item = fleet.survey()[("local-branch", "feat/child")]
    assert item.group == "review"
    assert "merged into feat/parent, not main" in item.reason


def ignore(fleet, *patterns: str) -> None:
    (fleet.path / ".gitignore").write_text("\n".join(patterns) + "\n")
    sh(fleet.path, "add", ".gitignore")
    sh(fleet.path, "commit", "-q", "-m", "ignore")
    sh(fleet.path, "push", "-q", "origin", "main")


def test_ignored_work_holds_a_worktree_but_build_output_does_not(fleet):
    ignore(fleet, "COMMITS.md", ".venv/", "logs/")
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    fleet.prs["feat/b"] = pr(2, "MERGED", fleet.branch("feat/b", "b1"))
    a, b = add_worktree(fleet, "a", "feat/a"), add_worktree(fleet, "b", "feat/b")
    (a / "COMMITS.md").write_text("plan")
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(b / ".venv")], check=True)
    (b / "logs").mkdir()
    (b / "logs" / "dev-latest.log").write_text(DEV_LOG)
    items = fleet.survey()
    held = items[("worktree", ".claude/worktrees/a")]
    assert held.group == "review"
    assert "ignored files that are not build output: COMMITS.md" in held.reason
    b_item = items[("worktree", ".claude/worktrees/b")]
    assert b_item.group == "remove", b_item.reason


@pytest.mark.parametrize("folder", ["build", "logs", "mutants", "target", ".astro"])
@pytest.mark.parametrize("name", ["handmade.rs", "notes.md", "data.csv", "plan.json"])
def test_a_hand_written_file_in_a_build_folder_holds_its_worktree(
    fleet, hy, tmp_path, folder, name
):
    """#682: the name of the folder alone let --auto delete it for good."""
    ignore(fleet, f"{folder}/")
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    a = add_worktree(fleet, "a", "feat/a")
    plan = fleet.plan(tmp_path)  # approved while the worktree was still clean
    (a / folder).mkdir()
    (a / folder / name).write_text("mine")
    held = fleet.survey()[("worktree", ".claude/worktrees/a")]
    assert (held.group, held.auto) == ("review", False)
    assert held.reason.endswith(f"ignored files that are not build output: {folder}/{name}")
    hy.apply(plan)
    assert (a / folder / name).read_text() == "mine"


@pytest.mark.parametrize("flag", ["--skip-worktree", "--assume-unchanged"])
def test_an_edit_git_was_told_to_hide_holds_its_worktree(fleet, flag):
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    a = add_worktree(fleet, "a", "feat/a")
    sh(a, "update-index", flag, "base")
    assert fleet.survey()[("worktree", ".claude/worktrees/a")].group == "remove"
    was = (a / "base").read_text()
    (a / "base").write_text("my local settings")
    held = fleet.survey()[("worktree", ".claude/worktrees/a")]
    assert held.group == "review"
    assert "a change git was told to hide: base" in held.reason
    (a / "base").write_text(was)
    (a / "base").chmod(0)  # git cannot say whether it changed
    try:
        assert fleet.survey()[("worktree", ".claude/worktrees/a")].group == "review"
    finally:
        (a / "base").chmod(0o644)


def test_a_session_that_starts_during_the_last_look_keeps_the_worktree(fleet, hy, monkeypatch):
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    a = add_worktree(fleet, "a", "feat/a")
    (repo,) = hy.survey(hy.load_sisters([])[0], ME)
    (item,) = [i for i in repo.items if i.kind == "worktree"]
    for later in ([str(a / "src")], None):
        answers = iter([[], later])
        monkeypatch.setattr(hy, "busy_paths", lambda answers=answers: next(answers))
        with pytest.raises(RuntimeError, match="held: "):
            hy.execute(repo, item)
        assert a.is_dir()


def test_a_file_saved_during_the_last_look_keeps_the_worktree(fleet, hy, monkeypatch):
    ignore(fleet, ".env")
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    a = add_worktree(fleet, "a", "feat/a")
    (repo,) = hy.survey(hy.load_sisters([])[0], ME)
    (item,) = [i for i in repo.items if i.kind == "worktree"]
    look = hy.hand_made

    def slow(*args):
        got = look(*args)
        (a / ".env").write_text("KEY=1")
        return got

    monkeypatch.setattr(hy, "hand_made", slow)
    with pytest.raises(RuntimeError, match=r"held: .*\.env"):
        hy.execute(repo, item)
    assert (a / ".env").read_text() == "KEY=1"


def test_a_proof_that_changed_during_the_last_look_keeps_the_worktree(fleet, hy, monkeypatch):
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    a = add_worktree(fleet, "a", "feat/a")
    (repo,) = hy.survey(hy.load_sisters([])[0], ME)
    (item,) = [i for i in repo.items if i.kind == "worktree"]
    holds = iter([hy.Hold([], "a" * 40, ""), hy.Hold([], "", "")])
    monkeypatch.setattr(hy, "worktree_blockers", lambda *a, **k: next(holds))
    with pytest.raises(RuntimeError, match="it changed just now"):
        hy.execute(repo, item)
    assert a.is_dir()


def test_an_edit_hidden_during_the_last_look_keeps_the_worktree(fleet, hy, monkeypatch):
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    a = add_worktree(fleet, "a", "feat/a")
    sh(a, "update-index", "--skip-worktree", "base")
    (repo,) = hy.survey(hy.load_sisters([])[0], ME)
    (item,) = [i for i in repo.items if i.kind == "worktree"]

    look = hy.unlike_index

    def slow(wpath, told=False):
        if told:
            return look(wpath, told)
        (a / "base").write_text("mine")
        return ""

    monkeypatch.setattr(hy, "unlike_index", slow)
    with pytest.raises(RuntimeError, match="told to hide: base"):
        hy.execute(repo, item)


def test_the_build_folders_are_not_read_when_something_else_holds(fleet, hy, monkeypatch):
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    a = add_worktree(fleet, "a", "feat/a")
    (a / "new").write_text("x")
    monkeypatch.setattr(hy, "hand_made", lambda *_: pytest.fail("not needed"))
    assert fleet.survey()[("worktree", ".claude/worktrees/a")].group == "review"


def test_a_folder_git_cannot_read_holds_its_worktree(fleet):
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    shut = add_worktree(fleet, "a", "feat/a") / os.fsdecode(b"drafts-\xe9")
    shut.mkdir()
    (shut / "idea.md").write_text("mine")
    shut.chmod(0)
    try:
        held = fleet.survey()[("worktree", ".claude/worktrees/a")]
    finally:
        shut.chmod(0o755)
    assert held.group == "review"
    assert "git status warned: " in held.reason
    assert "drafts" in held.reason


def test_many_hidden_files_are_all_compared(fleet, hy):
    names = [f"h{n:03}" for n in range(205)]
    for name in names:
        (fleet.path / name).write_text(name)
    sh(fleet.path, "add", "-A")
    sh(fleet.path, "update-index", "--assume-unchanged", *names)
    assert hy.unlike_index(str(fleet.path), told=True) == ""
    (fleet.path / "base").write_text("an edit that git status shows")
    assert hy.unlike_index(str(fleet.path), told=True) == ""
    (fleet.path / "h204").write_text("mine")
    assert hy.unlike_index(str(fleet.path), told=True) == "h204"


def test_an_ignored_file_whose_name_is_not_utf8_is_shown_and_held(fleet):
    ignore(fleet, "*.txt")
    sh(fleet.path, "config", "core.quotePath", "false")
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    a = add_worktree(fleet, "a", "feat/a")
    (a / os.fsdecode(b"caf\xe9.txt")).write_text("mine")
    held = fleet.survey()[("worktree", ".claude/worktrees/a")]
    assert held.group == "review"
    held.reason.encode("utf-8")


def test_a_newline_in_a_name_cannot_forge_a_line_of_the_report(fleet):
    ignore(fleet, "build/")
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    a = add_worktree(fleet, "a", "feat/a")
    (a / "build").mkdir()
    (a / "build" / "x\n- repo: worktree `other`").write_text("mine")
    reason = fleet.survey()[("worktree", ".claude/worktrees/a")].reason
    assert "\n" not in reason
    assert "build/x\\n- repo" in reason


def test_hidden_edits_are_unknown_when_git_cannot_list_them(hy, monkeypatch, tmp_path):
    monkeypatch.setattr(hy, "_git_ok", lambda *_: None)
    assert hy.unlike_index(str(tmp_path), told=True)


def test_a_build_file_name_that_is_not_utf8_is_shown_and_held(fleet):
    ignore(fleet, "build/")
    sh(fleet.path, "config", "core.quotePath", "false")
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    a = add_worktree(fleet, "a", "feat/a")
    os.makedirs(os.fsencode(a / "build"))
    with open(os.path.join(os.fsencode(a / "build"), b"caf\xe9.md"), "w") as f:
        f.write("mine")
    reason = fleet.survey()[("worktree", ".claude/worktrees/a")].reason
    assert "build/caf\\xe9.md" in reason
    reason.encode("utf-8")


def test_the_reason_of_an_unreadable_folder_can_be_printed(hy, monkeypatch, tmp_path):
    def fail(*_):
        raise hy.build_output.CannotTell(os.fsdecode(b"build/caf\xe9\n- forged: Permission denied"))

    monkeypatch.setattr(hy.build_output, "unproven", fail)
    unknown = hy.hand_made(str(tmp_path), ["build/"], "")[1]
    unknown.encode("utf-8")
    assert "\n" not in unknown


@pytest.mark.parametrize("error", [OSError(5, "Input/output error"), NotImplementedError("zip")])
def test_an_error_in_the_look_is_unknown_not_clean(hy, monkeypatch, tmp_path, error):
    def fail(*_):
        raise error

    monkeypatch.setattr(hy.build_output, "unproven", fail)
    found, unknown = hy.hand_made(str(tmp_path), ["build/"], "")
    assert not found
    assert hy.OUTPUT_UNKNOWN in unknown


def test_a_copy_of_a_file_in_the_default_branch_does_not_hold(fleet):
    ignore(fleet, "build/")
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    a = add_worktree(fleet, "a", "feat/a")
    (a / "build").mkdir()
    shutil.copy(a / "base", a / "build/base")
    assert fleet.survey()[("worktree", ".claude/worktrees/a")].group == "remove"


def test_a_closed_prs_worktree_names_its_hand_written_file_too(fleet):
    """A person decides on this one, so they are told what is in it."""
    ignore(fleet, "build/")
    fleet.prs["feat/a"] = pr(1, "CLOSED", fleet.branch("feat/a", "a1"))
    a = add_worktree(fleet, "a", "feat/a")
    (a / "build").mkdir()
    (a / "build/notes.md").write_text("mine")
    assert "build/notes.md" in fleet.survey()[("worktree", ".claude/worktrees/a")].reason


def test_a_file_made_between_survey_and_removal_in_a_build_folder_is_kept(fleet, hy):
    ignore(fleet, "build/")
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    a = add_worktree(fleet, "a", "feat/a")
    (repo,) = hy.survey(hy.load_sisters([])[0], ME)
    (item,) = [i for i in repo.items if i.kind == "worktree"]
    (a / "build").mkdir()
    (a / "build/notes.md").write_text("mine")
    with pytest.raises(RuntimeError, match=r"held: .*build/notes\.md"):
        hy.execute(repo, item)
    assert (a / "build/notes.md").exists()


@pytest.mark.skipif(os.getuid() == 0, reason="root reads anything")
def test_a_build_folder_nobody_can_read_holds_its_worktree(fleet, hy):
    ignore(fleet, "logs/")
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    shut = add_worktree(fleet, "a", "feat/a") / "logs/shut"
    shut.mkdir(parents=True)
    shut.chmod(0)
    try:
        held = fleet.survey()[("worktree", ".claude/worktrees/a")]
    finally:
        shut.chmod(0o755)
    assert held.group == "review"
    assert hy.OUTPUT_UNKNOWN in held.reason


def test_a_worktree_holding_another_worktree_is_held(fleet):
    ignore(fleet, ".claude/worktrees/")
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    outer = add_worktree(fleet, "a", "feat/a")
    fleet.branch("inner")
    sh(fleet.path, "worktree", "add", "-q", str(outer / ".claude" / "worktrees" / "n"), "inner")
    item = fleet.survey()[("worktree", ".claude/worktrees/a")]
    assert item.group == "review"
    assert "1 worktree(s) inside it" in item.reason


def test_a_config_hiding_untracked_files_does_not_hide_them_here(fleet):
    sh(fleet.path, "config", "status.showUntrackedFiles", "no")
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    wt = add_worktree(fleet, "a", "feat/a")
    (wt / "untracked_work.py").write_text("x = 1")
    item = fleet.survey()[("worktree", ".claude/worktrees/a")]
    assert item.group == "review"
    assert "1 uncommitted change(s)" in item.reason


def test_a_platform_that_cannot_list_working_directories_holds_every_worktree(
    fleet, hy, monkeypatch
):
    monkeypatch.setattr(hy, "busy_paths", lambda: None)
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    add_worktree(fleet, "a", "feat/a")
    item = fleet.survey()[("worktree", ".claude/worktrees/a")]
    assert "cannot tell whether a process is using it" in item.reason


def test_apply_checks_a_worktree_again_just_before_removing_it(fleet, hy, monkeypatch, tmp_path):
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    wt = add_worktree(fleet, "a", "feat/a")
    item = next(i for i in fleet.survey().values() if i.kind == "worktree")
    monkeypatch.setattr(hy, "busy_paths", lambda: [str(wt)])  # a session arrives
    repo = hy.Repo("repo", f"{ME}/repo", str(fleet.path))
    with pytest.raises(RuntimeError, match="a live process is using it"):
        hy.execute(repo, item)
    assert wt.exists()


def test_an_open_pr_outranks_a_newer_closed_one_on_the_same_branch(hy, monkeypatch):
    listed = [
        {"number": 9, "state": "CLOSED", "headRefName": "b", "isCrossRepository": False},
        {"number": 4, "state": "OPEN", "headRefName": "b", "isCrossRepository": False},
        {"number": 3, "state": "MERGED", "headRefName": "c", "isCrossRepository": False},
        {"number": 7, "state": "MERGED", "headRefName": "c", "isCrossRepository": False},
        {"number": 8, "state": "OPEN", "headRefName": "d", "isCrossRepository": True},
    ]
    for pull, base in zip(listed, ("main", "develop", "develop", "main", "next"), strict=True):
        pull["baseRefName"], pull["headRefOid"] = base, str(pull["number"]) * 40
    monkeypatch.setattr(hy, "run", lambda cmd: json.dumps(listed))
    prs = hy.fetch_prs("o/r")
    assert (prs["b"]["number"], prs["c"]["number"]) == (4, 7)
    assert "d" not in prs
    assert prs.based == {"main": 9, "develop": 4, "next": 8}  # a fork's too
    assert prs.merges == {"b": 0, "c": 2}
    assert prs.heads == {n * 40 for n in "937"}  # an open one's author can still replace it


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        (".venv/", True),
        ("pkg/__pycache__/", True),
        ("paper/main.aux", True),
        (".bibcache.json", True),
        ("mutants/", True),
        (".astro/", True),
        ("test-results/", True),
        ("playwright-report/", True),
        (".lighthouseci/", True),
        # A chrome-launcher profile needs the worktree to look inside: see the test below.
        ("lighthouse.80415069/", False),
        # husky ignores its own files, so git lists each one rather than the directory.
        (".husky/_/h", True),
        (".husky/_/pre-commit", True),
        (".husky/_", True),
        (".husky/_x", False),
        (".husky/pre-commit", False),
        ("a/.husky/_/h", False),
        ("notes/_/", False),
        # Root only: deeper, the name may be a person's folder.
        ("docs/test-results/", False),
        ("docs/test-results/notes.md", False),
        ("site-src/.astro/", False),
        ("COMMITS.md", False),
        (".env", False),
        (".superpowers/", False),
        (".claude/worktrees/", False),
    ],
)
def test_only_build_output_counts_as_regenerable(hy, path, expected):
    assert hy.regenerable(path) is expected


@pytest.mark.parametrize(
    ("entry", "folder", "profile", "expected"),
    [
        ("lighthouse.80415069/", "lighthouse.80415069", True, True),
        # Under WSL, git quotes the Windows temp path chrome-launcher meant as one folder name.
        (
            '"C:\\\\Users\\\\aj\\\\AppData\\\\Local\\\\lighthouse.80415069/"',
            "C:\\Users\\aj\\AppData\\Local\\lighthouse.80415069",
            True,
            True,
        ),
        ("lighthouse.20261018/", "lighthouse.20261018", False, False),  # dated reports folder
        ("lighthouse.202610181/", "lighthouse.202610181", True, False),
        ("lighthouse.2024/", "lighthouse.2024", True, False),
        ("docs/lighthouse.80415069/", "docs/lighthouse.80415069", True, False),
        ('"my thesis\\\\lighthouse.80415069/"', "my thesis\\lighthouse.80415069", True, False),
    ],
)
def test_a_lighthouse_profile_is_build_output_only_when_chrome_made_it(
    hy, tmp_path, entry, folder, profile, expected
):
    (tmp_path / folder).mkdir(parents=True)
    if profile:
        (tmp_path / folder / "Local State").write_text("{}")
    assert hy.regenerable(entry, str(tmp_path)) is expected
    assert hy.regenerable(entry) is False  # without the worktree there is nothing to check


@pytest.mark.parametrize(
    "body, said",
    [
        (None, "not found"),
        ("workspace_root = [", "not valid TOML"),
        ('workspace_root = "~/w"\n', "has no github_user"),
    ],
)
def test_bad_config_points_at_setup(hy, monkeypatch, tmp_path, body, said):
    path = tmp_path / "techne.toml"
    if body is not None:
        path.write_text(body)
    monkeypatch.setattr(hy, "TECHNE_TOML", path)
    with pytest.raises(SystemExit) as exc:
        hy.load_sisters([])
    assert said in str(exc.value) and "/techne:setup" in str(exc.value)


GOOD = (
    'workspace_root = "~/w x"\ngithub_user = "u"\n\n'
    '[[sisters]]\nname = "a"\n\n[[sisters]]\nname = "b"\nkind = "team"\n\n'
    '[[sisters]]\nname = "c"\nstatus = "retired"\n'
)


def run_env(tmp_path, body, script=HYGIENE_SCRIPT):
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True, exist_ok=True)
    if body is not None:
        (home / ".claude" / "techne.toml").write_text(body)
    return subprocess.run(
        [sys.executable, str(script), "--env"],
        env={"HOME": str(home), "PATH": str(tmp_path)},
        capture_output=True,
        text=True,
    )


def test_env_prints_the_audit_preamble_variables(tmp_path):
    """WORKSPACE comes out expanded: a quoted '~/...' would never expand in the shell."""
    proc = run_env(tmp_path, GOOD)
    assert proc.returncode == 0, proc.stderr
    ws = tmp_path / "home" / "w x"
    assert proc.stdout.splitlines() == [
        "SISTERS='a b'",
        "TEAM_SISTERS=b",
        f"WORKSPACE='{ws}'",
        "GITHUB_USER=u",
        f"sister_path() {{ case $1 in a) printf '%s\\n' '{ws}/a' ;;"
        f" b) printf '%s\\n' '{ws}/b' ;; *) return 1 ;; esac; }}",
        "sister_slug() { case $1 in a) printf '%s\\n' u/a ;; b) printf '%s\\n' u/b ;;"
        " *) return 1 ;; esac; }",
    ]


def test_a_team_kind_counts_in_any_case(tmp_path):
    """The same rule repo_kind.py applies, so the two readers agree on one roster entry."""
    proc = run_env(tmp_path, GOOD.replace('kind = "team"', 'kind = " Team "'))
    assert proc.returncode == 0, proc.stderr
    assert "TEAM_SISTERS=b" in proc.stdout.splitlines()


@pytest.mark.parametrize(
    "body, said",
    [
        (None, "not found"),
        ("workspace_root = [", "not valid TOML"),
        ('workspace_root = "~/w"\ngithub_user = "u"\n[[sisters]]\nx = 1\n', "no name"),
        ('workspace_root = "~/w"\ngithub_user = "u"\nsisters = "a"\n', "list of tables"),
        (
            'workspace_root = "~nosuchuser-techne/w"\ngithub_user = "u"\n[[sisters]]\nname = "a"\n',
            "names no home folder",
        ),
        ('workspace_root = 5\ngithub_user = "u"\n[[sisters]]\nname = "a"\n', "must be a path"),
        (
            'workspace_root = "/w"\ngithub_user = ["u"]\n[[sisters]]\nname = "a"\n',
            "must be a login",
        ),
        (
            'workspace_root = "~/w"\ngithub_user = "u"\n[[sisters]]\nname = "a"\nstatus = "off"\n',
            "no active",
        ),
    ],
)
def test_env_failures_are_one_line_with_the_setup_pointer(tmp_path, body, said):
    proc = run_env(tmp_path, body)
    assert proc.returncode == 1 and proc.stdout == ""
    assert "Traceback" not in proc.stderr
    assert said in proc.stderr and "/techne:setup" in proc.stderr


def test_a_sisters_entry_without_a_name_is_a_message_not_a_traceback(hy, monkeypatch, tmp_path):
    path = tmp_path / "techne.toml"
    path.write_text('workspace_root = "w"\ngithub_user = "u"\n[[sisters]]\nx = 1\n')
    monkeypatch.setattr(hy, "TECHNE_TOML", path)
    with pytest.raises(SystemExit) as exc:
        hy.load_sisters([])
    assert "no name" in str(exc.value)


def test_hygiene_leaves_no_bytecode_in_the_plugin(tmp_path):
    plugin = tmp_path / "techne"
    shutil.copytree(
        ROOT / "plugins" / "techne",
        plugin,
        ignore=shutil.ignore_patterns("__pycache__", "evals", "eval-fixtures"),
    )
    proc = run_env(tmp_path, GOOD, plugin / "skills" / "sisters" / "scripts" / "hygiene.py")
    assert proc.returncode == 0, proc.stderr
    assert not list(plugin.rglob("__pycache__"))


# ------------------------------------------------------------------ pdf --

DOCUMENT = "\\documentclass{article}\n\\begin{document}x\\end{document}\n"


def test_a_pdf_beside_its_document_is_build_output_and_nothing_else_is(hy, tmp_path):
    (tmp_path / "paper").mkdir()
    (tmp_path / "paper" / "main.tex").write_text(DOCUMENT)
    (tmp_path / "paper" / "fig.tex").write_text("\\begin{tikzpicture}\\end{tikzpicture}\n")
    root = str(tmp_path)
    assert hy.regenerable("paper/main.pdf", root) is True
    assert hy.regenerable("paper/fig.pdf", root) is False  # a fragment, not a document
    assert hy.regenerable("paper/other.pdf", root) is False  # no other.tex
    assert hy.regenerable("main.pdf", root) is False  # main.tex is in paper/, not here
    assert hy.regenerable("paper/main.pdf") is False  # no root, no evidence
    assert hy.regenerable("paper/main.docx", root) is False


def write_and_commit(path: Path, name: str, text: str) -> None:
    (path / name).write_text(text)
    sh(path, "add", name)
    sh(path, "commit", "-q", "-m", name)


def test_a_worktree_is_held_by_a_lone_pdf_but_not_by_one_beside_its_document(fleet):
    ignore(fleet, "*.pdf", "*.log")
    for n, name in enumerate(("a", "b", "c"), 1):
        fleet.branch(f"feat/{name}")
        path = add_worktree(fleet, name, f"feat/{name}")
        if name == "a":
            write_and_commit(path, "main.tex", DOCUMENT)
        if name == "c":
            write_and_commit(path, "fig.tex", "\\draw (0,0);\n")
        (path / ("fig.pdf" if name == "c" else "main.pdf")).write_text("pdf")
        if name == "a":
            (path / "main.log").write_text("This is pdfTeX")
        fleet.prs[f"feat/{name}"] = pr(n, "MERGED", sh(path, "rev-parse", "HEAD"))
    items = fleet.survey()
    assert items[("worktree", ".claude/worktrees/a")].group == "remove"
    for name in ("b", "c"):
        held = items[("worktree", f".claude/worktrees/{name}")]
        assert "ignored files that are not build output" in held.reason


# --------------------------------------------------------------- issues --


def issue_payload(*issues: dict) -> dict:
    return {"data": {"repository": {"issues": {"nodes": list(issues)}}}}


def closer(
    num: int = 5,
    merged: str | None = "2026-10-09T10:00:00Z",
    repo: str = "o/r",
    author: str = ME,
) -> dict:
    """One node of closedByPullRequestsReferences, as GitHub returns it after the merge."""
    return {
        "number": num,
        "merged": bool(merged),
        "mergedAt": merged,
        "baseRefName": "main",
        "author": {"login": author},
        "baseRepository": {"nameWithOwner": repo},
    }


def issue(
    number: int, *closers: dict, comment: str | None = None, reopened: str | None = None
) -> dict:
    return {
        "number": number,
        "comments": {"nodes": [{"createdAt": comment}] if comment else []},
        "reopened": {"nodes": [{"createdAt": reopened}] if reopened else []},
        "closedByPullRequestsReferences": {"nodes": list(closers)},
    }


NOW = "2026-10-18T00:00:00Z"


def stale(hy, payload: dict, slug: str = "o/r") -> list:
    return hy.stale_issues(payload, slug, hy.parse_time(NOW), ME)


def test_an_open_issue_a_day_after_its_closing_pr_merged_is_reported(hy):
    (item,) = stale(hy, issue_payload(issue(118, closer(114))))
    assert (item.kind, item.name, item.group) == ("issue", "#118", "review")
    assert item.reason == "PR #114 merged 2026-10-09; close it, or comment what is left"


@pytest.mark.parametrize(
    "bad",
    [
        issue(7),  # only mentioned: GitHub lists no closing PR
        issue(7, closer(merged="2026-10-17T12:00:00Z")),  # merged 12 h ago
        issue(7, closer(), comment="2026-10-10T00:00:00Z"),  # someone commented since
        issue(7, closer(), reopened="2026-10-12T00:00:00Z"),  # someone reopened it since
        issue(7, closer(merged=None)),  # the PR never merged
        issue(7, closer(repo="other/r")),
        issue(7, closer(author="someone-else")),
    ],
    ids=["mention-only", "too-recent", "commented", "reopened", "unmerged", "other-repo", "others"],
)
def test_issues_that_need_no_nudge_are_not_reported(hy, bad):
    assert stale(hy, issue_payload(bad)) == []


def test_activity_before_the_merge_does_not_silence_the_issue(hy):
    both = issue(7, closer(), comment="2026-10-08T00:00:00Z", reopened="2026-10-08T12:00:00Z")
    assert len(stale(hy, issue_payload(both))) == 1


def test_the_newest_merge_decides_when_several_prs_close_an_issue(hy):
    several = issue(
        7,
        closer(5, "2026-10-01T00:00:00Z"),
        closer(6, "2026-10-09T00:00:00Z"),
        comment="2026-10-05T00:00:00Z",
    )
    (item,) = stale(hy, issue_payload(several))
    assert "PR #6" in item.reason


def test_the_slug_compares_without_regard_to_case(hy):
    assert len(stale(hy, issue_payload(issue(7, closer(repo="O/R"))))) == 1


def test_issues_reach_the_survey_and_a_graphql_failure_does_not_stop_it(fleet, hy, monkeypatch):
    payload = issue_payload(issue(7, closer(repo=f"{ME}/repo", merged="2026-01-01T00:00:00Z")))
    monkeypatch.setattr(hy, "fetch_issue_links", lambda slug: payload)
    assert fleet.survey()[("issue", "#7")].group == "review"

    def boom(slug):
        raise RuntimeError("graphql down")

    fleet.branch("feat/a")
    monkeypatch.setattr(hy, "fetch_issue_links", boom)
    survey = fleet.survey()
    assert ("issue", "#7") not in survey
    assert ("local-branch", "feat/a") in survey


def test_the_issue_query_asks_for_what_the_parser_reads(hy):
    for field in ("closedByPullRequestsReferences(includeClosedPrs: true", "REOPENED_EVENT"):
        assert field in hy.ISSUE_QUERY
    assert "willCloseTarget" not in hy.ISSUE_QUERY


# ---------------------------------------------------------- landed PRs --


def land(fleet, name: str, *files: str) -> str:
    """Branch `name` on origin; returns its tip."""
    tip = fleet.branch(name, *files)
    sh(fleet.path, "push", "-q", "origin", name)
    return tip


def test_an_open_pr_whose_changes_main_already_has_is_reported(fleet):
    fleet.prs["feat/x"] = pr(3, "OPEN", land(fleet, "feat/x", "x1"))
    assert ("pr", "#3") not in fleet.survey()  # not in main yet
    commit(fleet.path, "x1")  # the same change reaches main as a different commit
    sh(fleet.path, "push", "-q", "origin", "main")
    item = fleet.survey()[("pr", "#3")]
    assert item.group == "review"
    assert "already in main" in item.reason


def test_a_pr_with_a_change_main_lacks_is_not_reported(fleet):
    fleet.prs["feat/x"] = pr(3, "OPEN", land(fleet, "feat/x", "x1", "x2"))
    commit(fleet.path, "x1")  # main has half of it
    sh(fleet.path, "push", "-q", "origin", "main")
    assert ("pr", "#3") not in fleet.survey()


def test_a_merged_pr_is_never_reported_as_landed(fleet):
    fleet.prs["feat/x"] = pr(3, "MERGED", land(fleet, "feat/x", "x1"))
    commit(fleet.path, "x1")
    sh(fleet.path, "push", "-q", "origin", "main")
    assert ("pr", "#3") not in fleet.survey()


def test_the_landed_check_is_skipped_on_a_git_without_merge_tree_write(fleet, hy, monkeypatch):
    fleet.prs["feat/x"] = pr(3, "OPEN", land(fleet, "feat/x", "x1"))
    commit(fleet.path, "x1")
    sh(fleet.path, "push", "-q", "origin", "main")
    monkeypatch.setattr(hy, "git_version", lambda: (2, 37))
    assert ("pr", "#3") not in fleet.survey()


# ----------------------------------------------------------------- auto --


@pytest.fixture
def auto(fleet, hy, monkeypatch, tmp_path):
    cache = tmp_path / "cache"
    monkeypatch.setenv("XDG_CACHE_HOME", str(cache))
    monkeypatch.setattr(hy.shutil, "which", lambda name: f"/usr/bin/{name}")

    class Auto:
        cache = tmp_path / "cache" / "techne"

        def __call__(self, interval: int = 0, paths: list[str] | None = None) -> str:
            return hy.run_auto(paths or [], [], interval)

    return Auto()


def test_auto_removes_a_finished_worktree_and_branch_and_holds_a_dirty_one(fleet, auto):
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    fleet.prs["feat/b"] = pr(2, "MERGED", fleet.branch("feat/b", "b1"))
    a, b = add_worktree(fleet, "a", "feat/a"), add_worktree(fleet, "b", "feat/b")
    (b / "b1").write_text("edited")
    text = auto()
    assert not a.exists()
    assert "feat/a" not in local_branches(fleet.path)
    assert b.exists()
    assert "feat/b" in local_branches(fleet.path)
    assert "Removed (1):" in text
    assert "- repo: worktree `.claude/worktrees/a`: PR #1 merged" in text
    assert "Held after merge (1):" in text
    assert "worktree `.claude/worktrees/b`" in text
    assert "1 uncommitted change(s)" in text


def test_auto_lists_what_a_merge_left_behind_that_will_not_clear(fleet, auto):
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    sh(fleet.path, "checkout", "-q", "feat/a")
    commit(fleet.path, "later")
    sh(fleet.path, "checkout", "-q", "main")
    fleet.prs["feat/c"] = pr(3, "CLOSED", fleet.branch("feat/c", "c1"))
    fleet.branch("feat/wip", "w1")  # no PR: not a merge leftover
    fleet.branch("feat/fresh")  # no PR, already in main, a session's uncommitted work in it
    fresh = add_worktree(fleet, "fresh", "feat/fresh")
    (fresh / "draft.md").write_text("in progress")
    text = auto()
    assert "Held after merge (1):" in text
    assert "local-branch `feat/a`: 1 commit(s) added after PR #1 merged" in text
    assert "Closed without merging (1):" in text
    assert "local-branch `feat/c`" in text
    assert "feat/wip" not in text
    assert "fresh" not in text
    assert fresh.exists()


def test_auto_reports_issues_and_landed_prs_without_acting_on_them(fleet, auto, hy, monkeypatch):
    payload = issue_payload(issue(7, closer(5, "2026-01-01T00:00:00Z", repo=f"{ME}/repo")))
    monkeypatch.setattr(hy, "fetch_issue_links", lambda slug: payload)
    fleet.prs["feat/x"] = pr(3, "OPEN", land(fleet, "feat/x", "x1"))
    commit(fleet.path, "x1")
    sh(fleet.path, "push", "-q", "origin", "main")
    text = auto()
    assert "issue `#7`: PR #5 merged 2026-01-01" in text
    assert "pr `#3`" in text
    assert "feat/x" in local_branches(fleet.path)
    assert "Removed" not in text


def test_auto_leaves_out_holds_that_clear_by_themselves(fleet, auto, hy, monkeypatch):
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    path = add_worktree(fleet, "a", "feat/a")
    monkeypatch.setattr(hy, "busy_paths", lambda: [str(path)])  # a session inside
    assert auto() == ""
    monkeypatch.setattr(hy, "busy_paths", lambda: [])
    monkeypatch.setattr(hy, "IDLE_SECONDS", 3600)  # recently active
    assert auto() == ""
    monkeypatch.setattr(hy, "busy_paths", lambda: None)  # cannot tell
    monkeypatch.setattr(hy, "IDLE_SECONDS", 0)
    assert auto() == ""
    monkeypatch.setattr(hy, "busy_paths", lambda: [])  # nothing transient: it goes
    assert "Removed (1):" in auto()
    assert not path.exists()


def test_a_lasting_hold_is_reported_even_while_a_session_is_in_the_worktree(
    fleet, auto, hy, monkeypatch
):
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    path = add_worktree(fleet, "a", "feat/a")
    (path / "a1").write_text("edited")
    monkeypatch.setattr(hy, "busy_paths", lambda: [str(path)])
    text = auto()
    assert "Held after merge (1):" in text
    assert "1 uncommitted change(s)" in text


def test_auto_never_removes_what_merely_sits_inside_main(fleet, auto):
    """A fresh `worktree add -b x origin/main` has no PR and is inside main; it is not finished."""
    sh(fleet.path, "branch", "fresh", "main")
    fresh = add_worktree(fleet, "fresh", "fresh")
    detached = fleet.path / ".claude" / "worktrees" / "det"
    sh(fleet.path, "worktree", "add", "-q", "--detach", str(detached), "main")
    items = fleet.survey()
    assert items[("worktree", ".claude/worktrees/fresh")].group == "remove"  # for --apply
    assert items[("worktree", ".claude/worktrees/det")].group == "remove"
    fleet.branch("old-no-pr")
    assert auto() == ""
    assert fresh.exists()
    assert detached.exists()
    assert {"fresh", "old-no-pr"} <= local_branches(fleet.path)


def test_a_worktree_missing_from_disk_is_listed_by_auto(fleet, auto):
    fleet.branch("x")
    path = add_worktree(fleet, "gone", "x")
    shutil.rmtree(path)
    assert "1 worktree record(s), `.claude/worktrees/gone`: directory is gone" in auto()
    assert ".claude/worktrees/gone" in sh(fleet.path, "worktree", "list")


def test_auto_prints_nothing_when_there_is_nothing_to_say(fleet, auto):
    fleet.prs["feat/open"] = pr(9, "OPEN", fleet.branch("feat/open", "o1"))
    assert auto() == ""


def test_auto_skips_quietly_while_another_run_holds_the_lock(fleet, auto):
    import fcntl

    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    path = add_worktree(fleet, "a", "feat/a")
    auto.cache.mkdir(parents=True)
    with open(auto.cache / "hygiene-auto.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        assert auto() == ""
        assert path.exists()
    assert "Removed (1):" in auto()  # the lock was the only thing in the way
    assert not path.exists()


def test_auto_runs_at_most_once_per_interval(fleet, auto):
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    first = add_worktree(fleet, "a", "feat/a")
    assert "Removed (1):" in auto(1800)
    fleet.prs["feat/b"] = pr(2, "MERGED", fleet.branch("feat/b", "b1"))
    second = add_worktree(fleet, "b", "feat/b")
    assert auto(1800) == ""
    assert second.exists()
    old = time.time() - 3600
    os.utime(auto.cache / "hygiene-auto.stamp", (old, old))
    assert "Removed (1):" in auto(1800)
    assert not first.exists()
    assert not second.exists()


def test_one_broken_repo_does_not_stop_the_others(fleet, auto, hy, monkeypatch, tmp_path):
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    path = add_worktree(fleet, "a", "feat/a")
    targets = [
        ("gone", f"{ME}/gone", str(tmp_path / "nowhere")),
        ("repo", f"{ME}/repo", str(fleet.path)),
    ]
    monkeypatch.setattr(hy, "load_sisters", lambda names: (targets, ME))
    assert "Removed (1):" in auto()
    assert not path.exists()


def test_a_worktree_a_session_entered_after_the_survey_is_kept(fleet, auto, hy, monkeypatch):
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    path = add_worktree(fleet, "a", "feat/a")
    real = hy.execute

    def late(repo, item):
        (path / "scratch").write_text("work")
        return real(repo, item)

    monkeypatch.setattr(hy, "execute", late)
    assert "Removed" not in auto()
    assert path.exists()


# --------------------------------------------------------------- --path --


def make_repo(tmp_path: Path, name: str, url: str) -> Path:
    repo = tmp_path / name
    repo.mkdir()
    sh(repo, "init", "-q", "-b", "main")
    commit(repo, "base")
    sh(repo, "remote", "add", "origin", url)
    return repo


def test_a_path_resolves_to_its_repos_main_worktree_when_the_owner_is_mine(hy, fleet, tmp_path):
    mine = make_repo(tmp_path, "mine", f"git@github.com:{ME}/mine.git")
    sh(mine, "worktree", "add", "-q", str(mine / "wt"), "-b", "feat")
    found = hy.repo_for_path(str(mine / "wt"), ME, {})
    assert found == ("mine", f"{ME}/mine", str(mine.resolve()))
    assert hy.repo_for_path(str(mine), ME, {}) == found


def test_a_path_in_someone_elses_repo_counts_only_when_it_is_in_the_roster(hy, fleet, tmp_path):
    theirs = make_repo(tmp_path, "theirs", "https://github.com/other/theirs")
    assert hy.repo_for_path(str(theirs), ME, {}) is None
    found = hy.repo_for_path(str(theirs), ME, {str(theirs.resolve()): "theirs"})
    assert found == ("theirs", "other/theirs", str(theirs.resolve()))


def test_a_path_whose_origin_is_an_ssh_alias_for_github_counts(hy, fleet, tmp_path, fp):
    fp.allow_unregistered(True)
    fp.register(["ssh", "-G", "--", "github-work"], stdout="hostname github.com\n")
    work = make_repo(tmp_path, "work", f"git@github-work:{ME}/work.git")
    assert hy.repo_for_path(str(work), ME, {}) == ("work", f"{ME}/work", str(work.resolve()))


def test_an_exported_git_dir_does_not_redirect_a_path_to_another_repo(
    hy, fleet, tmp_path, monkeypatch
):
    mine = make_repo(tmp_path, "mine", f"git@github.com:{ME}/mine.git")
    other = make_repo(tmp_path, "other", f"git@github.com:{ME}/other.git")
    monkeypatch.setenv("GIT_DIR", str(other / ".git"))
    assert hy.repo_for_path(str(mine), ME, {}) == ("mine", f"{ME}/mine", str(mine.resolve()))


def test_paths_that_are_not_a_github_repo_are_skipped_silently(hy, fleet, tmp_path):
    plain = tmp_path / "plain"
    plain.mkdir()
    local = make_repo(tmp_path, "local", "/srv/git/local.git")
    assert hy.repo_for_path(str(plain), ME, {}) is None
    assert hy.repo_for_path(str(tmp_path / "missing"), ME, {}) is None
    assert hy.repo_for_path(str(local), ME, {}) is None


def test_auto_cleans_a_path_repo_that_is_not_in_the_roster(fleet, auto, hy, monkeypatch):
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    path = add_worktree(fleet, "a", "feat/a")
    monkeypatch.setattr(hy, "load_sisters", lambda names: ([], ME))
    monkeypatch.setattr(hy, "repo_for_path", lambda *a: ("repo", f"{ME}/repo", str(fleet.path)))
    assert "Removed (1):" in auto(paths=[str(fleet.path)])
    assert not path.exists()


# ----------------------------------------------------------------- hook --


def hook_args(**kw) -> SimpleNamespace:
    return SimpleNamespace(**{"path": [], "repo": [], "min_interval": 0, "hook": True} | kw)


REPORT = "Held after merge (1):\n- repo: worktree `w`: PR #1 merged; locked"


def test_hook_prints_the_session_start_shape_and_adds_the_sessions_cwd(hy, monkeypatch, capsys):
    seen = {}

    def fake(paths, names, interval):
        seen["paths"] = paths
        return REPORT

    monkeypatch.setattr(hy, "run_auto", fake)
    monkeypatch.setattr(hy.sys, "stdin", io.StringIO('{"cwd": "/work/repo", "source": "startup"}'))
    assert hy.auto_main(hook_args(path=["/extra"])) == 0
    assert seen["paths"] == ["/extra", "/work/repo"]
    out = json.loads(capsys.readouterr().out)
    assert out["systemMessage"] == REPORT
    context = out["hookSpecificOutput"]
    assert context["hookEventName"] == "SessionStart"
    assert context["additionalContext"].startswith(REPORT)
    note = context["additionalContext"]
    assert "Investigate each held item" in note
    assert "Report what you find to the user" in note
    assert "say why it stays" not in note  # Claude must not be told to remove things unasked


def test_the_hook_note_is_added_only_when_something_is_held(hy):
    removed_only = "Removed (1):\n- repo: worktree `w`: PR #1 merged"
    out = json.loads(hy.hook_output(removed_only))
    assert out["hookSpecificOutput"]["additionalContext"] == removed_only
    for heading in ("Held after merge (1):\n- x", "Closed without merging (1):\n- x"):
        out = json.loads(hy.hook_output(heading))
        assert hy.HOOK_NOTE in out["hookSpecificOutput"]["additionalContext"]


def test_hook_prints_nothing_without_a_report_and_survives_bad_stdin(hy, monkeypatch, capsys):
    monkeypatch.setattr(hy, "run_auto", lambda paths, names, interval: "")
    monkeypatch.setattr(hy.sys, "stdin", io.StringIO("not json"))
    assert hy.auto_main(hook_args()) == 0
    assert capsys.readouterr().out == ""


def test_a_failing_run_never_reaches_the_hook(hy, monkeypatch, capsys):
    def boom(paths, names, interval):
        raise SystemExit("techne.toml not found")

    monkeypatch.setattr(hy, "run_auto", boom)
    monkeypatch.setattr(hy.sys, "stdin", io.StringIO("{}"))
    assert hy.auto_main(hook_args()) == 0
    captured = capsys.readouterr()
    assert (captured.out, captured.err) == ("", "")


def test_plain_auto_prints_the_report_as_text(hy, monkeypatch, capsys):
    monkeypatch.setattr(hy, "run_auto", lambda paths, names, interval: REPORT)
    assert hy.auto_main(hook_args(hook=False)) == 0
    assert capsys.readouterr().out == REPORT + "\n"


@pytest.mark.parametrize("flags", [["--auto"], ["--auto", "--hook"]])
def test_auto_without_gh_exits_zero_and_says_nothing(tmp_path, flags):
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    (home / ".claude" / "techne.toml").write_text(GOOD)
    proc = subprocess.run(
        [sys.executable, str(HYGIENE_SCRIPT), *flags, "--min-interval", "0"],
        env={"HOME": str(home), "PATH": str(tmp_path / "empty"), "XDG_CACHE_HOME": str(tmp_path)},
        input="{}",
        capture_output=True,
        text=True,
    )
    assert (proc.returncode, proc.stdout, proc.stderr) == (0, "", "")


def test_auto_on_a_python_too_old_for_tomllib_exits_zero_and_says_nothing():
    def run(flag: str):
        code = (
            "import sys, runpy\n"
            "sys.version_info = (3, 9, 0)\n"
            f"sys.argv = [{str(HYGIENE_SCRIPT)!r}, {flag!r}]\n"
            f"runpy.run_path({str(HYGIENE_SCRIPT)!r}, run_name='__main__')\n"
        )
        return subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)

    quiet = run("--auto")
    assert (quiet.returncode, quiet.stdout, quiet.stderr) == (0, "", "")
    told = run("--env")  # a person at a terminal still gets the fix
    assert told.returncode != 0
    assert "older than 3.11" in told.stderr


# ------------------------------------------------- unattended safety --


def age(path: Path, seconds: float = 86400) -> None:
    old = time.time() - seconds
    os.utime(path, (old, old))


def test_a_process_with_a_file_open_inside_a_worktree_makes_it_busy(fleet, hy):
    fleet.branch("feat/a")
    path = add_worktree(fleet, "a", "feat/a")
    (path / "logs").mkdir()
    with open(path / "logs" / "run.log", "w"):  # cwd elsewhere; an fd is all that ties it
        held = hy.process_paths()
    assert any(p.startswith(str(path)) for p in held)
    assert str(path) not in " ".join(hy.process_paths())  # closed again


def test_an_open_file_blocks_the_removal_although_the_cwd_is_elsewhere(fleet, hy, monkeypatch):
    ignore(fleet, "logs/")
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    path = add_worktree(fleet, "a", "feat/a")
    (path / "logs").mkdir()
    monkeypatch.setattr(hy, "busy_paths", hy.process_paths)
    with open(path / "logs" / "run.log", "w"):
        item = fleet.survey()[("worktree", ".claude/worktrees/a")]
    assert item.group == "review"
    assert "a live process is using it" in item.reason


def make_idle(path: Path) -> None:
    gitdir = Path(sh(path, "rev-parse", "--absolute-git-dir"))
    for name in ("HEAD", "index"):
        age(gitdir / name)


def test_a_recent_write_to_an_ignored_file_counts_as_activity(fleet, hy, monkeypatch):
    ignore(fleet, "logs/")
    monkeypatch.setattr(hy, "IDLE_SECONDS", 3600)
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    path = add_worktree(fleet, "a", "feat/a")
    (path / "logs").mkdir()
    log = path / "logs" / "dev-latest.log"
    log.write_text(DEV_LOG)
    make_idle(path)
    age(path / "logs")
    age(log)
    assert fleet.survey()[("worktree", ".claude/worktrees/a")].group == "remove"
    log.write_text(DEV_LOG + "still writing")  # a process appends from elsewhere
    item = fleet.survey()[("worktree", ".claude/worktrees/a")]
    assert item.group == "review"
    assert "active 0 min ago" in item.reason


def test_a_capped_activity_walk_cannot_tell_and_holds_the_worktree(fleet, hy, monkeypatch):
    ignore(fleet, "logs/")
    fleet.branch("feat/a")
    path = add_worktree(fleet, "a", "feat/a")
    (path / "logs").mkdir()
    for n in range(3):
        age_file = path / "logs" / f"old{n}.log"
        age_file.write_text("x")
        age(age_file)
    make_idle(path)
    age(path / "logs")
    assert hy.last_activity(str(path), ["logs/"]) is not None
    monkeypatch.setattr(hy, "ACTIVITY_FILE_CAP", 2)
    assert hy.last_activity(str(path), ["logs/"]) is None
    item = fleet.survey()[("worktree", ".claude/worktrees/a")]
    assert item.group == "review"
    assert "to tell whether it was used recently" in item.reason
    assert not hy.transient([item.reason.split("; ", 1)[1]])  # reported, not silently retried


def test_a_large_environment_does_not_hide_a_fresh_log(fleet, hy, monkeypatch):
    """`.venv/` sorts before `logs/`; walking it first used to spend the whole file budget."""
    ignore(fleet, ".venv/", "logs/")
    monkeypatch.setattr(hy, "IDLE_SECONDS", 3600)
    monkeypatch.setattr(hy, "ACTIVITY_FILE_CAP", 50)
    fleet.branch("feat/a")
    path = add_worktree(fleet, "a", "feat/a")
    venv = path / ".venv/lib/python3.14/site-packages"
    record = venv / "m-1.dist-info/RECORD"
    record.parent.mkdir(parents=True)
    (path / ".venv/pyvenv.cfg").write_text("x")
    for n in range(200):
        (venv / f"m{n}.py").write_text("x")
    x = "sha256=" + base64.urlsafe_b64encode(hashlib.sha256(b"x").digest()).decode().rstrip("=")
    rows = "".join(f"m{n}.py,{x},1\n" for n in range(200))
    record.write_text(rows + "m-1.dist-info/RECORD,,\n")
    for p in [*path.joinpath(".venv").rglob("*"), path / ".venv"]:
        age(p)
    (path / "logs").mkdir()
    log = path / "logs" / "dev-latest.log"
    log.write_text(DEV_LOG)
    make_idle(path)
    age(path / "logs")
    age(log)
    assert fleet.survey()[("worktree", ".claude/worktrees/a")].group == "remove"
    log.write_text(DEV_LOG + "still writing")
    item = fleet.survey()[("worktree", ".claude/worktrees/a")]
    assert item.group == "review"
    assert "active 0 min ago" in item.reason


def test_a_branch_taken_by_a_worktree_since_the_survey_is_not_deleted(fleet, hy):
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    (repo,) = hy.survey(hy.load_sisters([])[0], ME)
    (item,) = [i for i in repo.items if i.kind == "local-branch"]
    add_worktree(fleet, "late", "feat/a")
    with pytest.raises(RuntimeError, match="checked out"):
        hy.execute(repo, item)
    assert "feat/a" in local_branches(fleet.path)


def test_every_removal_is_logged_before_it_happens(fleet, auto, hy, monkeypatch):
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    path = add_worktree(fleet, "a", "feat/a")
    seen = {}

    def spy(repo, item):
        seen["log"] = (auto.cache / "hygiene-auto.log").read_text()
        raise RuntimeError("stop before acting")

    monkeypatch.setattr(hy, "execute", spy)
    auto()
    assert path.exists()
    when, repo, kind, name, sha = seen["log"].strip().split("\t")
    assert (repo, kind, name) == ("repo", "worktree", ".claude/worktrees/a")
    assert sha == sh(path, "rev-parse", "HEAD")
    assert when


def test_the_report_names_the_log(fleet, auto):
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    add_worktree(fleet, "a", "feat/a")
    assert f"logged in {auto.cache / 'hygiene-auto.log'}" in auto()


def test_a_crash_in_one_repo_keeps_the_earlier_removals_in_the_report(
    fleet, auto, hy, monkeypatch, tmp_path
):
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    path = add_worktree(fleet, "a", "feat/a")
    real = hy.collect
    targets = [("repo", f"{ME}/repo", str(fleet.path)), ("two", f"{ME}/two", str(tmp_path))]
    monkeypatch.setattr(hy, "load_sisters", lambda names: (targets, ME))

    def collect(name, *a):
        if name == "two":
            raise KeyError("surprise")
        return real(name, *a)

    monkeypatch.setattr(hy, "collect", collect)
    assert "Removed (1):" in auto()
    assert not path.exists()


def spy_runs(hy, monkeypatch) -> list:
    calls = []
    real = subprocess.run

    def spy(cmd, *a, **kw):
        calls.append((cmd, kw))
        return real(cmd, *a, **kw)

    monkeypatch.setattr(hy.subprocess, "run", spy)
    return calls


def repo_git_calls(calls) -> list:
    """git calls under --auto, less batch_ssh's own core.sshCommand lookup."""
    return [
        (c, kw)
        for c, kw in calls
        if c[:1] == ["git"] and kw.get("env") is not None and "core.sshCommand" not in c
    ]


def test_git_runs_with_a_timeout_and_without_prompts_under_auto(fleet, auto, hy, monkeypatch):
    monkeypatch.delenv("GIT_SSH_COMMAND", raising=False)
    monkeypatch.delenv("GIT_SSH", raising=False)
    monkeypatch.setenv("GIT_REPLACE_REF_BASE", "refs/replace/")  # repo-local, harmless here
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    sh(fleet.path, "push", "-q", "origin", "feat/a")
    add_worktree(fleet, "a", "feat/a")
    calls = spy_runs(hy, monkeypatch)
    auto()
    ours = [(c, kw) for c, kw in calls if kw.get("env") is not None]
    assert ours
    # Every call is bounded by the deadline but the delete, which must not stop part-way: it is
    # started only before the deadline, with its own generous cap.
    deletes = [c for c, _ in ours if "worktree" in c and "remove" in c]
    assert deletes
    assert all(kw["timeout"] for c, kw in ours if c not in deletes)
    assert all(kw["timeout"] == hy.DELETE_TIMEOUT for c, kw in ours if c in deletes)
    assert all(kw["env"]["GIT_TERMINAL_PROMPT"] == "0" for _, kw in ours)
    assert not any("GIT_REPLACE_REF_BASE" in kw["env"] for _, kw in ours)
    # Every git call, not only fetch and push: a partial clone fetches objects on demand.
    repo_calls = repo_git_calls(calls)
    assert any("push" in c for c, _ in repo_calls)
    assert all("BatchMode=yes" in kw["env"]["GIT_SSH_COMMAND"] for _, kw in repo_calls)
    calls.clear()
    hy.git(str(fleet.path), "status")  # outside --auto: no timeout, no prompt change
    assert calls[0][1]["timeout"] is None
    assert calls[0][1]["env"] == hy.own_env() | {"LC_ALL": "C"}


@pytest.mark.parametrize("where", ["GIT_SSH_COMMAND", "GIT_SSH", "core.sshCommand"])
def test_auto_keeps_the_users_ssh_command(fleet, auto, hy, monkeypatch, where):
    monkeypatch.delenv("GIT_SSH_COMMAND", raising=False)
    monkeypatch.delenv("GIT_SSH", raising=False)
    if where == "core.sshCommand":
        sh(fleet.path, "config", "core.sshCommand", "ssh -i work")
    else:
        monkeypatch.setenv(where, "ssh -i work")
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    sh(fleet.path, "push", "-q", "origin", "feat/a")
    add_worktree(fleet, "a", "feat/a")
    calls = spy_runs(hy, monkeypatch)
    auto()
    repo_calls = repo_git_calls(calls)
    assert any("push" in c for c, _ in repo_calls)
    expected = "ssh -i work" if where == "GIT_SSH_COMMAND" else None
    assert all(kw["env"].get("GIT_SSH_COMMAND") == expected for _, kw in repo_calls)


def test_auto_stops_at_its_deadline_and_still_releases_the_lock(fleet, auto, hy, monkeypatch):
    import fcntl

    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    path = add_worktree(fleet, "a", "feat/a")
    monkeypatch.setattr(hy, "AUTO_DEADLINE", -1)
    assert auto() == ""
    assert path.exists()
    assert hy._deadline is None
    with open(auto.cache / "hygiene-auto.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)  # free: the run let go


def test_the_lock_is_released_when_a_run_raises(fleet, auto, hy, monkeypatch):
    import fcntl

    def boom(*a):
        raise ValueError("surprise")

    monkeypatch.setattr(hy, "clean_targets", boom)
    with pytest.raises(ValueError):
        auto()
    assert hy._deadline is None
    with open(auto.cache / "hygiene-auto.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)


def test_the_interval_gates_the_roster_but_not_the_sessions_own_repo(fleet, auto, hy, monkeypatch):
    assert auto(1800) == ""  # an empty sweep; the stamp is now fresh
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    a = add_worktree(fleet, "a", "feat/a")
    stamp = auto.cache / "hygiene-auto.stamp"
    old = time.time() - 600
    os.utime(stamp, (old, old))
    assert auto(1800) == ""  # the roster is not swept again
    assert a.exists()
    assert abs(stamp.stat().st_mtime - old) < 1  # and the clock was not restarted
    own = ("repo", f"{ME}/repo", str(fleet.path))
    monkeypatch.setattr(hy, "load_sisters", lambda names: ([], ME))
    monkeypatch.setattr(hy, "repo_for_path", lambda *a: own)
    assert "Removed (1):" in auto(1800, paths=[str(a)])
    assert not a.exists()


def test_only_the_users_open_prs_are_reported_as_landed(fleet):
    fleet.prs["feat/x"] = pr(3, "OPEN", land(fleet, "feat/x", "x1"), author="someone-else")
    commit(fleet.path, "x1")
    sh(fleet.path, "push", "-q", "origin", "main")
    assert ("pr", "#3") not in fleet.survey()


def test_a_transferred_repo_is_known_by_its_current_name(hy, fleet, tmp_path, monkeypatch):
    moved = make_repo(tmp_path, "moved", f"https://github.com/{ME}/ldqis.git")
    monkeypatch.setattr(hy, "canonical_slug", lambda slug: "ldqis/ldqis")
    assert hy.repo_for_path(str(moved), "someone", {}) is None  # owner is not them, not roster
    found = hy.repo_for_path(str(moved), "someone", {}, frozenset({"ldqis/ldqis"}))
    assert found == ("ldqis", "ldqis/ldqis", str(moved.resolve()))


def test_canonical_slug_reads_github_and_falls_back(hy, monkeypatch):
    monkeypatch.setattr(hy, "run", lambda cmd, **kw: '{"nameWithOwner": "ldqis/ldqis"}')
    assert hy.canonical_slug("ajbarea/ldqis") == "ldqis/ldqis"

    def offline(cmd, **kw):
        raise RuntimeError("no network")

    monkeypatch.setattr(hy, "run", offline)
    assert hy.canonical_slug("ajbarea/ldqis") == "ajbarea/ldqis"


@pytest.mark.parametrize("name", ["../x", "..", "a/b"])
def test_a_repo_name_from_the_command_line_must_be_one_folder(hy, monkeypatch, tmp_path, name):
    path = tmp_path / "techne.toml"
    path.write_text('workspace_root = "/w"\ngithub_user = "u"\n[[sisters]]\nname = "a"\n')
    monkeypatch.setattr(hy, "TECHNE_TOML", path)
    with pytest.raises(SystemExit, match="is not a repo folder name"):
        hy.load_sisters([name])


def test_following_the_stale_index_advice_loses_nothing(fleet, hy):
    fleet.branch("feat/moved", "m1", "m2")
    wt = add_worktree(fleet, "moved", "feat/moved")
    advance_branch_elsewhere(fleet, "feat/moved", {"m1": "updated", "IMPL.md": "from HEAD"})
    (wt / "m2").write_text("unstaged edit")
    (wt / "IMPL.md").write_text("local notes")  # untracked, at a path HEAD added
    (wt / "fresh.txt").write_text("staged new file")
    sh(wt, "add", "fresh.txt")

    reason = fleet.survey()[("worktree", ".claude/worktrees/moved")].reason
    assert hy.STALE_INDEX in reason
    tag_match = re.search(r"git stash push -u -m (\S+?)`", reason)
    prev_match = re.search(r"git diff-tree -p -M --binary (\w+) <sha>", reason)
    assert tag_match and prev_match, reason
    tag, prev = tag_match.group(1), prev_match.group(1)
    sh(wt, "stash", "push", "-u", "-m", tag)  # the advised step
    assert sh(wt, "status", "--porcelain") == ""
    sha = next(
        line.split()[0]
        for line in sh(wt, "stash", "list", "--format=%H %gs").splitlines()
        if line.endswith(tag)
    )
    replay = subprocess.run(  # the advised replay
        f"git diff-tree -p -M --binary {prev} {sha} | git apply -3",
        shell=True,
        cwd=wt,
        capture_output=True,
        text=True,
        check=False,
    )
    # A path both the session and the branch added comes back as a conflict holding HEAD's text.
    assert replay.returncode in (0, 1), replay.stderr
    assert (wt / "m1").read_text() == "updated"  # the other checkout's work survives
    assert (wt / "m2").read_text() == "unstaged edit"
    assert (wt / "fresh.txt").read_text() == "staged new file"
    assert "from HEAD" in (wt / "IMPL.md").read_text()
    assert sh(wt, "show", f"{sha}^3:IMPL.md") == "local notes"


TEN = "".join(f"line {i}\n" for i in range(1, 11))


def edit_line(text: str, n: int) -> str:
    return text.replace(f"line {n}\n", f"line {n} edited here\n")


def moved_text_file(fleet, **advance) -> Path:
    """A worktree on feat/moved whose ten-line m1 another checkout then changed on line 1."""
    fleet.branch("feat/moved", "m1")
    wt = add_worktree(fleet, "moved", "feat/moved")
    if "binary" in advance:
        (wt / "m1").write_bytes(b"\0old")
    else:
        (wt / "m1").write_text(TEN)
    sh(wt, "commit", "-qam", "ten lines")
    advance = advance or {"files": {"m1": edit_line(TEN, 1)}}
    advance_branch_elsewhere(fleet, "feat/moved", **advance)
    return wt


@pytest.mark.parametrize("move", ["edit", "mode"])
@pytest.mark.parametrize("stage", [True, False])
def test_a_repaired_worktree_editing_a_moved_file_is_not_flagged(fleet, hy, stage, move):
    wt = moved_text_file(fleet, **({"files": {}, "chmod": ("m1",)} if move == "mode" else {}))
    sh(wt, "reset", "-q", "--hard", "HEAD")  # repaired; the reflog's last move is still old
    (wt / "m1").write_text(edit_line((wt / "m1").read_text(), 9))
    if stage:
        sh(wt, "add", "m1")

    assert hy.STALE_INDEX not in fleet.survey()[("worktree", ".claude/worktrees/moved")].reason


def _repaired(wt):
    sh(wt, "reset", "-q", "--hard", "HEAD")  # repaired; the reflog's last move is still old


ADDED = "".join(f"added {i}\n" for i in range(1, 11))

# After a repair, this session's edit sits next to the move's line, or in a file the move added.
REPAIRED_CELLS = {
    "edit next to the moved line": (lambda wt: edit_line(edit_line(TEN, 1), 2), "m1", {}),
    "edit in a file the move added": (
        lambda wt: ADDED.replace("added 5\n", "added 5 edited\n"),
        "n1",
        {"files": {"m1": edit_line(TEN, 1), "n1": ADDED}},
    ),
}


@pytest.mark.parametrize("stage", [True, False])
@pytest.mark.parametrize("cell", REPAIRED_CELLS)
def test_a_repaired_worktree_editing_near_or_beside_the_move_is_not_flagged(fleet, hy, cell, stage):
    text, name, advance = REPAIRED_CELLS[cell]
    wt = moved_text_file(fleet, **advance)
    _repaired(wt)
    (wt / name).write_text(text(wt))
    if stage:
        sh(wt, "add", name)

    assert hy.STALE_INDEX not in fleet.survey()[("worktree", ".claude/worktrees/moved")].reason


@pytest.mark.parametrize("repaired", [True, False])
def test_line_ending_rules_do_not_make_a_repaired_edit_look_stale(fleet, hy, repaired):
    fleet.branch("feat/moved", "m1")
    wt = add_worktree(fleet, "moved", "feat/moved")
    (wt / ".gitattributes").write_text("m1 text eol=crlf\n")
    (wt / "m1").write_text(TEN)
    sh(wt, "add", ".gitattributes", "m1")
    sh(wt, "commit", "-qm", "ten lines, CRLF in the files")
    advance_branch_elsewhere(fleet, "feat/moved", {"m1": edit_line(TEN, 1)})
    if repaired:
        _repaired(wt)
        assert b"\r\n" in (wt / "m1").read_bytes()
    else:
        sh(wt, "reset", "-q")  # the index matches HEAD; the file is the old one
    (wt / "m1").write_bytes((wt / "m1").read_bytes().replace(b"line 9", b"line 9 edited"))

    reason = fleet.survey()[("worktree", ".claude/worktrees/moved")].reason
    assert (hy.STALE_INDEX in reason) is not repaired, reason


def test_a_moved_path_that_is_not_utf8_is_flagged_not_a_crash(fleet, hy):
    name = os.fsdecode(b"m\xff")
    fleet.branch("feat/moved", "m1")
    wt = add_worktree(fleet, "moved", "feat/moved")
    (wt / name).write_text(TEN)
    sh(wt, "add", name)
    sh(wt, "commit", "-qm", "a name that is not UTF-8")
    advance_branch_elsewhere(fleet, "feat/moved", {name: edit_line(TEN, 1)})
    (wt / name).write_text(edit_line(TEN, 9))  # the old file with this session's edit
    sh(wt, "add", name)

    reason = fleet.survey()[("worktree", ".claude/worktrees/moved")].reason
    assert hy.STALE_INDEX in reason and "1 file(s) still hold" in reason, reason


def _staged_edit(wt):
    (wt / "m1").write_text(edit_line(TEN, 9))
    sh(wt, "add", "m1")


def _unstaged_edit(wt):
    sh(wt, "reset", "-q")  # the index matches HEAD; the file is the old one
    (wt / "m1").write_text(edit_line(TEN, 9))


def _overlap(wt):
    (wt / "m1").write_text(TEN.replace("line 1\n", "line 1 rewritten by this session\n"))
    sh(wt, "add", "m1")


def _both_added(wt):
    (wt / "n1").write_text("this session's own n1")
    sh(wt, "add", "n1")


def _staged_then_replaced(wt):
    _staged_edit(wt)  # only the index holds the session's version; a commit reverts the move
    (wt / "m1").write_text(edit_line(sh(wt, "show", "HEAD:m1") + "\n", 5))  # the file: HEAD's


def _emptied(wt):
    (wt / "m1").write_bytes(b"")  # git cannot merge the binary versions
    sh(wt, "add", "m1")


BINARY = {"files": {}, "binary": {"m1": b"\0new"}}


# Every path the move touched was changed again by this session, so neither commit matches.
STALE_CELLS = {
    "staged edit": (_staged_edit, {}),
    "unstaged edit after unstaging": (_unstaged_edit, {}),
    "edit on the lines the move changed": (_overlap, {}),
    "staged delete": (lambda wt: sh(wt, "rm", "-qf", "m1"), {}),
    "staged delete after the move shrank the file": (
        lambda wt: sh(wt, "rm", "-qf", "m1"),
        {"files": {"m1": "".join(TEN.splitlines(True)[:5])}},
    ),
    "rename": (lambda wt: sh(wt, "mv", "m1", "m9"), {}),
    "both added": (_both_added, {"files": {"n1": "the other checkout's n1"}}),
    "edit under a mode change": (_staged_edit, {"files": {}, "chmod": ("m1",)}),
    "staged edit, file since replaced": (_staged_then_replaced, {}),
    "binary file emptied": (_emptied, BINARY),
    "edit in a file the move deleted": (_staged_edit, {"files": {}, "remove": ("m1",)}),
}


@pytest.mark.parametrize("cell", STALE_CELLS)
def test_stale_index_is_flagged_when_the_session_changed_every_moved_file(fleet, hy, cell):
    act, advance = STALE_CELLS[cell]
    wt = moved_text_file(fleet, **advance)
    act(wt)

    reason = fleet.survey()[("worktree", ".claude/worktrees/moved")].reason
    assert hy.STALE_INDEX in reason and "1 file(s) still hold" in reason, reason


# Every move another checkout can make, by kind: (advance kwargs, the paths it touched).
MOVES = {
    "edit": ({}, ("m1",)),
    "add": ({"files": {"n1": ADDED}}, ("n1",)),
    "delete": ({"files": {}, "remove": ("m1",)}, ("m1",)),
    "rename": ({"files": {"m9": TEN}, "remove": ("m1",)}, ("m1", "m9")),
    "mode": ({"files": {}, "chmod": ("m1",)}, ("m1",)),
    "binary": (BINARY, ("m1",)),
}


def _at_head(wt, path):
    got = subprocess.run(["git", "-C", str(wt), "show", f"HEAD:{path}"], capture_output=True)
    return got.stdout if got.returncode == 0 else None


def _edited(data: bytes) -> bytes:
    text = data.decode(errors="surrogateescape")
    if "line 9\n" in text or "added 5\n" in text:
        text = text.replace("line 9\n", "line 9 edited\n").replace("added 5\n", "added 5 edited\n")
        return text.encode(errors="surrogateescape")
    return data + b"\0this session"


def _edit_on_disk(wt, paths, stage):
    for p in paths:
        f = wt / p
        f.write_bytes(_edited(f.read_bytes()) if f.exists() else b"this session's own file\n")
        if stage:
            sh(wt, "add", "--", p)


def _files_at_head(wt, paths):
    for p in paths:
        data = _at_head(wt, p)
        if data is None:
            (wt / p).unlink(missing_ok=True)
        else:
            (wt / p).write_bytes(data)
            mode = sh(wt, "ls-tree", "HEAD", "--", p).split()[0]
            (wt / p).chmod(0o755 if mode == "100755" else 0o644)


# What the session did after the move, while its index and files stayed on the old commit.
SESSIONS = {
    "untouched": lambda wt, paths: None,
    "unstaged": lambda wt, paths: sh(wt, "reset", "-q"),
    "index old, files at HEAD": _files_at_head,
    "staged edit": lambda wt, paths: _edit_on_disk(wt, paths, True),
    "unstaged edit": lambda wt, paths: (sh(wt, "reset", "-q"), _edit_on_disk(wt, paths, False)),
    "repaired": lambda wt, paths: sh(wt, "reset", "-q", "--hard", "HEAD"),
    "repaired, then an edit away from the move": lambda wt, paths: (
        sh(wt, "reset", "-q", "--hard", "HEAD"),
        _edit_on_disk(wt, [p for p in paths if (wt / p).exists()], False),
    ),
}
# Cells git's content cannot date: a binary file has no lines to compare, and a deleted file
# leaves nothing at HEAD to edit.
UNDATABLE = {("binary", "repaired, then an edit away from the move")}


@pytest.mark.parametrize("session", SESSIONS)
@pytest.mark.parametrize("move", MOVES)
def test_every_move_and_session_is_flagged_until_repaired(fleet, hy, move, session):
    if (move, session) in UNDATABLE:
        pytest.skip("git's content cannot tell this cell apart")
    advance, paths = MOVES[move]
    wt = moved_text_file(fleet, **advance)
    SESSIONS[session](wt, paths)

    reason = fleet.survey()[("worktree", ".claude/worktrees/moved")].reason
    assert (hy.STALE_INDEX in reason) is not session.startswith("repaired"), reason


def test_staged_work_beside_a_stale_path_is_still_counted(fleet, hy):
    wt = moved_text_file(fleet)
    (wt / "g").write_text("this session's new file")
    sh(wt, "add", "g")

    reason = fleet.survey()[("worktree", ".claude/worktrees/moved")].reason
    assert hy.STALE_INDEX in reason and "1 uncommitted change(s)" in reason, reason


def test_an_unstaged_old_version_is_counted_once_as_stale(fleet, hy):
    fleet.branch("feat/moved", "m1", "m2")
    wt = add_worktree(fleet, "moved", "feat/moved")
    advance_branch_elsewhere(fleet, "feat/moved", {"m1": "updated", "m2": "updated"})
    sh(wt, "reset", "-q")  # both old versions now show as unstaged changes

    reason = fleet.survey()[("worktree", ".claude/worktrees/moved")].reason
    assert "2 file(s) still hold" in reason and "uncommitted change(s)" not in reason, reason


NOOP = "reset: moving to HEAD"


@pytest.mark.parametrize(
    "entries, want",
    [
        ([("a" * 40, "commit: x")], "a" * 40),
        ([("b" * 40, NOOP), ("a" * 40, "commit: x")], "a" * 40),  # unstaged after the move
        ([("b" * 40, "reset: moving to HEAD~1"), ("a" * 40, "commit: x")], "b" * 40),
        ([("main", "commit: x")], ""),
        ([("b" * 40, NOOP)], ""),
        ([], ""),
    ],
)
def test_without_a_reflog_file_git_reflog_gives_the_last_move(hy, monkeypatch, entries, want):
    raw = "".join(f"{tip}\0{subject}\n" for tip, subject in entries)
    monkeypatch.setattr(hy, "_git_ok", lambda path, *a: raw)
    assert hy._reflog_tip_from_git("/nowhere") == want


@pytest.mark.parametrize("unstage", [False, True])
def test_a_moved_worktree_without_logs_head_is_read_through_git_reflog(
    fleet, hy, monkeypatch, unstage
):
    wt = moved_text_file(fleet)
    if unstage:
        sh(wt, "reset", "-q")  # writes a no-op entry that names the new commit
    gitdir = Path(sh(wt, "rev-parse", "--absolute-git-dir"))
    raw = subprocess.run(
        ["git", "-C", str(wt), "reflog", "show", "--format=%H%x00%gs", "HEAD"],
        capture_output=True, text=True, check=True,
    ).stdout  # fmt: skip
    (gitdir / "logs" / "HEAD").unlink()  # as under reftable, which keeps no logs/HEAD
    real = hy._git_ok
    monkeypatch.setattr(hy, "_git_ok", lambda path, *a: raw if "reflog" in a else real(path, *a))

    assert hy.STALE_INDEX in fleet.survey()[("worktree", ".claude/worktrees/moved")].reason


@pytest.mark.parametrize(
    "entries, want",
    [
        ([("b" * 40, "checkout: moving from feat to feat"), ("a" * 40, "commit: x")], "a" * 40),
        ([("b" * 40, "branch: Reset to HEAD"), ("a" * 40, "commit: x")], "a" * 40),
        ([("a" * 40, "checkout: moving from x to y"), ("a" * 40, "commit: x")], "a" * 40),
        ([("b" * 40, "checkout: moving from feat to main"), ("a" * 40, "commit: x")], "b" * 40),
        (
            [
                ("b" * 40, "checkout: moving from x to y"),
                ("b" * 40, "reset: moving to HEAD"),
                ("a" * 40, "commit: x"),
            ],
            "a" * 40,
        ),
    ],
)
def test_git_reflog_passes_over_every_move_to_where_head_is(hy, monkeypatch, entries, want):
    # The logs/HEAD reader passes over an entry whose old and new commits match; git reflog
    # shows no old commit, so the same entries are known by their subject or the entry before.
    raw = "".join(f"{tip}\0{subject}\n" for tip, subject in entries)
    monkeypatch.setattr(hy, "_git_ok", lambda path, *a: raw)
    assert hy._reflog_tip_from_git("/nowhere") == want


def _deleted_and_repaired(fleet):
    wt = moved_text_file(fleet, files={}, remove=("m1",))
    sh(wt, "reset", "-q", "--hard", "HEAD")  # repaired: m1 gone, as on the branch
    return wt


@pytest.mark.parametrize(
    "make",
    [
        pytest.param(lambda wt: (wt / "m1").write_text("a note of its own\n"), id="fresh file"),
        pytest.param(lambda wt: ((wt / "m1").mkdir(), (wt / "m1" / "y").write_text("y")), id="dir"),
        pytest.param(
            lambda wt: ((wt / ".gitignore").write_text("m1\n"), (wt / "m1").write_text(TEN)),
            id="ignored rebuild",
        ),
    ],
)
def test_a_name_the_move_deleted_is_not_stale_unless_it_holds_the_old_version(fleet, hy, make):
    wt = _deleted_and_repaired(fleet)
    make(wt)
    reason = fleet.survey()[("worktree", ".claude/worktrees/moved")].reason
    assert hy.STALE_INDEX not in reason and "uncommitted change(s)" in reason, reason


def test_the_deleted_version_back_untracked_is_stale(fleet, hy):
    wt = _deleted_and_repaired(fleet)
    (wt / "m1").write_text(edit_line(TEN, 9))  # the old file, edited: git add -A restores it
    reason = fleet.survey()[("worktree", ".claude/worktrees/moved")].reason
    assert hy.STALE_INDEX in reason and "uncommitted change(s)" not in reason, reason


def test_a_changed_binary_back_where_the_move_deleted_it_is_stale(fleet, hy):
    # Lines mean nothing in a binary file: one that differs counts, as _undated counts one.
    fleet.branch("feat/moved", "m1")
    wt = add_worktree(fleet, "moved", "feat/moved")
    (wt / "m1").write_bytes(b"\0old" + bytes(range(256)) * 4)
    sh(wt, "commit", "-qam", "binary")
    advance_branch_elsewhere(fleet, "feat/moved", files={}, remove=("m1",))
    _repaired(wt)
    (wt / "m1").write_bytes(b"\0new, wholly different")
    reason = fleet.survey()[("worktree", ".claude/worktrees/moved")].reason
    assert hy.STALE_INDEX in reason, reason


def _moved_away(fleet, name: str, old: bytes) -> Path:
    """A worktree on feat/moved holding NAME with OLD, which another checkout then deleted;
    repaired, so NAME is gone, as on the branch."""
    fleet.branch("feat/moved", "m1")
    wt = add_worktree(fleet, "moved", "feat/moved")
    (wt / name).write_bytes(old)
    sh(wt, "add", "-A")
    sh(wt, "commit", "-qm", "add")
    advance_branch_elsewhere(fleet, "feat/moved", files={}, remove=(name,))
    _repaired(wt)
    return wt


def test_a_non_ascii_name_the_move_deleted_back_is_stale(fleet, hy):
    wt = _moved_away(fleet, "café", TEN.encode())
    (wt / "café").write_text(TEN)  # git status quotes it in octal: "caf\303\251"
    reason = fleet.survey()[("worktree", ".claude/worktrees/moved")].reason
    assert hy.STALE_INDEX in reason, reason


@pytest.mark.parametrize(
    ("old", "new"),
    [(b"hello\n", b"world\n"), (b"", b"my own fresh notes\n"), (b"import a\n", b"print(1)\n")],
    ids=["one line for another", "empty for content", "one statement for another"],
)
def test_a_short_fresh_file_where_the_move_deleted_one_is_the_sessions(fleet, hy, old, new):
    wt = _moved_away(fleet, "short.py", old)
    (wt / "short.py").write_bytes(new)
    reason = fleet.survey()[("worktree", ".claude/worktrees/moved")].reason
    assert hy.STALE_INDEX not in reason and "uncommitted change(s)" in reason, reason


def test_a_symlink_to_a_non_utf8_target_does_not_stop_the_survey(fleet, hy):
    fleet.branch("feat/moved", "m1")
    wt = add_worktree(fleet, "moved", "feat/moved")
    os.symlink(b"tgt\xff", os.fsencode(wt / "lnk"))
    sh(wt, "add", "-A")
    sh(wt, "commit", "-qm", "link")
    advance_branch_elsewhere(fleet, "feat/moved", files={}, remove=("lnk",))
    _repaired(wt)
    os.symlink(b"tgt\xff", os.fsencode(wt / "lnk"))  # the deleted link, back as it was
    reason = fleet.survey()[("worktree", ".claude/worktrees/moved")].reason
    assert hy.STALE_INDEX in reason, reason


def test_a_quoted_non_ascii_stale_path_is_counted_once(fleet, hy):
    fleet.branch("feat/moved", "café")
    wt = add_worktree(fleet, "moved", "feat/moved")
    advance_branch_elsewhere(fleet, "feat/moved", {"café": "updated"})
    sh(wt, "reset", "-q")
    reason = fleet.survey()[("worktree", ".claude/worktrees/moved")].reason
    assert "1 file(s) still hold" in reason and "uncommitted change(s)" not in reason, reason


def test_a_quoted_stale_path_is_counted_once(fleet, hy):
    fleet.branch("feat/moved", "a b")
    wt = add_worktree(fleet, "moved", "feat/moved")
    advance_branch_elsewhere(fleet, "feat/moved", {"a b": "updated"})
    sh(wt, "reset", "-q")  # the old version shows as an unstaged change, git-quoted
    reason = fleet.survey()[("worktree", ".claude/worktrees/moved")].reason
    assert "1 file(s) still hold" in reason and "uncommitted change(s)" not in reason, reason


def test_a_stale_only_worktree_is_still_dirty_for_resumability(hy, monkeypatch):
    monkeypatch.setattr(hy, "impl_matches", lambda *a: True)
    stale = [hy.STALE_INDEX + "`feat` (1 file(s))"]
    got = hy.resume_gap("/wt", "feat", "origin/main", stale, False)
    assert got == hy.UNRESUMABLE + "origin/main"


def test_the_stash_tag_is_quoted_only_in_the_command(fleet, hy):
    fleet.branch("feat/it's", "m1")
    wt = add_worktree(fleet, "moved", "feat/it's")
    advance_branch_elsewhere(fleet, "feat/it's", {"m1": "updated"})
    status = sh(wt, "status", "--porcelain").splitlines()
    reason = hy.stale_index(str(wt), "feat/it's", status)[0]
    tag = reason.split("prints for ")[1].split(".")[0]
    assert tag.startswith("stale-feat/it's-") and f"-m {shlex.quote(tag)}" in reason, reason


def _reftable() -> bool:
    with __import__("tempfile").TemporaryDirectory() as d:
        got = subprocess.run(["git", "init", "-q", "--ref-format=reftable", d], capture_output=True)
        return got.returncode == 0


@pytest.mark.skipif(not _reftable(), reason="this git has no reftable (2.45+)")
def test_a_reftable_worktree_is_flagged(hy, tmp_path):
    repo, wt = tmp_path / "repo", tmp_path / "wt"
    subprocess.run(
        ["git", "init", "-q", "-b", "main", "--ref-format=reftable", str(repo)], check=True
    )
    for k, v in (("user.name", "t"), ("user.email", "t@t")):
        sh(repo, "config", k, v)
    (repo / "m1").write_text(TEN)
    sh(repo, "add", "m1")
    sh(repo, "commit", "-qm", "ten lines")
    sh(repo, "worktree", "add", "-q", "-b", "feat", str(wt))
    sh(repo, "checkout", "-q", "--detach", "feat")
    (repo / "m1").write_text(edit_line(TEN, 1))
    sh(repo, "commit", "-qam", "moved")
    sh(repo, "update-ref", "refs/heads/feat", sh(repo, "rev-parse", "HEAD"))

    status = sh(wt, "status", "--porcelain").splitlines()
    assert hy.stale_index(str(wt), "feat", status)[0].startswith(hy.STALE_INDEX)


def test_a_path_git_no_longer_lists_counts_as_stale(fleet, hy, monkeypatch):
    # The files can change between git's calls; a path missing from the answer is not dated.
    monkeypatch.setattr(hy, "_versus", lambda *a: {})
    assert hy._undated("/nowhere", "a" * 40, "b" * 40, ["m1"], True) == {"m1"}


def test_paths_past_the_unsure_cap_count_as_stale(fleet, hy, monkeypatch):
    monkeypatch.setattr(hy, "UNSURE_CAP", 0)
    wt = moved_text_file(fleet)
    sh(wt, "reset", "-q", "--hard", "HEAD")
    (wt / "m1").write_text(edit_line((wt / "m1").read_text(), 9))
    sh(wt, "add", "m1")

    assert hy.STALE_INDEX in fleet.survey()[("worktree", ".claude/worktrees/moved")].reason


def _reflog(wt) -> tuple[Path, str]:
    gitdir = Path(sh(wt, "rev-parse", "--absolute-git-dir"))
    return gitdir / "logs" / "HEAD", sh(wt, "rev-parse", "HEAD")


def test_the_reflog_tip_survives_a_form_feed_in_a_commit_subject(fleet, hy):
    fleet.branch("feat/moved", "m1")
    wt = add_worktree(fleet, "moved", "feat/moved")
    log, head = _reflog(wt)
    zero = "0" * len(head)
    log.write_text(f"{zero} {head} A <a@b> 0 +0000\tcommit: fix\x0ctwo words\u2028and more\n")
    assert hy._head_reflog_tip(str(wt)) == head


def test_a_no_op_line_cut_by_the_window_is_not_read_as_a_move(fleet, hy):
    fleet.branch("feat/moved", "m1")
    wt = add_worktree(fleet, "moved", "feat/moved")
    log, old = _reflog(wt)
    new = "f" * len(old)  # the branch's new tip, written by no-op entries after the move
    base = log.read_bytes()
    noop = f"{new} {new} A <a@b> 0 +0000\treset: moving to HEAD\n"
    for pad in range(len(noop)):  # cut the window inside the first SHA of a no-op line
        first = f"{new} {new} A <a@b> 0 +0000\treset: {'x' * pad}\n"
        data = base + (first + noop * 40).encode()
        start = len(data) - 4096
        line_start = data.rfind(b"\n", 0, start) + 1
        if line_start >= len(base) and 0 < start - line_start < len(new):
            break
    log.write_bytes(data)
    assert hy._head_reflog_tip(str(wt)) == old


def test_stale_index_survives_git_add_all_after_an_edit(fleet, hy):
    fleet.branch("feat/moved", "m1", "m2")
    wt = add_worktree(fleet, "moved", "feat/moved")
    advance_branch_elsewhere(fleet, "feat/moved", {"m1": "updated"})
    (wt / "m2").write_text("an edit")
    sh(wt, "add", "-A")

    reason = fleet.survey()[("worktree", ".claude/worktrees/moved")].reason
    assert hy.STALE_INDEX in reason and "1 file(s) still hold" in reason


@pytest.mark.parametrize("subject", ["x" * 5000, "main"])
def test_the_reflog_tip_is_a_sha_or_nothing(fleet, hy, subject):
    fleet.branch("feat/moved", "m1")
    wt = add_worktree(fleet, "moved", "feat/moved")
    gitdir = Path(sh(wt, "rev-parse", "--absolute-git-dir"))
    head = sh(wt, "rev-parse", "HEAD")
    log = gitdir / "logs" / "HEAD"
    log.write_text(log.read_text() + f"{head} {head} A <a@b> 0 +0000\tcommit: {subject}\n")
    assert hy._head_reflog_tip(str(wt)) == head
    log.write_text(f"{'0' * 40} {subject} A <a@b> 0 +0000\tgarbled\n")
    assert hy._head_reflog_tip(str(wt)) == ""


def test_stale_index_survives_unstaging_the_old_files(fleet, hy):
    fleet.branch("feat/moved", "m1")
    wt = add_worktree(fleet, "moved", "feat/moved")
    advance_branch_elsewhere(fleet, "feat/moved", {"m1": "updated"})
    sh(wt, "reset", "-q")  # the index now matches HEAD; the file is still the old one

    assert (wt / "m1").read_text() == "m1"
    reason = fleet.survey()[("worktree", ".claude/worktrees/moved")].reason
    assert hy.STALE_INDEX in reason and "1 file(s) still hold" in reason


def test_the_stale_index_check_passes_no_path_per_moved_file(fleet, hy, monkeypatch):
    # One argument per moved path can exceed ARG_MAX on a large move (E2BIG drops the repo).
    fleet.branch("feat/moved", "m1")
    add_worktree(fleet, "moved", "feat/moved")
    advance_branch_elsewhere(fleet, "feat/moved", {f"n{i}": "x" for i in range(60)} | {"m1": "u"})
    widest = []
    real = hy._git_ok
    monkeypatch.setattr(hy, "_git_ok", lambda path, *a: widest.append(len(a)) or real(path, *a))
    assert hy.STALE_INDEX in fleet.survey()[("worktree", ".claude/worktrees/moved")].reason
    assert max(widest) < 20


# ------------------------------- shared branches, orphans, proven stale index --
# The input matrix: worktrees sharing a branch (1-3, the main checkout among them, one rebasing
# or bisecting it) x attached / detached / orphaned x clean / staged / unstaged / untracked x
# PR merged / closed / none.


def share_worktree(fleet, name: str, branch: str) -> Path:
    """A second worktree on BRANCH, as `worktree add -f` (or a headless relaunch) makes one."""
    path = fleet.path / ".claude" / "worktrees" / name
    sh(fleet.path, "worktree", "add", "-q", "-f", str(path), branch)
    return path


def heads(fleet) -> dict[str, str]:
    """Each linked worktree's HEAD as `git worktree list` sees it: a SHA, or 0s when orphaned."""
    out, cur = {}, ""
    for line in sh(fleet.path, "worktree", "list", "--porcelain").splitlines():
        if line.startswith("worktree "):
            cur = line.split(" ", 1)[1]
        elif line.startswith("HEAD ") and cur != str(fleet.path):
            out[cur] = line.split(" ", 1)[1]
    return out


def no_orphans(fleet) -> None:
    assert not [p for p, h in heads(fleet).items() if set(h) == {"0"}]


@pytest.mark.parametrize("sharers", [2, 3])
def test_apply_deletes_a_shared_branch_only_with_its_last_worktree(
    fleet, hy, tmp_path, capsys, sharers
):
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    wts = [add_worktree(fleet, "a0", "feat/a")]
    wts += [share_worktree(fleet, f"a{n}", "feat/a") for n in range(1, sharers)]
    items = fleet.survey()
    for n in range(sharers):
        item = items[("worktree", f".claude/worktrees/a{n}")]
        assert item.group == "remove", item.reason
        assert "its branch stays while" in item.reason

    real_remove = hy.remove_worktree

    def checked(repo, item):  # after every removal, no worktree may be left orphaned
        out = real_remove(repo, item)
        no_orphans(fleet)
        return out

    hy.remove_worktree = checked
    try:
        assert hy.apply(fleet.plan(tmp_path)) == 0
    finally:
        hy.remove_worktree = real_remove
    assert not any(w.exists() for w in wts)
    assert "feat/a" not in local_branches(fleet.path)
    out = capsys.readouterr().out
    assert out.count("kept branch `feat/a`") == sharers - 1


def test_a_held_sharer_keeps_the_branch_its_clean_sibling_leaves(fleet, auto):
    tip = fleet.branch("feat/a", "a1")
    fleet.prs["feat/a"] = pr(1, "MERGED", tip)
    clean = add_worktree(fleet, "clean", "feat/a")
    dirty = share_worktree(fleet, "dirty", "feat/a")
    (dirty / "notes.txt").write_text("unsaved work")
    text = auto()
    assert not clean.exists()
    assert dirty.exists() and (dirty / "notes.txt").exists()
    assert "feat/a" in local_branches(fleet.path)
    assert sh(dirty, "rev-parse", "HEAD") == tip
    no_orphans(fleet)
    assert "Removed (1):" in text
    assert "dirty`: PR #1 merged; 1 uncommitted change(s)" in text


def test_the_main_checkout_on_the_branch_keeps_it(fleet, hy, tmp_path):
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    wt = add_worktree(fleet, "a", "feat/a")
    sh(fleet.path, "checkout", "-q", "--ignore-other-worktrees", "feat/a")
    item = fleet.survey()[("worktree", ".claude/worktrees/a")]
    assert item.group == "remove"
    assert "its branch stays while the main checkout still has it" in item.reason
    assert hy.apply(fleet.plan(tmp_path)) == 0
    assert not wt.exists()
    assert "feat/a" in local_branches(fleet.path)
    assert sh(fleet.path, "symbolic-ref", "HEAD") == "refs/heads/feat/a"
    sh(fleet.path, "rev-parse", "--verify", "HEAD")


def conflicting_main(fleet, name: str) -> None:
    """A commit on main that conflicts with NAME's version on a feature branch."""
    write_and_commit(fleet.path, name, "main's version")
    sh(fleet.path, "push", "-q", "origin", "main")


@pytest.mark.parametrize("how", ["rebase", "rebase-apply", "bisect"])
def test_a_worktree_rebasing_or_bisecting_the_branch_keeps_it(fleet, hy, how):
    tip = fleet.branch("feat/a", "a1", "a2", "a3")
    fleet.prs["feat/a"] = pr(1, "MERGED", tip)
    wt = add_worktree(fleet, "a", "feat/a")
    busy = share_worktree(fleet, "busy", "feat/a")
    if how.startswith("rebase"):
        conflicting_main(fleet, "a1")
        flags = ["--apply"] if how == "rebase-apply" else []
        subprocess.run(["git", "-C", str(busy), "rebase", *flags, "main"], capture_output=True)
        state = "rebase-apply" if flags else "rebase-merge"
        assert (Path(sh(busy, "rev-parse", "--absolute-git-dir")) / state).is_dir()
    else:
        sh(busy, "bisect", "start", tip, f"{tip}~3")
    repo = hy.Repo("repo", f"{ME}/repo", str(fleet.path))
    item = fleet.survey()[("worktree", ".claude/worktrees/a")]
    assert item.group == "remove"
    assert "kept branch `feat/a`, which .claude/worktrees/busy still uses" in hy.execute(repo, item)
    assert not wt.exists()
    assert "feat/a" in local_branches(fleet.path)


def test_a_local_branch_a_worktree_is_rebasing_is_not_deleted(fleet, hy):
    tip = fleet.branch("feat/a", "a1")
    busy = add_worktree(fleet, "busy", "feat/a")
    conflicting_main(fleet, "a1")
    subprocess.run(["git", "-C", str(busy), "rebase", "main"], capture_output=True)
    repo = hy.Repo("repo", f"{ME}/repo", str(fleet.path))
    item = hy.Item("local-branch", "feat/a", "remove", "", sha=tip)
    with pytest.raises(RuntimeError, match="checked out, rebased or bisected in"):
        hy.execute(repo, item)
    assert "feat/a" in local_branches(fleet.path)


def moved_under(fleet, branch: str, *files: str) -> tuple[Path, Path, str]:
    """Two worktrees on BRANCH; the first commits FILES, leaving the second's index stale."""
    fleet.branch(branch, "s1")
    mover = add_worktree(fleet, "mover", branch)
    stale = share_worktree(fleet, "stale", branch)
    for name in files:
        write_and_commit(mover, name, f"{name} from the mover")
    return mover, stale, sh(mover, "rev-parse", "HEAD")


def test_a_proven_stale_index_is_named_and_removed_with_its_sibling(fleet, hy, auto):
    mover, stale, head = moved_under(fleet, "feat/s", "s1", "s2")
    old = sh(fleet.path, "rev-parse", f"{head}~2")
    fleet.prs["feat/s"] = pr(5, "MERGED", head)
    item = fleet.survey()[("worktree", ".claude/worktrees/stale")]
    assert item.group == "remove", item.reason
    assert (
        f"stale index: files match commit {old[:7]}, which merged PR #5's head contains"
        in item.reason
    )
    assert hy.UNCOMMITTED not in item.reason
    assert hy.STALE_INDEX not in item.reason
    text = auto()
    assert not mover.exists() and not stale.exists()
    assert "feat/s" not in local_branches(fleet.path)
    assert "Removed (2):" in text


def test_apply_removes_a_proven_stale_index_alone(fleet, hy, tmp_path):
    fleet.branch("feat/moved", "m1")
    wt = add_worktree(fleet, "moved", "feat/moved")
    new = advance_branch_elsewhere(fleet, "feat/moved", {"m1": "updated", "m3": "added"})
    fleet.prs["feat/moved"] = pr(7, "MERGED", new)
    assert hy.apply(fleet.plan(tmp_path)) == 0
    assert not wt.exists()
    assert "feat/moved" not in local_branches(fleet.path)


@pytest.mark.parametrize("extra", ["staged-edit", "unstaged", "unstaged-on-staged", "untracked"])
def test_a_stale_index_with_any_work_of_its_own_is_held(fleet, hy, extra):
    _, stale, head = moved_under(fleet, "feat/s", "s1")
    fleet.prs["feat/s"] = pr(5, "MERGED", head)
    if extra == "staged-edit":
        (stale / "base").write_text("my edit")
        sh(stale, "add", "base")
    elif extra == "unstaged":
        (stale / "base").write_text("my edit")
    elif extra == "unstaged-on-staged":  # `MM`: the stale file, edited again
        (stale / "s1").write_text("my edit on the old version")
        assert sh(stale, "status", "--porcelain").startswith("MM s1")
    else:
        (stale / "new.txt").write_text("new")
    item = fleet.survey()[("worktree", ".claude/worktrees/stale")]
    assert item.group == "review"
    assert "stale index: files match" not in item.reason


@pytest.mark.parametrize("state", ["CLOSED", "none", "other-base"])
def test_a_stale_index_is_proven_only_against_a_pr_merged_into_main(fleet, state):
    _, stale, head = moved_under(fleet, "feat/s", "s1")
    if state == "CLOSED":
        fleet.prs["feat/s"] = pr(5, "CLOSED", head)
    elif state == "other-base":
        fleet.prs["feat/s"] = pr(5, "MERGED", head, base="feat/parent")
    item = fleet.survey()[("worktree", ".claude/worktrees/stale")]
    assert item.group == "review"
    assert "stale index: files match" not in item.reason
    assert stale.exists()


def test_a_head_past_the_pr_head_is_not_proven(fleet, hy):
    _, stale, head = moved_under(fleet, "feat/s", "s1")
    fleet.prs["feat/s"] = pr(5, "MERGED", sh(fleet.path, "rev-parse", f"{head}~1"))
    hold = hy.worktree_blockers(
        str(stale), [], [], "feat/s", 5, sh(fleet.path, "rev-parse", f"{head}~1")
    )
    assert hold.proof == ""


def test_the_proof_does_not_write_the_index(fleet, hy):
    _, stale, head = moved_under(fleet, "feat/s", "s1")
    index = Path(sh(stale, "rev-parse", "--absolute-git-dir")) / "index"
    before = index.stat().st_mtime_ns
    hold = hy.worktree_blockers(str(stale), [], [], "feat/s", 5, head)
    assert hold.proof
    assert index.stat().st_mtime_ns == before


def test_a_failed_removal_puts_head_back_on_the_branch(fleet, hy, monkeypatch):
    _, stale, head = moved_under(fleet, "feat/s", "s1")
    (stale / "landed.txt").write_text("landed after the last check")
    proof = sh(fleet.path, "rev-parse", f"{head}~1")
    monkeypatch.setattr(hy, "worktree_blockers", lambda *a, **k: hy.Hold([], proof, head))
    repo = hy.Repo("repo", f"{ME}/repo", str(fleet.path))
    item = hy.Item("worktree", "stale", "remove", "", sha=head, path=str(stale), branch="feat/s")
    with pytest.raises(RuntimeError):
        hy.execute(repo, item)
    assert stale.exists() and (stale / "landed.txt").exists()
    assert sh(stale, "symbolic-ref", "HEAD") == "refs/heads/feat/s"
    assert "feat/s" in local_branches(fleet.path)


def orphan(fleet, edit: str = "") -> tuple[Path, str]:
    """A worktree whose branch ref an old --apply deleted under it."""
    tip = fleet.branch("feat/o", "o1")
    wt = add_worktree(fleet, "orphan", "feat/o")
    if edit:
        (wt / "o1").write_text(edit)
        sh(wt, "add", "o1")
    sh(fleet.path, "update-ref", "-d", "refs/heads/feat/o")
    return wt, tip


def test_an_orphan_matching_its_merged_pr_is_named_and_removed(fleet, hy, auto):
    wt, tip = orphan(fleet)
    fleet.prs["feat/o"] = pr(9, "MERGED", tip)
    item = fleet.survey()[("worktree", ".claude/worktrees/orphan")]
    assert item.group == "remove", item.reason
    assert item.reason.startswith(f"{hy.ORPHANED}`feat/o`; PR #9 merged")
    assert f"files match commit {tip[:7]}, which merged PR #9's head contains" in item.reason
    text = auto()
    assert not wt.exists()
    assert "Removed (1):" in text


def test_an_orphan_with_its_own_edit_says_how_far_it_is_from_the_pr(fleet, hy):
    wt, tip = orphan(fleet, edit="kept edit")
    fleet.prs["feat/o"] = pr(9, "MERGED", tip)
    item = fleet.survey()[("worktree", ".claude/worktrees/orphan")]
    assert item.group == "review"
    assert item.reason.startswith(f"{hy.ORPHANED}`feat/o`")
    assert "its index differs from PR #9's head in 1 file(s)" in item.reason
    assert "uncommitted" not in item.reason
    assert wt.exists()


@pytest.mark.parametrize("state", ["CLOSED", "OPEN", "none"])
def test_an_orphan_without_a_merged_pr_is_named_and_held(fleet, hy, state):
    wt, tip = orphan(fleet)
    if state != "none":
        fleet.prs["feat/o"] = pr(9, state, tip)
    item = fleet.survey()[("worktree", ".claude/worktrees/orphan")]
    assert item.group == "review"
    assert item.reason.startswith(f"{hy.ORPHANED}`feat/o`")
    assert "files match" not in item.reason
    assert wt.exists()


def test_a_detached_worktree_with_staged_changes_is_held(fleet):
    wt = fleet.path / ".claude" / "worktrees" / "d"
    sh(fleet.path, "worktree", "add", "-q", "--detach", str(wt), "main")
    (wt / "base").write_text("staged")
    sh(wt, "add", "base")
    item = fleet.survey()[("worktree", ".claude/worktrees/d")]
    assert item.group == "review"
    assert "1 uncommitted change(s)" in item.reason


# ------------------------------------------------- per-repo generated paths --


def test_klepsydras_fleet_suite_shards_are_build_output(fleet, hy):
    ignore(fleet, "fleet/tests/shards/", "notes/")
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    wt = add_worktree(fleet, "a", "feat/a")
    (wt / "fleet" / "tests" / "shards").mkdir(parents=True)
    (wt / "fleet" / "tests" / "shards" / "misc.sh").write_text(
        "#!/bin/bash\n# Generated by scripts/split-fleet-suite.sh from fleet/test_fleet.sh\n"
    )
    assert fleet.survey()[("worktree", ".claude/worktrees/a")].group == "remove"
    assert hy.regenerable("fleet/tests/shards/") and not hy.regenerable("src/fleet/tests/shards/")


# -------------------------------------------------- shared branches, rebases and bisects --


def test_a_gone_worktrees_branch_is_still_reported(fleet):
    fleet.prs["gone"] = pr(1, "MERGED", fleet.branch("gone", "g1"))
    wt = add_worktree(fleet, "gone", "gone")
    shutil.rmtree(wt)
    items = fleet.survey()
    assert items[("prune", ".claude/worktrees/gone")].group == "review"
    assert "in use by .claude/worktrees/gone" in items[("local-branch", "gone")].reason


def test_an_unborn_branch_worktree_is_never_removed_as_merged(fleet, hy, auto):
    fleet.prs["feat/new"] = pr(4, "MERGED", fleet.branch("feat/old", "x1"))
    wt = fleet.path / ".claude" / "worktrees" / "new"
    sh(fleet.path, "worktree", "add", "-q", "--orphan", "-b", "feat/new", str(wt))
    item = fleet.survey()[("worktree", ".claude/worktrees/new")]
    assert item.group == "review"
    assert item.reason.startswith(f"{hy.ORPHANED}`feat/new`")
    auto()
    assert wt.exists()


def test_a_local_branch_a_rebase_will_update_is_held_and_kept(fleet, hy):
    tip = fleet.branch("feat/a", "a1", "a2")
    sh(fleet.path, "branch", "feat/top", tip)
    busy = add_worktree(fleet, "busy", "feat/top")
    write_and_commit(busy, "t1", "top")
    conflicting_main(fleet, "a1")
    subprocess.run(["git", "-C", str(busy), "rebase", "--update-refs", "main"], capture_output=True)
    gitdir = Path(sh(busy, "rev-parse", "--absolute-git-dir"))
    assert "refs/heads/feat/a" in (gitdir / "rebase-merge" / "update-refs").read_text()
    item = fleet.survey()[("local-branch", "feat/a")]
    assert item.group == "review"
    assert "in use by .claude/worktrees/busy" in item.reason
    repo = hy.Repo("repo", f"{ME}/repo", str(fleet.path))
    with pytest.raises(
        RuntimeError, match=re.escape("rebased or bisected in .claude/worktrees/busy")
    ):
        hy.execute(repo, hy.Item("local-branch", "feat/a", "remove", "", sha=tip))
    assert "feat/a" in local_branches(fleet.path)


def test_an_unreadable_repository_holds_every_branch(fleet, hy, monkeypatch, tmp_path):
    assert hy.branches_in_use(str(tmp_path / "not-a-repo")) is None
    tip = fleet.branch("feat/a", "a1")
    wt = add_worktree(fleet, "a", "feat/a")
    repo = hy.Repo("repo", f"{ME}/repo", str(fleet.path))
    monkeypatch.setattr(hy, "branches_in_use", lambda path, trees=None: None)
    with pytest.raises(RuntimeError, match=re.escape(hy.IN_USE_UNKNOWN)):
        hy.execute(repo, hy.Item("local-branch", "feat/a", "remove", "", sha=tip))
    item = hy.Item("worktree", "a", "remove", "", sha=tip, path=str(wt), branch="feat/a")
    assert "kept branch `feat/a`: cannot read which worktrees use it" in hy.execute(repo, item)
    assert not wt.exists()
    assert "feat/a" in local_branches(fleet.path)


def test_the_auto_report_says_what_happened_to_a_shared_branch(fleet, auto):
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    add_worktree(fleet, "a0", "feat/a")
    share_worktree(fleet, "a1", "feat/a")
    text = auto()
    assert "Removed (2):" in text
    assert "its branch stays while" not in text
    assert text.count("kept branch `feat/a`") == 1
    assert "feat/a" not in local_branches(fleet.path)


def test_an_interrupted_removal_puts_head_back_on_the_branch(fleet, hy, monkeypatch):
    _, stale, head = moved_under(fleet, "feat/s", "s1")
    proof = sh(fleet.path, "rev-parse", f"{head}~1")
    monkeypatch.setattr(hy, "worktree_blockers", lambda *a, **k: hy.Hold([], proof, head))
    real = hy.git

    def interrupted(path, *args, **kw):
        if args[:2] == ("worktree", "remove"):
            raise KeyboardInterrupt
        return real(path, *args, **kw)

    monkeypatch.setattr(hy, "git", interrupted)
    repo = hy.Repo("repo", f"{ME}/repo", str(fleet.path))
    item = hy.Item("worktree", "stale", "remove", "", sha=head, path=str(stale), branch="feat/s")
    with pytest.raises(KeyboardInterrupt):
        hy.execute(repo, item)
    assert sh(stale, "symbolic-ref", "HEAD") == "refs/heads/feat/s"


# -------------------------------------------------- rollback, the proof's reads, holds --


def at_detach(hy, monkeypatch, act):
    """Call ACT(run_the_detach) in place of remove_proven's detach (an sp() call)."""
    real = hy.sp

    def hooked(cmd, *a, **kw):
        if "update-ref" in cmd and "--no-deref" in cmd and "HEAD" in cmd:
            return act(lambda: real(cmd, *a, **kw))
        return real(cmd, *a, **kw)

    monkeypatch.setattr(hy, "sp", hooked)


def proven_item(fleet, hy, monkeypatch):
    """A stale-index worktree, its proof forced, and the item execute() takes."""
    _, stale, head = moved_under(fleet, "feat/s", "s1")
    proof = sh(fleet.path, "rev-parse", f"{head}~1")
    monkeypatch.setattr(hy, "worktree_blockers", lambda *a, **k: hy.Hold([], proof, head))
    repo = hy.Repo("repo", f"{ME}/repo", str(fleet.path))
    item = hy.Item("worktree", "stale", "remove", "", sha=head, path=str(stale), branch="feat/s")
    return repo, item, stale


@pytest.mark.parametrize("how", ["interrupt", "timeout", "deadline"])
def test_head_goes_back_on_the_branch_however_the_removal_stops(fleet, hy, monkeypatch, how):
    repo, item, stale = proven_item(fleet, hy, monkeypatch)
    real = hy.git

    def stopped(path, *args, **kw):
        if args[:2] == ("worktree", "remove"):
            if how == "interrupt":
                raise KeyboardInterrupt
            if how == "deadline":  # every sp() call refuses from here on, as under --auto
                monkeypatch.setattr(hy, "_deadline", time.time() - 1)
                raise RuntimeError("deadline passed")
            raise RuntimeError("git worktree remove: timed out")
        return real(path, *args, **kw)

    monkeypatch.setattr(hy, "git", stopped)
    with pytest.raises((KeyboardInterrupt, RuntimeError)):
        hy.execute(repo, item)
    monkeypatch.setattr(hy, "_deadline", None)
    assert sh(stale, "symbolic-ref", "HEAD") == "refs/heads/feat/s"


def test_a_failed_rescue_says_how_to_put_head_back(fleet, hy, monkeypatch):
    repo, item, stale = proven_item(fleet, hy, monkeypatch)
    (stale / "landed.txt").write_text("refuses the removal")
    real = hy.rescue
    monkeypatch.setattr(hy, "rescue", lambda cmd: "symbolic-ref" not in cmd and real(cmd))
    with pytest.raises(RuntimeError, match=r"HEAD may still be detached at .*symbolic-ref HEAD"):
        hy.execute(repo, item)


def test_the_detach_refuses_when_head_moved_since_the_check(fleet, hy, monkeypatch):
    repo, item, stale = proven_item(fleet, hy, monkeypatch)
    proof = sh(fleet.path, "rev-parse", f"{item.sha}~1")
    seen = sh(fleet.path, "rev-parse", "main")  # the proof was made against another HEAD
    monkeypatch.setattr(hy, "worktree_blockers", lambda *a, **k: hy.Hold([], proof, seen))
    with pytest.raises(RuntimeError, match="HEAD moved since the check"):
        hy.execute(repo, item)
    assert stale.exists()
    assert sh(stale, "symbolic-ref", "HEAD") == "refs/heads/feat/s"


def test_a_branch_that_moved_after_the_removal_is_kept_and_said(fleet, hy):
    old = fleet.branch("feat/a", "a1")
    wt = add_worktree(fleet, "a", "feat/a")
    write_and_commit(wt, "late", "a commit after the survey")
    repo = hy.Repo("repo", f"{ME}/repo", str(fleet.path))
    item = hy.Item("worktree", "a", "remove", "", sha=old, path=str(wt), branch="feat/a")
    assert "kept branch `feat/a`, which moved since the survey" in hy.execute(repo, item)
    assert not wt.exists()
    assert "feat/a" in local_branches(fleet.path)


def test_a_pr_merged_with_a_merge_commit_still_proves(fleet, hy):
    tip = fleet.branch("feat/o", "o1")
    sh(fleet.path, "merge", "-q", "--no-ff", "-m", "merge feat/o", "feat/o")
    sh(fleet.path, "push", "-q", "origin", "main")
    wt = add_worktree(fleet, "orphan", "feat/o")
    sh(fleet.path, "update-ref", "-d", "refs/heads/feat/o")
    fleet.prs["feat/o"] = pr(9, "MERGED", tip)
    item = fleet.survey()[("worktree", ".claude/worktrees/orphan")]
    assert item.group == "remove", item.reason
    assert f"files match commit {tip[:7]}" in item.reason
    assert wt.exists()


def test_an_unreadable_repository_holds_every_worktree_on_a_branch(fleet, hy, monkeypatch):
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    add_worktree(fleet, "a", "feat/a")
    monkeypatch.setattr(hy, "branches_in_use", lambda path, trees=None: None)
    item = fleet.survey()[("worktree", ".claude/worktrees/a")]
    assert item.group == "review"
    assert hy.IN_USE_UNKNOWN in item.reason
    assert "its branch stays while" not in item.reason


@pytest.mark.parametrize("how", ["bisect", "rebase"])
def test_a_detached_worktree_midway_through_an_operation_is_held(fleet, hy, how):
    wt = fleet.path / ".claude" / "worktrees" / "d"
    if how == "bisect":
        commit(fleet.path, "b2")
        commit(fleet.path, "b3")
        sh(fleet.path, "push", "-q", "origin", "main")
        sh(fleet.path, "worktree", "add", "-q", "--detach", str(wt), "main")
        sh(wt, "bisect", "start", "main", "main~2")
    else:
        fleet.branch("feat/r", "r1")  # adds the file main adds next, with other text
        sh(fleet.path, "worktree", "add", "-q", "--detach", str(wt), "feat/r")
        write_and_commit(fleet.path, "r1", "main's version")
        sh(fleet.path, "push", "-q", "origin", "main")
        subprocess.run(["git", "-C", str(wt), "rebase", "main"], capture_output=True)
    item = fleet.survey()[("worktree", ".claude/worktrees/d")]
    assert item.group == "review"
    assert hy.IN_PROGRESS_HOLD in item.reason


def test_the_proof_writes_no_object_into_the_repository(fleet, hy):
    _, tip = orphan(fleet, edit="an edit whose tree is in no commit")
    fleet.prs["feat/o"] = pr(9, "MERGED", tip)
    before = sh(fleet.path, "count-objects", "-v")
    item = fleet.survey()[("worktree", ".claude/worktrees/orphan")]
    assert "differs from PR #9's head in 1 file(s)" in item.reason
    assert sh(fleet.path, "count-objects", "-v") == before


def test_a_relative_gitdir_file_still_names_the_worktree(fleet, hy):
    fleet.branch("feat/a", "a1", "a2", "a3")
    wt = add_worktree(fleet, "busy", "feat/a")
    gitdir = Path(sh(wt, "rev-parse", "--absolute-git-dir"))
    (gitdir / "gitdir").write_text(os.path.relpath(wt / ".git", gitdir) + "\n")
    sh(wt, "bisect", "start", "feat/a", "feat/a~3")  # detaches HEAD: only BISECT_START names it
    use = hy.branches_in_use(str(fleet.path))
    assert use is not None
    assert use["refs/heads/feat/a"] == [str(wt)]


# -------------------------------------------------- proven removal: every stop puts HEAD back --


@pytest.mark.parametrize("call", ["update-ref", "worktree"])
@pytest.mark.parametrize("when", ["before", "after"])
def test_a_failure_at_any_step_of_a_proven_removal_puts_head_back(
    fleet, hy, monkeypatch, call, when
):
    repo, item, stale = proven_item(fleet, hy, monkeypatch)
    real_git = hy.git

    def failing_git(path, *args, **kw):
        if call == "worktree" and args[0] == "worktree":
            if when == "after":  # git did its work, then the call was killed
                real_git(path, *args, **kw)
            raise RuntimeError("git worktree: timed out")
        return real_git(path, *args, **kw)

    def failing_detach(run):
        if when == "after":  # the detach was written, then the call was killed
            run()
        raise RuntimeError("git update-ref: timed out")

    monkeypatch.setattr(hy, "git", failing_git)
    if call == "update-ref":
        at_detach(hy, monkeypatch, failing_detach)
    with pytest.raises(RuntimeError):
        hy.execute(repo, item)
    if stale.exists():
        assert sh(stale, "symbolic-ref", "HEAD") == "refs/heads/feat/s"
    else:
        assert (call, when) == ("worktree", "after")  # removed: nothing to put back


def test_an_orphan_whose_head_reflog_holds_a_later_commit_is_held(fleet, hy):
    tip = fleet.branch("feat/o", "o1")
    wt = add_worktree(fleet, "orphan", "feat/o")
    write_and_commit(wt, "notes.txt", "written after the merge")  # C: only in the reflogs
    lost = sh(wt, "rev-parse", "HEAD")
    sh(wt, "revert", "--no-edit", "HEAD")  # D: its tree is the PR head's again
    reverted = sh(wt, "rev-parse", "HEAD")
    sh(fleet.path, "update-ref", "-d", "refs/heads/feat/o")  # the branch reflog goes with it
    fleet.prs["feat/o"] = pr(9, "MERGED", tip)
    item = fleet.survey()[("worktree", ".claude/worktrees/orphan")]
    assert item.group == "review"
    assert "its HEAD reflog names commit " in item.reason
    assert any(c[:12] in item.reason for c in (lost, reverted))
    assert wt.exists()


def test_a_worktree_whose_git_file_names_another_worktree_is_held(fleet, hy):
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    fleet.branch("feat/b", "b1")
    a, b = add_worktree(fleet, "a", "feat/a"), add_worktree(fleet, "b", "feat/b")
    (a / ".git").write_text((b / ".git").read_text())  # a folder that now borrows b's gitdir
    item = fleet.survey()[("worktree", ".claude/worktrees/a")]
    assert item.group == "review"
    assert hy.NOT_OWN_GITDIR in item.reason
    assert b.exists() and a.exists()


def test_a_worktree_whose_git_file_is_gone_is_never_removed_through_the_main_checkout(fleet, hy):
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    wt = add_worktree(fleet, "a", "feat/a")
    item = fleet.survey()[("worktree", ".claude/worktrees/a")]
    assert item.group == "remove"
    (wt / ".git").unlink()  # git now finds the main checkout from inside it
    main_head = sh(fleet.path, "symbolic-ref", "HEAD")
    repo = hy.Repo("repo", f"{ME}/repo", str(fleet.path))
    with pytest.raises(RuntimeError, match=re.escape(hy.NOT_OWN_GITDIR)):
        hy.execute(repo, item)
    assert wt.exists()
    assert sh(fleet.path, "symbolic-ref", "HEAD") == main_head
    assert "feat/a" in local_branches(fleet.path)


@pytest.mark.parametrize("how", ["merge", "cherry-pick", "revert", "sequencer"])
def test_a_detached_worktree_midway_through_a_merge_or_pick_is_held(fleet, hy, how):
    a = fleet.branch("feat/x", "x1")
    b = fleet.branch("feat/y", "x2")
    wt = fleet.path / ".claude" / "worktrees" / "d"
    sh(fleet.path, "worktree", "add", "-q", "--detach", str(wt), "main")
    if how == "merge":
        sh(wt, "merge", "-q", "-s", "ours", "--no-commit", a)
    elif how == "cherry-pick":
        write_and_commit(wt, "x1", "conflicts with the pick")
        subprocess.run(["git", "-C", str(wt), "cherry-pick", a], capture_output=True)
    elif how == "revert":
        write_and_commit(wt, "x1", "conflicts with the revert")
        subprocess.run(["git", "-C", str(wt), "revert", "--no-edit", a], capture_output=True)
    else:  # a two-commit pick that stopped, finished with a plain commit: only sequencer/ is left
        write_and_commit(wt, "x1", "conflicts with the first pick")
        subprocess.run(["git", "-C", str(wt), "cherry-pick", a, b], capture_output=True)
        (wt / "x1").write_text("resolved")
        sh(wt, "add", "x1")
        sh(wt, "commit", "-q", "--no-edit")
    gitdir = Path(sh(wt, "rev-parse", "--absolute-git-dir"))
    assert any((gitdir / f).exists() for f in hy.IN_PROGRESS)
    item = fleet.survey()[("worktree", ".claude/worktrees/d")]
    assert item.group == "review"
    assert hy.IN_PROGRESS_HOLD in item.reason


def test_a_deadline_after_the_removal_keeps_it_in_the_report(fleet, hy, monkeypatch):
    tip = fleet.branch("feat/a", "a1")
    wt = add_worktree(fleet, "a", "feat/a")

    def late(path):
        raise RuntimeError("deadline passed")

    monkeypatch.setattr(hy, "branches_in_use", late)
    repo = hy.Repo("repo", f"{ME}/repo", str(fleet.path))
    item = hy.Item("worktree", "a", "remove", "", sha=tip, path=str(wt), branch="feat/a")
    assert hy.execute(repo, item).endswith("kept branch `feat/a`: deadline passed")
    assert not wt.exists()
    assert "feat/a" in local_branches(fleet.path)


@pytest.mark.parametrize("merge", ["--no-ff", "--ff-only"])
def test_a_pr_merged_into_main_proves_its_stale_index(fleet, merge):
    _, _, head = moved_under(fleet, "feat/s", "s1")
    sh(fleet.path, "merge", "-q", merge, "-m", "merge feat/s", "feat/s")
    sh(fleet.path, "push", "-q", "origin", "main")
    fleet.prs["feat/s"] = pr(5, "MERGED", head)
    item = fleet.survey()[("worktree", ".claude/worktrees/stale")]
    assert "stale index: files match commit" in item.reason, item.reason


# -------------------------------------------------- removal never reaches the main checkout --


def test_a_removal_cut_short_after_its_git_file_never_touches_the_main_checkout(
    fleet, hy, monkeypatch
):
    repo, item, stale = proven_item(fleet, hy, monkeypatch)
    main_head = sh(fleet.path, "symbolic-ref", "HEAD")
    real = hy.git

    def cut_short(path, *args, **kw):
        if args[:2] == ("worktree", "remove"):
            (stale / ".git").unlink()  # git deletes the folder's entries in some order
            raise RuntimeError("git worktree remove: timed out")
        return real(path, *args, **kw)

    monkeypatch.setattr(hy, "git", cut_short)
    with pytest.raises(RuntimeError, match="half-removed"):
        hy.execute(repo, item)
    assert sh(fleet.path, "symbolic-ref", "HEAD") == main_head
    assert sh(fleet.path, "status", "--porcelain", "--untracked-files=no") == ""


def test_a_commit_between_the_check_and_the_detach_stops_it(fleet, hy, monkeypatch):
    repo, item, stale = proven_item(fleet, hy, monkeypatch)
    puts = []
    real_rescue = hy.rescue
    monkeypatch.setattr(hy, "rescue", lambda cmd: puts.append(cmd) or real_rescue(cmd))

    def racing(run):
        sh(stale, "commit", "-q", "--allow-empty", "-m", "landed")  # a session commits first
        return run()

    at_detach(hy, monkeypatch, racing)
    with pytest.raises(RuntimeError, match=r"would not detach HEAD: .*cannot lock ref 'HEAD'"):
        hy.execute(repo, item)
    assert not [c for c in puts if "symbolic-ref" in c and "HEAD" in c and len(c) > 5]
    assert sh(stale, "symbolic-ref", "HEAD") == "refs/heads/feat/s"
    assert sh(stale, "log", "-1", "--format=%s") == "landed"


def test_a_detached_worktree_gets_no_branch_note_when_the_map_is_unreadable(fleet, hy, monkeypatch):
    wt = fleet.path / ".claude" / "worktrees" / "d"
    sh(fleet.path, "worktree", "add", "-q", "--detach", str(wt), "main")
    monkeypatch.setattr(hy, "branches_in_use", lambda path, trees=None: None)
    item = fleet.survey()[("worktree", ".claude/worktrees/d")]
    assert item.group == "remove"
    assert "its branch stays" not in item.reason


def test_a_fast_forward_pr_before_a_later_merge_commit_still_proves(fleet):
    _, _, head = moved_under(fleet, "feat/s", "s1")
    sh(fleet.path, "merge", "-q", "--ff-only", "feat/s")
    fleet.branch("other", "o1")
    sh(fleet.path, "merge", "-q", "--no-ff", "-m", "merge other", "other")
    sh(fleet.path, "push", "-q", "origin", "main")
    fleet.prs["feat/s"] = pr(5, "MERGED", head)
    item = fleet.survey()[("worktree", ".claude/worktrees/stale")]
    assert "stale index: files match commit" in item.reason, item.reason


# -------------------------------------------------- put_back never overwrites a session --


@pytest.mark.parametrize("path", ["detach", "remove"])
@pytest.mark.parametrize("session", ["switch", "detach"])
def test_a_session_that_moved_head_mid_removal_keeps_its_checkout(
    fleet, hy, monkeypatch, path, session
):
    repo, item, stale = proven_item(fleet, hy, monkeypatch)
    main = sh(fleet.path, "rev-parse", "main")

    def move() -> str:
        if session == "switch":
            sh(stale, "switch", "-q", "-c", "session-work")
            return "refs/heads/session-work"
        sh(stale, "update-ref", "--no-deref", "HEAD", main)  # as `git checkout --detach main`
        return main

    seen: list[str] = []
    real_git = hy.git

    def racing_detach(run):
        run()  # git wrote HEAD, then the call was killed
        seen.append(move())
        raise RuntimeError("git update-ref: timed out")

    def racing_git(where, *args, **kw):
        if path == "remove" and args[:2] == ("worktree", "remove"):
            seen.append(move())
            (stale / "work.txt").write_text("the session's own file")
            raise RuntimeError("git worktree remove: contains modified or untracked files")
        return real_git(where, *args, **kw)

    if path == "detach":
        at_detach(hy, monkeypatch, racing_detach)
    monkeypatch.setattr(hy, "git", racing_git)
    with pytest.raises(RuntimeError):
        hy.execute(repo, item)
    now = (
        sh(stale, "symbolic-ref", "-q", "HEAD")
        if session == "switch"
        else sh(stale, "rev-parse", "HEAD")
    )
    assert now == seen[0]  # the session's checkout stands; nothing was put back over it


def test_an_interrupt_mid_removal_still_stops_the_run(fleet, hy, monkeypatch, capsys):
    repo, item, stale = proven_item(fleet, hy, monkeypatch)
    real = hy.git

    def interrupted(where, *args, **kw):
        if args[:2] == ("worktree", "remove"):
            (stale / ".git").unlink()
            raise KeyboardInterrupt
        return real(where, *args, **kw)

    monkeypatch.setattr(hy, "git", interrupted)
    with pytest.raises(KeyboardInterrupt):
        hy.execute(repo, item)
    assert "half-removed" in capsys.readouterr().err


def test_auto_reports_a_removal_left_half_done(fleet, hy, auto, monkeypatch):
    def half(repo, item):
        raise hy.NeedsHand(hy.HALF_REMOVED.format(path=item.path) + " (its .git is gone)")

    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    add_worktree(fleet, "a", "feat/a")
    monkeypatch.setattr(hy, "execute", half)
    assert "half-removed" in auto()


def test_apply_tries_worktrees_before_branches(fleet, hy, tmp_path, monkeypatch):
    tip = fleet.branch("feat/a", "a1")
    sh(fleet.path, "push", "-q", "origin", "feat/a")
    fleet.prs["feat/a"] = pr(1, "MERGED", tip)
    add_worktree(fleet, "a", "feat/a")
    order = []
    monkeypatch.setattr(hy, "execute", lambda repo, item: order.append(item.kind) or "ok")
    hy.apply(fleet.plan(tmp_path))
    assert order == sorted(order, key=["worktree", "local-branch", "remote-branch"].index)
    assert order[0] == "worktree"


@pytest.mark.parametrize(
    "doc", ["plugins/techne/skills/sisters/SKILL.md", "docs/skills/sisters.md"]
)
def test_the_docs_quote_the_proof_labels_the_code_prints(hy, doc):
    text = (ROOT / doc).read_text()
    for what in (hy.PROVEN_STALE, hy.PROVEN_ORPHAN):
        assert f"`{hy.PROVEN.format(what=what, sha='<sha>', number='N')}`" in text, what


# -------------------------------------------------- NeedsHand, the detach and the deadline --


def test_auto_reports_a_detach_it_could_not_undo(fleet, hy, auto, monkeypatch):
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    add_worktree(fleet, "a", "feat/a")

    def stuck(repo, item):
        raise hy.NeedsHand("git could not detach HEAD cleanly; HEAD may still be detached at x")

    monkeypatch.setattr(hy, "execute", stuck)
    text = auto()
    assert "Held after merge (1):" in text
    assert "may still be detached" in text


def test_a_detach_killed_after_git_wrote_head_is_undone_or_reported(fleet, hy, monkeypatch):
    repo, item, stale = proven_item(fleet, hy, monkeypatch)
    real_sp, real_rescue = hy.sp, hy.rescue

    def killed(run):
        run()  # git wrote HEAD
        raise KeyboardInterrupt  # then the run was stopped

    at_detach(hy, monkeypatch, killed)
    with pytest.raises(KeyboardInterrupt):
        hy.execute(repo, item)
    assert sh(stale, "symbolic-ref", "HEAD") == "refs/heads/feat/s"

    monkeypatch.setattr(hy, "rescue", lambda cmd: "symbolic-ref" not in cmd and real_rescue(cmd))
    monkeypatch.setattr(hy, "sp", real_sp)
    monkeypatch.setattr(
        hy,
        "worktree_blockers",
        lambda *a, **k: hy.Hold([], sh(stale, "rev-parse", "HEAD~1"), item.sha),
    )
    real_git = hy.git

    def refused(where, *args, **kw):
        if args[:2] == ("worktree", "remove"):
            raise RuntimeError("git worktree remove: refused")
        return real_git(where, *args, **kw)

    monkeypatch.setattr(hy, "git", refused)
    with pytest.raises(hy.NeedsHand, match="may still be detached"):
        hy.execute(repo, item)


def test_a_removal_that_finished_before_it_was_stopped_counts(fleet, hy, monkeypatch):
    repo, item, stale = proven_item(fleet, hy, monkeypatch)
    real = hy.git

    def late(where, *args, **kw):
        if args[:2] == ("worktree", "remove"):
            real(where, *args, **kw)  # git removed the folder and its git directory
            raise RuntimeError("git worktree remove: timed out")
        return real(where, *args, **kw)

    monkeypatch.setattr(hy, "git", late)
    out = hy.execute(repo, item)
    assert out.startswith("removed worktree `stale`; saved 1 commit(s) that no branch or tag")
    assert out.endswith("; kept branch `feat/s`, which .claude/worktrees/mover still uses")
    assert not stale.exists()


def test_a_refused_detach_that_cannot_be_undone_needs_a_hand(fleet, hy, monkeypatch):
    repo, item, stale = proven_item(fleet, hy, monkeypatch)
    real_rescue = hy.rescue

    def wrote_then_failed(run):
        done = run()  # HEAD written, yet git exits non-zero
        return subprocess.CompletedProcess(done.args, 1, done.stdout, done.stderr)

    at_detach(hy, monkeypatch, wrote_then_failed)
    monkeypatch.setattr(hy, "rescue", lambda cmd: "symbolic-ref" not in cmd and real_rescue(cmd))
    with pytest.raises(hy.NeedsHand, match="could not detach HEAD cleanly"):
        hy.execute(repo, item)
    assert stale.exists()


# -------------------------------------------------- one removal helper for both paths --


@pytest.mark.parametrize("proven", [True, False])
def test_an_interrupt_after_git_finished_the_removal_still_stops_the_run(
    fleet, hy, monkeypatch, proven
):
    if proven:
        repo, item, wt = proven_item(fleet, hy, monkeypatch)
    else:
        tip = fleet.branch("feat/a", "a1")
        wt = add_worktree(fleet, "a", "feat/a")
        repo = hy.Repo("repo", f"{ME}/repo", str(fleet.path))
        item = hy.Item("worktree", "a", "remove", "", sha=tip, path=str(wt), branch="feat/a")
    real = hy.git

    def finished_then_stopped(where, *args, **kw):
        if args[:2] == ("worktree", "remove"):
            real(where, *args, **kw)
            raise KeyboardInterrupt
        return real(where, *args, **kw)

    monkeypatch.setattr(hy, "git", finished_then_stopped)
    with pytest.raises(KeyboardInterrupt):
        hy.execute(repo, item)
    assert not wt.exists()
    assert item.branch in local_branches(fleet.path)  # the branch step never ran


def test_a_plain_removal_left_half_done_needs_a_hand(fleet, hy, auto, monkeypatch):
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    wt = add_worktree(fleet, "a", "feat/a")
    real = hy.git

    def half(where, *args, **kw):
        if args[:2] == ("worktree", "remove"):
            shutil.rmtree(sh(wt, "rev-parse", "--absolute-git-dir"))  # git got this far
            raise RuntimeError("git worktree remove: Permission denied")
        return real(where, *args, **kw)

    monkeypatch.setattr(hy, "git", half)
    text = auto()
    assert "half-removed" in text
    assert "feat/a" in local_branches(fleet.path)


def test_an_orphan_whose_reflog_names_a_commit_reset_away_is_held(fleet, hy):
    tip = fleet.branch("feat/o", "o1")
    wt = add_worktree(fleet, "orphan", "feat/o")
    write_and_commit(wt, "lost.txt", "only the reflog will name this")
    sh(wt, "reset", "-q", "--hard", "HEAD~1")  # back to the PR head: the tip is a PR commit
    sh(fleet.path, "update-ref", "-d", "refs/heads/feat/o")
    fleet.prs["feat/o"] = pr(9, "MERGED", tip)
    item = fleet.survey()[("worktree", ".claude/worktrees/orphan")]
    assert item.group == "review"
    assert "match commit" not in item.reason


def test_a_main_checkout_rebasing_a_branch_is_named_as_such(fleet):
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    conflicting_main(fleet, "a1")
    sh(fleet.path, "checkout", "-q", "feat/a")
    subprocess.run(["git", "-C", str(fleet.path), "rebase", "main"], capture_output=True)
    item = fleet.survey()[("local-branch", "feat/a")]
    assert item.group == "review"
    assert "rebased or bisected in the main checkout" in item.reason


def test_unreadable_bytes_in_a_worktree_state_file_do_not_stop_the_survey(fleet, hy):
    fleet.branch("feat/a", "a1")
    wt = add_worktree(fleet, "a", "feat/a")
    gitdir = Path(sh(wt, "rev-parse", "--absolute-git-dir"))
    (gitdir / "BISECT_START").write_bytes(b"caf\xe9\n")  # not UTF-8
    assert hy.branches_in_use(str(fleet.path)) is not None
    fleet.survey()  # no traceback


# -------------------------------------------------- reflog holds, the deadline, half-removed --


def test_a_reset_away_commit_is_named_in_the_hold(fleet, hy):
    tip = fleet.branch("feat/o", "o1")
    wt = add_worktree(fleet, "orphan", "feat/o")
    write_and_commit(wt, "lost.txt", "only the reflog will name this")
    lost = sh(wt, "rev-parse", "HEAD")
    sh(wt, "reset", "-q", "--hard", "HEAD~1")
    sh(fleet.path, "update-ref", "-d", "refs/heads/feat/o")
    fleet.prs["feat/o"] = pr(9, "MERGED", tip)
    reason = fleet.survey()[("worktree", ".claude/worktrees/orphan")].reason
    assert f"its HEAD reflog names commit {lost[:12]}, which neither PR #9" in reason


def test_an_orphan_whose_reflog_visited_main_still_proves(fleet, hy):
    tip = fleet.branch("feat/o", "o1")
    commit(fleet.path, "later-on-main")
    sh(fleet.path, "push", "-q", "origin", "main")
    wt = add_worktree(fleet, "orphan", "feat/o")
    sh(wt, "checkout", "-q", "--detach", "origin/main")  # the reflog now names a main commit
    sh(wt, "checkout", "-q", "feat/o")
    sh(fleet.path, "update-ref", "-d", "refs/heads/feat/o")
    fleet.prs["feat/o"] = pr(9, "MERGED", tip)
    item = fleet.survey()[("worktree", ".claude/worktrees/orphan")]
    assert item.group == "remove", item.reason


def test_a_squash_pr_proves_an_index_left_at_the_branch_point(fleet, hy):
    fleet.branch("feat/s")  # starts at main's tip: no commit of its own yet
    mover = add_worktree(fleet, "mover", "feat/s")
    stale = share_worktree(fleet, "stale", "feat/s")
    write_and_commit(mover, "s1", "the PR's change")
    head = sh(mover, "rev-parse", "HEAD")
    commit(fleet.path, "squashed")  # main moves on without the PR head
    sh(fleet.path, "push", "-q", "origin", "main")
    fleet.prs["feat/s"] = pr(5, "MERGED", head)
    item = fleet.survey()[("worktree", ".claude/worktrees/stale")]
    assert "stale index: files match commit" in item.reason, item.reason
    assert stale.exists()


def after_the_last_look(hy, monkeypatch, change) -> None:
    """Run CHANGE between the last check of a worktree and its removal."""
    looked = hy.worktree_blockers

    def late(*args, **kw):
        found = looked(*args, **kw)
        if kw.get("look") is False:
            change()
        return found

    monkeypatch.setattr(hy, "worktree_blockers", late)


def test_a_proof_needs_head_on_a_branch(fleet, hy, monkeypatch):
    repo, item, stale = proven_item(fleet, hy, monkeypatch)
    after_the_last_look(  # detached at the same commit
        hy, monkeypatch, lambda: sh(stale, "update-ref", "--no-deref", "HEAD", item.sha)
    )
    with pytest.raises(RuntimeError, match="HEAD moved since the check"):
        hy.execute(repo, item)


def test_a_folder_git_deleted_before_it_was_stopped_counts_as_removed(fleet, hy, monkeypatch):
    tip = fleet.branch("feat/a", "a1")
    wt = add_worktree(fleet, "a", "feat/a")
    real = hy.git

    def folder_only(where, *args, **kw):
        if args[:2] == ("worktree", "remove"):
            shutil.rmtree(wt)  # the git directory is left for a later prune
            raise RuntimeError("git worktree remove: timed out")
        return real(where, *args, **kw)

    monkeypatch.setattr(hy, "git", folder_only)
    repo = hy.Repo("repo", f"{ME}/repo", str(fleet.path))
    item = hy.Item("worktree", "a", "remove", "", sha=tip, path=str(wt), branch="feat/a")
    assert hy.execute(repo, item).startswith("removed worktree `a`")


def test_a_users_own_deletion_is_never_called_half_removed(fleet, hy, monkeypatch):
    tip = fleet.branch("feat/a", "a1")
    wt = add_worktree(fleet, "a", "feat/a")
    real_blockers = hy.worktree_blockers

    def then_user_deletes(*a, **k):
        hold = real_blockers(*a, **k)
        if not k.get("look", True):
            (wt / "a1").unlink()  # a session deletes a file after the last check
        return hold

    monkeypatch.setattr(hy, "worktree_blockers", then_user_deletes)
    repo = hy.Repo("repo", f"{ME}/repo", str(fleet.path))
    item = hy.Item("worktree", "a", "remove", "", sha=tip, path=str(wt), branch="feat/a")
    with pytest.raises(RuntimeError) as stopped:
        hy.execute(repo, item)
    assert not isinstance(stopped.value, hy.NeedsHand)  # git refused; nothing was deleted
    assert "half-removed" not in str(stopped.value)
    assert wt.exists()


def test_a_stopped_detach_that_cannot_be_undone_needs_a_hand(fleet, hy, monkeypatch):
    repo, item, _ = proven_item(fleet, hy, monkeypatch)
    real_rescue = hy.rescue

    def written_then_timed_out(run):
        run()
        raise RuntimeError("git update-ref: timed out")

    at_detach(hy, monkeypatch, written_then_timed_out)
    monkeypatch.setattr(hy, "rescue", lambda cmd: "symbolic-ref" not in cmd and real_rescue(cmd))
    with pytest.raises(hy.NeedsHand, match="HEAD may still be detached"):
        hy.execute(repo, item)


def test_no_delete_starts_past_the_deadline(fleet, hy, monkeypatch):
    tip = fleet.branch("feat/a", "a1")
    wt = add_worktree(fleet, "a", "feat/a")
    repo = hy.Repo("repo", f"{ME}/repo", str(fleet.path))
    item = hy.Item("worktree", "a", "remove", "", sha=tip, path=str(wt), branch="feat/a")
    real_blockers = hy.worktree_blockers

    def then_late(*a, **k):
        hold = real_blockers(*a, **k)
        monkeypatch.setattr(hy, "_deadline", time.time() - 1)
        return hold

    monkeypatch.setattr(hy, "worktree_blockers", then_late)
    with pytest.raises(RuntimeError, match="deadline passed"):
        hy.execute(repo, item)
    monkeypatch.setattr(hy, "_deadline", None)
    assert wt.exists() and (wt / "a1").exists()


# ------------------------------------------ the deadline before any write, put_back reads --


def test_a_deadline_after_the_last_check_leaves_head_on_its_branch(fleet, hy, monkeypatch):
    repo, item, stale = proven_item(fleet, hy, monkeypatch)
    real = hy.worktree_blockers

    def then_late(*a, **k):
        hold = real(*a, **k)
        monkeypatch.setattr(hy, "_deadline", time.time() - 1)
        return hold

    monkeypatch.setattr(hy, "worktree_blockers", then_late)
    with pytest.raises(RuntimeError, match="deadline passed"):
        hy.execute(repo, item)
    monkeypatch.setattr(hy, "_deadline", None)
    assert sh(stale, "symbolic-ref", "HEAD") == "refs/heads/feat/s"


def test_apply_lets_a_started_delete_run_to_its_end(fleet, hy, tmp_path, monkeypatch):
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    add_worktree(fleet, "a", "feat/a")
    calls = spy_runs(hy, monkeypatch)
    assert hy.apply(fleet.plan(tmp_path)) == 0
    deletes = [kw for c, kw in calls if "worktree" in c and "remove" in c]
    assert deletes and all(kw["timeout"] is None for kw in deletes)


@pytest.mark.parametrize(
    ("damage", "said"),
    [("unlink", "cannot be read"), ("empty", "is empty")],
)
def test_an_orphan_whose_reflog_cannot_be_checked_is_held_and_says_why(fleet, hy, damage, said):
    tip = fleet.branch("feat/o", "o1")
    wt = add_worktree(fleet, "orphan", "feat/o")
    log = Path(sh(wt, "rev-parse", "--absolute-git-dir")) / "logs" / "HEAD"
    sh(fleet.path, "update-ref", "-d", "refs/heads/feat/o")
    if damage == "unlink":
        log.unlink()
    else:
        log.write_text("")
    fleet.prs["feat/o"] = pr(9, "MERGED", tip)
    item = fleet.survey()[("worktree", ".claude/worktrees/orphan")]
    assert item.group == "review"
    assert f"its HEAD reflog, the last record of its deleted branch, {said}" in item.reason


def test_a_commit_another_branch_holds_is_not_called_lost(fleet, hy):
    tip = fleet.branch("feat/o", "o1")
    wt = add_worktree(fleet, "orphan", "feat/o")
    write_and_commit(wt, "kept.txt", "a branch keeps this")
    sh(wt, "branch", "keeper")  # another local branch still names the commit
    sh(wt, "reset", "-q", "--hard", "HEAD~1")
    sh(fleet.path, "update-ref", "-d", "refs/heads/feat/o")
    fleet.prs["feat/o"] = pr(9, "MERGED", tip)
    item = fleet.survey()[("worktree", ".claude/worktrees/orphan")]
    assert item.group == "remove", item.reason


def test_a_put_back_that_cannot_read_head_needs_a_hand(fleet, hy, monkeypatch):
    repo, item, _ = proven_item(fleet, hy, monkeypatch)
    real_out, real_git = hy.rescue_out, hy.git
    reads = []

    def blind(cmd):  # put_back's HEAD read fails
        if "--symbolic-full-name" in cmd:
            reads.append(cmd)
            return None
        return real_out(cmd)

    def refused(where, *args, **kw):
        if args[:2] == ("worktree", "remove"):
            raise RuntimeError("git worktree remove: refused")
        return real_git(where, *args, **kw)

    monkeypatch.setattr(hy, "rescue_out", blind)
    monkeypatch.setattr(hy, "git", refused)
    with pytest.raises(hy.NeedsHand, match="HEAD may still be detached"):
        hy.execute(repo, item)


@pytest.mark.parametrize(
    ("path", "entry"),
    [
        ("/r/.git/objects", "/r/.git/objects"),
        ("/a:b/.git/objects", '"/a:b/.git/objects"'),
        ('/q"x:/objects', '"/q\\"x:/objects"'),
    ],
)
def test_an_alternate_path_with_the_separator_is_quoted(hy, path, entry):
    assert hy.alternate(path) == entry


def test_a_stop_that_cannot_even_be_checked_needs_a_hand(fleet, hy, monkeypatch):
    repo, item, _ = proven_item(fleet, hy, monkeypatch)
    real = hy.git

    def refused(where, *args, **kw):
        if args[:2] == ("worktree", "remove"):
            raise RuntimeError("git worktree remove: refused")
        return real(where, *args, **kw)

    def broken(*a):
        raise ValueError("cannot read HEAD")

    monkeypatch.setattr(hy, "git", refused)
    monkeypatch.setattr(hy, "put_back", broken)
    with pytest.raises(hy.NeedsHand, match="cannot be checked"):
        hy.execute(repo, item)


# -------------------------------------------------- submodules, prune order, reflog keepers --


@pytest.mark.parametrize("state", ["unpopulated", "populated", "modules"])
def test_a_proof_follows_gits_own_submodule_rule(fleet, hy, state):
    base = sh(fleet.path, "rev-parse", "main")
    sh(fleet.path, "checkout", "-q", "-b", "feat/s", "main")
    sh(fleet.path, "update-index", "--add", "--cacheinfo", f"160000,{base},sub")
    sh(fleet.path, "commit", "-q", "-m", "a submodule")  # the PR's first commit has a gitlink
    sh(fleet.path, "checkout", "-q", "main")
    stale = add_worktree(fleet, "stale", "feat/s")
    mover = share_worktree(fleet, "mover", "feat/s")
    write_and_commit(mover, "s2", "the PR's second commit")
    head = sh(mover, "rev-parse", "HEAD")
    if state == "populated":  # a checked-out submodule at the gitlink's commit
        subprocess.run(["git", "clone", "-q", str(fleet.path), str(stale / "sub")], check=True)
        sh(stale / "sub", "checkout", "-q", "--detach", base)
    elif state == "modules":
        (Path(sh(stale, "rev-parse", "--absolute-git-dir")) / "modules").mkdir()
    fleet.prs["feat/s"] = pr(5, "MERGED", head)
    hold = hy.worktree_blockers(str(stale), [], [], "feat/s", 5, head, "origin/main")
    assert bool(hold.proof) is (state == "unpopulated")  # git removes an empty gitlink folder


def test_auto_keeps_a_branch_a_gone_sibling_still_has(fleet, auto):
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    live = add_worktree(fleet, "a1", "feat/a")
    shutil.rmtree(share_worktree(fleet, "z-gone", "feat/a"))
    text = auto()
    assert not live.exists()
    assert "feat/a" in local_branches(fleet.path)
    assert "still uses" in text


def test_a_reflog_naming_too_many_commits_is_held_and_says_so(fleet, hy, monkeypatch):
    _, tip = orphan(fleet)
    monkeypatch.setattr(hy, "REFLOG_CAP", 0)
    fleet.prs["feat/o"] = pr(9, "MERGED", tip)
    item = fleet.survey()[("worktree", ".claude/worktrees/orphan")]
    assert item.group == "review"
    assert "too many to check" in item.reason


def test_a_commit_only_a_tag_or_remote_branch_holds_is_kept(fleet, hy):
    for keeper in ("tag", "remote"):
        tip = fleet.branch(f"feat/{keeper}", "o1" + keeper)
        wt = add_worktree(fleet, keeper, f"feat/{keeper}")
        write_and_commit(wt, f"{keeper}.txt", "held elsewhere")
        if keeper == "tag":
            sh(wt, "tag", "keep-me")
        else:
            sh(wt, "push", "-q", "origin", f"HEAD:refs/heads/keep-{keeper}")
            sh(fleet.path, "fetch", "-q", "origin")
        sh(wt, "reset", "-q", "--hard", "HEAD~1")
        sh(fleet.path, "update-ref", "-d", f"refs/heads/feat/{keeper}")
        fleet.prs[f"feat/{keeper}"] = pr(9, "MERGED", tip)
    items = fleet.survey()
    assert items[("worktree", ".claude/worktrees/tag")].group == "remove"
    assert items[("worktree", ".claude/worktrees/remote")].group == "remove"


def test_the_proof_works_in_a_repo_whose_path_holds_a_colon(tmp_path, hy, fleet):
    repo = tmp_path / "a:b" / "repo"
    repo.parent.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    commit(repo, "base")
    wt = repo.parent / "wt"
    sh(repo, "worktree", "add", "-q", "-b", "feat", str(wt))
    write_and_commit(wt, "f", "one")
    (wt / "f").write_text("two")
    sh(wt, "add", "f")
    expected = sh(wt, "write-tree")
    sh(wt, "read-tree", "HEAD")
    (wt / "f").write_text("two")
    sh(wt, "add", "f")
    assert hy.index_tree(str(wt)) == expected


def test_an_unreadable_index_counts_as_holding_a_submodule(fleet, hy, monkeypatch):
    fleet.branch("feat/a", "a1")
    wt = add_worktree(fleet, "a", "feat/a")
    real = hy._git_ok
    monkeypatch.setattr(
        hy, "_git_ok", lambda path, *args: None if "ls-files" in args else real(path, *args)
    )
    assert hy.has_submodule(str(wt))


def test_a_switch_to_another_branch_at_the_same_commit_stops_the_removal(fleet, hy, monkeypatch):
    repo, item, stale = proven_item(fleet, hy, monkeypatch)
    after_the_last_look(  # same commit, another branch
        hy, monkeypatch, lambda: sh(stale, "switch", "-q", "-c", "other")
    )
    with pytest.raises(RuntimeError, match="HEAD moved since the check"):
        hy.execute(repo, item)
    assert sh(stale, "symbolic-ref", "HEAD") == "refs/heads/other"
    assert stale.exists()


def test_an_attached_proof_ignores_reflog_only_commits_as_the_plain_path_does(fleet, hy):
    # Every removal path drops the reflogs of an attached branch alike (one guard for all of
    # them is a separate change); a check on the proven path alone would hold every amended
    # or rebased PR branch.
    _, stale, head = moved_under(fleet, "feat/s", "s1")
    older = sh(fleet.path, "rev-parse", f"{head}~1")
    write_and_commit(stale, "x.txt", "committed in the stale worktree, never pushed")
    sh(stale, "reset", "-q", "--soft", head)
    sh(stale, "read-tree", "-u", "--reset", older)
    assert hy.staged_only(sh(stale, "status", "--porcelain").splitlines())
    fleet.prs["feat/s"] = pr(5, "MERGED", head)
    hold = hy.worktree_blockers(str(stale), [], [], "feat/s", 5, head, "origin/main")
    assert hold.proof == older


def test_an_orphan_held_for_a_submodule_says_so(fleet, hy):
    _, tip = orphan(fleet)
    (fleet.path / ".git" / "worktrees" / "orphan" / "modules").mkdir()
    fleet.prs["feat/o"] = pr(9, "MERGED", tip)
    item = fleet.survey()[("worktree", ".claude/worktrees/orphan")]
    assert item.group == "review"
    assert "it holds a submodule" in item.reason


@pytest.mark.parametrize(
    ("dot_git", "expected"),
    [("dir", True), ("good-file", True), ("dangling-file", False), ("none", False)],
)
def test_a_gitlink_counts_as_populated_only_as_git_counts_it(hy, tmp_path, dot_git, expected):
    folder = tmp_path / "sub"
    folder.mkdir()
    (tmp_path / "real-gitdir").mkdir()
    if dot_git == "dir":
        (folder / ".git").mkdir()
    elif dot_git == "good-file":
        (folder / ".git").write_text("gitdir: ../real-gitdir\n")
    elif dot_git == "dangling-file":
        (folder / ".git").write_text("gitdir: ../nowhere\n")
    assert hy.populated(str(folder)) is expected


def test_a_symlinked_roster_path_still_names_the_main_checkout(fleet, hy, tmp_path):
    link = tmp_path / "linked"
    link.symlink_to(fleet.path)
    use = {"refs/heads/x": [str(fleet.path)]}
    assert hy.users_of(use, "refs/heads/x", str(link)) == ["the main checkout"]


def test_a_branch_delete_git_refuses_for_another_reason_says_it(fleet, hy, monkeypatch):
    tip = fleet.branch("feat/a", "a1")
    wt = add_worktree(fleet, "a", "feat/a")
    real = hy.sp

    def locked(cmd, *a, **kw):
        if "update-ref" in cmd and "-d" in cmd:
            return subprocess.CompletedProcess(cmd, 1, "", "fatal: cannot lock ref: File exists")
        return real(cmd, *a, **kw)

    monkeypatch.setattr(hy, "sp", locked)
    repo = hy.Repo("repo", f"{ME}/repo", str(fleet.path))
    item = hy.Item("worktree", "a", "remove", "", sha=tip, path=str(wt), branch="feat/a")
    assert hy.execute(repo, item).endswith(
        "kept branch `feat/a`, fatal: cannot lock ref: File exists"
    )


def test_apply_reports_an_os_error_and_carries_on(fleet, hy, tmp_path, monkeypatch, capsys):
    fleet.prs["feat/a"] = pr(1, "MERGED", fleet.branch("feat/a", "a1"))
    fleet.prs["feat/b"] = pr(2, "MERGED", fleet.branch("feat/b", "b1"))
    plan = fleet.plan(tmp_path)
    tried = []

    def flaky(repo, item):
        tried.append(item.name)
        if len(tried) == 1:
            raise OSError("No space left on device")
        return f"removed {item.kind} `{item.name}`"

    monkeypatch.setattr(hy, "execute", flaky)
    assert hy.apply(plan) == 1
    assert len(tried) == 2
    assert "No space left on device" in capsys.readouterr().out


def test_a_partial_clone_never_proves(fleet, hy, tmp_path):
    origin = fleet.path.parent / "origin.git"
    sh(origin, "config", "uploadpack.allowFilter", "true")
    fleet.branch("feat/s", "s1")
    sh(fleet.path, "push", "-q", "origin", "feat/s")
    partial = tmp_path / "partial"
    subprocess.run(
        ["git", "clone", "-q", "--filter=blob:none", f"file://{origin}", str(partial)], check=True
    )
    assert hy.promisor(str(partial))  # git wrote remote.origin.promisor, not extensions.*
    wt = partial / "wt"
    sh(partial, "worktree", "add", "-q", str(wt), "origin/feat/s")
    (wt / "s1").write_text("staged")
    sh(wt, "add", "s1")
    assert hy.index_tree(str(wt)) == ""
    assert not hy.promisor(str(fleet.path))
    assert hy.index_tree(str(fleet.path)) == sh(fleet.path, "rev-parse", "main^{tree}")


def test_an_orphan_whose_detach_was_refused_is_retried_not_handed_over(fleet, hy, monkeypatch):
    wt, tip = orphan(fleet)
    monkeypatch.setattr(hy, "worktree_blockers", lambda *a, **k: hy.Hold([], tip, ""))
    at_detach(hy, monkeypatch, lambda run: subprocess.CompletedProcess([], 1, "", "refused"))
    repo = hy.Repo("repo", f"{ME}/repo", str(fleet.path))
    item = hy.Item("worktree", "orphan", "remove", "", sha="0" * 40, path=str(wt), branch="feat/o")
    with pytest.raises(RuntimeError) as stopped:
        hy.execute(repo, item)
    assert not isinstance(stopped.value, hy.NeedsHand)  # nothing was detached
    assert wt.exists()


# --------------------------------------------------- answers git leaves something out of --

NOWHERE = "1234567890123456789012345678901234567890"  # no object has this name


def git_file(fleet, name: str, text: str = "") -> None:
    at = fleet.path / ".git" / name
    at.parent.mkdir(parents=True, exist_ok=True)
    at.write_text(text)


def in_packed_refs(fleet, change: Callable[[str], str]) -> None:
    sh(fleet.path, "pack-refs", "--all")
    at = fleet.path / ".git" / "packed-refs"
    at.write_text(change(at.read_text()))


def closed(fleet, folder: str) -> None:
    if os.geteuid() == 0:
        pytest.skip("root may read anything")
    (fleet.path / ".git" / folder).chmod(0)


def to_reftable(fleet) -> None:
    sh(fleet.path, "worktree", "remove", str(fleet.wt))  # git migrates no repo that has one
    sh(fleet.path, "refs", "migrate", "--ref-format=reftable")
    add_worktree(fleet, "a", "feat/a")


def without_its_tables(fleet, whose: str, gone: bool) -> None:
    to_reftable(fleet)
    tables = fleet.path / ".git" / whose / "reftable/tables.list"
    tables.unlink() if gone else tables.write_text("")


def without_its_commit(fleet, form: str) -> None:
    if form == "reftable":
        to_reftable(fleet)
    tip = sh(fleet.path, "rev-parse", "gone")
    (fleet.path / ".git/objects" / tip[:2] / tip[2:]).unlink()


def record(fleet, name: str, text: str) -> None:
    add_worktree(fleet, "g", "gone")
    git_file(fleet, f"worktrees/g/{name}", text)


BROKEN = "warning: ignoring broken ref refs/"
DAMAGE: dict[str, tuple[Callable, str]] = {
    **{
        f"{what} {how}": (lambda f, ref=ref, text=text: git_file(f, ref, text), BROKEN + ref[5:])
        for what, ref in {
            "branch": "refs/heads/gone",
            "branch of origin": "refs/remotes/origin/gone",
            "tag": "refs/tags/v1",
            "stash": "refs/stash",
        }.items()
        for how, text in {"empty": "", "cut": "1234567\n", "zeros": "0" * 40 + "\n"}.items()
    },
    "branch unreadable": (lambda f: closed(f, "refs/heads/gone"), BROKEN + "heads/gone"),
    "branch with a bad name": (
        lambda f: git_file(f, "refs/heads/a..b", sh(f.path, "rev-parse", "main")),
        "warning: ignoring ref with broken name refs/heads/a..b",
    ),
    "branch without its commit": (
        lambda f: without_its_commit(f, "files"),
        "for refs/heads/gone",
    ),
    "reftable branch without its commit": (
        lambda f: without_its_commit(f, "reftable"),
        "for refs/heads/gone",
    ),
    "tag of no object": (
        lambda f: git_file(f, "refs/tags/v1", NOWHERE + "\n"),
        f"missing object {NOWHERE} for refs/tags/v1",
    ),
    "packed line cut": (
        lambda f: in_packed_refs(f, lambda s: re.sub(r"\w{40}( refs/heads/gone)", r"1234567\1", s)),
        "unexpected line in .git/packed-refs",
    ),
    "packed-refs cut": (
        lambda f: in_packed_refs(f, lambda s: s[:-4]),
        "unterminated line in .git/packed-refs",
    ),
    "packed-refs empty": (lambda f: in_packed_refs(f, lambda s: ""), "packed-refs is empty"),
    "packed-refs gone": (
        lambda f: (in_packed_refs(f, str), (f.path / ".git/packed-refs").unlink()),
        "refs/heads/feat/a is gone, but its log is not: ",
    ),
    "packed-refs only a header": (
        lambda f: in_packed_refs(f, lambda s: s.splitlines(keepends=True)[0]),
        "refs/heads/feat/a is gone, but its log is not: ",
    ),
    "packed-refs cut at a line end": (
        lambda f: in_packed_refs(f, lambda s: s.partition("refs/heads/feat/b\n")[0][:-41]),
        "refs/heads/feat/b is gone, but its log is not: ",
    ),
    "logs unreadable": (lambda f: closed(f, "logs/refs/heads/feat"), "Permission denied: "),
    "folder unreadable": (
        lambda f: (sh(f.path, "branch", "sub/x"), closed(f, "refs/heads/sub")),
        "Permission denied: ",
    ),
    "worktrees unreadable": (lambda f: closed(f, "worktrees"), "Permission denied: "),
    "HEAD of a worktree empty": (
        lambda f: record(f, "HEAD", ""),
        "git cannot tell what the worktree ",
    ),
    "HEAD of a worktree cut within the name": (
        lambda f: git_file(f, "worktrees/a/HEAD", "ref: refs/heads/fe"),
        "worktrees/a/HEAD is cut short",
    ),
    "gitdir of a worktree full of NULs": (
        lambda f: record(f, "gitdir", "\0" * 30),
        "worktrees/g does not say where its worktree is",
    ),
    "branch lost beside one that differs by case": (
        lambda f: (
            sh(f.path, "branch", "Case/y"),
            sh(f.path, "branch", "case/y"),
            (f.path / ".git/refs/heads/Case/y").unlink(),
        ),
        "refs/heads/Case/y is gone, but its log is not: ",
    ),
    "branch lost whose log expired": (
        lambda f: (
            git_file(f, "logs/refs/heads/feat/b"),
            (f.path / ".git/refs/heads/feat/b").unlink(),
        ),
        "refs/heads/feat/b is gone, but its log is not: ",
    ),
    "HEAD of a worktree gone": (
        lambda f: (f.path / ".git/worktrees/a/HEAD").unlink(),
        "git cannot tell what the worktree ",
    ),
    "HEAD of a worktree zeros": (
        lambda f: git_file(f, "worktrees/a/HEAD", "0" * 40 + "\n"),
        "git cannot tell what the worktree ",
    ),
    **{
        f"reftable list of {'a worktree' if whose else 'the repo'} {'gone' if gone else 'empty'}": (
            lambda f, whose=whose, gone=gone: without_its_tables(f, whose, gone),
            "git cannot tell what the worktree ",
        )
        for whose in ("", "worktrees/a")
        for gone in (True, False)
    },
    "gitdir of a worktree empty": (
        lambda f: record(f, "gitdir", ""),
        "worktrees/g does not say where its worktree is",
    ),
}


@pytest.fixture
def finished(fleet):
    """A worktree and a branch that would go, and the branch `gone`, on origin too, to damage."""
    for n, name in enumerate(("feat/a", "feat/b"), 1):
        fleet.prs[name] = pr(n, "MERGED", fleet.branch(name, f"f{n}"))
    fleet.wt = add_worktree(fleet, "a", "feat/a")
    fleet.branch("gone", "g1")
    sh(fleet.path, "push", "-q", "origin", "gone")
    yield fleet
    # so that pytest can delete them
    for folder in (
        "refs/heads/sub",
        "logs/refs/heads/feat",
        "worktrees",
        "worktrees/a/refs/worktree",
    ):
        if (at := fleet.path / ".git" / folder).exists():
            at.chmod(0o755)


@pytest.mark.parametrize("case", DAMAGE)
def test_a_repo_git_leaves_something_out_of_is_unread_and_loses_nothing(
    finished, hy, auto, tmp_path, capsys, case
):
    items = finished.survey()
    assert items[("worktree", ".claude/worktrees/a")].group == "remove"
    assert items[("local-branch", "feat/b")].group == "remove"
    plan = finished.plan(tmp_path)
    damage, words = DAMAGE[case]
    damage(finished)

    def refs() -> list[tuple[Path, int]]:
        kept = (finished.path / ".git").rglob("*ref*/**/*")
        return sorted((p, p.stat().st_size) for p in kept if p.is_file())

    before = refs()
    for fetch in (True, False):
        (repo,) = hy.survey(hy.load_sisters([])[0], ME, fetch=fetch)
        assert words in repo.error
        assert not repo.items
        assert not repo.away, "--auto would not name it"
        assert words in hy.report([repo])
    assert hy.apply(plan) == 1
    assert "repo: skipped, " in capsys.readouterr().out
    text = auto()
    assert "this repo cannot be read (1)" in text
    assert "Removed" not in text
    assert finished.wt.exists()
    assert before
    assert refs() == before


@pytest.mark.parametrize(
    "noise",
    [
        "dangling origin/HEAD",
        "dangling alias",
        "a lock left",
        "ambiguous",
        "empty ORIG_HEAD",
        "dangling alias with a log",
        "a deleted branch",
        "a log of no ref",
        "all packed",
        "a stray file by the worktrees",
    ],
)
def test_what_takes_no_ref_out_of_an_answer_leaves_the_repo_read(finished, hy, noise):
    if noise == "dangling origin/HEAD":
        git_file(finished, "refs/remotes/origin/HEAD", "ref: refs/remotes/origin/old\n")
    elif noise == "dangling alias":
        git_file(finished, "refs/heads/alias", "ref: refs/heads/old\n")
    elif noise == "dangling alias with a log":
        sh(finished.path, "branch", "alias", "main")
        sh(finished.path, "symbolic-ref", "refs/heads/alias", "refs/heads/old")
        assert (finished.path / ".git/logs/refs/heads/alias").exists()
    elif noise == "a deleted branch":
        for name in ("feat/c", "old"):
            sh(finished.path, "branch", name, "main")
            sh(finished.path, "branch", "-D", name)
    elif noise == "a log of no ref":
        git_file(finished, "logs/refs/heads/.DS_Store", "x")
    elif noise == "a stray file by the worktrees":
        git_file(finished, "worktrees/.DS_Store", "x")
    elif noise == "all packed":
        sh(finished.path, "pack-refs", "--all")
    elif noise == "a lock left":
        git_file(finished, "refs/heads/gone.lock")
    elif noise == "empty ORIG_HEAD":
        git_file(finished, "ORIG_HEAD")
    else:
        sh(finished.path, "tag", "feat/b", "main")
        sh(finished.path, "tag", "origin/main", "gone")
    for items in surveys(finished, hy):
        assert items[("worktree", ".claude/worktrees/a")].group == "remove"
        assert items[("local-branch", "feat/b")].group == "remove"
        assert items[("local-branch", "gone")].group == "review"


@pytest.mark.parametrize("ref", ["refs/worktree/mine", "refs/bisect/bad", "a closed folder"])
def test_a_broken_ref_of_its_own_holds_the_worktree(finished, hy, auto, ref):
    """It is in nobody else's answer, so the rest of the repo is read."""
    if ref == "a closed folder":
        git_file(finished, "worktrees/a/refs/worktree/mine", sh(finished.path, "rev-parse", "main"))
        closed(finished, "worktrees/a/refs/worktree")
        words = "Permission denied: "
    else:
        git_file(finished, f"worktrees/a/{ref}")
        words = f"warning: ignoring broken ref {ref}"
    for items in surveys(finished, hy):
        item = items[("worktree", ".claude/worktrees/a")]
        assert (item.group, item.left) == ("review", "held")
        assert words in item.reason
    assert words in auto()
    assert finished.wt.exists()
    assert "feat/b" not in local_branches(finished.path)


@pytest.mark.parametrize("raw", [False, True])
@pytest.mark.parametrize("code", [0, 1])
def test_a_read_whose_answer_is_not_whole_is_no_answer(hy, monkeypatch, raw, code):
    names = "abcde"
    said = "".join(f"warning: ignoring broken ref refs/heads/{n}\n" for n in names)
    said = f"hint: x\n{said}{said}warning: ignoring dangling symref refs/heads/z\n"
    done = subprocess.CompletedProcess([], code, "", said.encode() if raw else said)
    monkeypatch.setattr(hy.subprocess, "run", lambda *a, **k: done)
    with pytest.raises(hy.Unread) as raised:
        hy.sp(["git", "-C", "/r", "for-each-ref"], raw=raw)
    text = str(raised.value)
    assert text.startswith("not fully read: git says `warning: ignoring broken ref refs/heads/a; ")
    assert text.count("ignoring") == 3
    assert text.endswith("refs/heads/c; and 2 more`")
    # These did what they did, and say so by their exit code.
    assert hy.sp(["git", "-C", "/r", "update-ref", "-d", "refs/heads/x"], raw=raw) is done
    assert hy.sp(["git", "-C", "/r", "push", "origin", ":x"], raw=raw) is done
    assert hy.sp(["git", "-C", "/r", "worktree", "remove", "w"], raw=raw, finish=True) is done
    assert hy.sp(["git", "-C", "/r", "symbolic-ref", "HEAD"], raw=raw, rescue=True) is done
    assert hy.sp(["gh", "pr", "list"], raw=raw) is done


def test_a_tag_that_breaks_after_the_survey_stops_the_removal(finished, hy):
    (repo,) = hy.survey(hy.load_sisters([])[0], ME)
    git_file(finished, "refs/tags/v1")
    for item in (i for i in repo.items if i.group == "remove"):
        with pytest.raises(hy.NeedsHand, match="ignoring broken ref refs/tags/v1"):
            hy.execute(repo, item)
    assert finished.wt.exists()
    assert {"feat/a", "feat/b"} <= local_branches(finished.path)


def test_the_log_of_a_branch_whose_commit_is_gone_is_read(finished, hy):
    path = str(finished.path)
    main, tip = sh(finished.path, "rev-parse", "main"), sh(finished.path, "rev-parse", "gone")
    git_file(finished, "refs/heads/gone", NOWHERE + "\n")
    assert hy.branch_log(path, "refs/heads/gone") == {main, tip}
    assert hy.branch_log(path, "refs/heads/never") == set()
    assert hy.branch_log(path, "refs/heads/feat") == set(), "a folder of branches is none"


def test_a_partial_clone_is_read_although_a_tag_names_what_it_lacks(fleet, hy, tmp_path):
    origin, partial = tmp_path / "origin.git", tmp_path / "partial"
    sh(origin, "config", "uploadpack.allowFilter", "true")
    clone = ["git", "clone", "-q", "--filter=blob:none", "--no-checkout", f"file://{origin}"]
    subprocess.run([*clone, str(partial)], check=True)
    blob = sh(partial, "rev-parse", "main:base")
    (partial / ".git/refs/tags/a-file").write_text(blob + "\n")
    there = every_file(partial / ".git/objects")
    hy.check_refs(str(partial))
    assert every_file(partial / ".git/objects") == there, "it asked origin for the object"


def test_gits_words_are_english_and_lsofs_paths_stay_as_they_are(hy, monkeypatch):
    monkeypatch.setenv("LC_ALL", "de_DE.UTF-8")
    calls = spy_runs(hy, monkeypatch)
    hy.sp(["git", "--version"])
    hy.sp(["true"])  # lsof, asked in C, writes a letter such as an e acute as an escape
    assert [kw["env"]["LC_ALL"] for _, kw in calls] == ["C", "de_DE.UTF-8"]


def test_a_folder_of_refs_that_goes_while_it_is_read_is_no_damage(finished, hy, monkeypatch):
    """Git deletes the folder of a branch's name with its last branch."""

    def walk(top, onerror):
        onerror(FileNotFoundError(2, "No such file or directory", f"{top}/heads/feat"))
        return iter(())

    monkeypatch.setattr(hy.os, "walk", walk)
    hy.readable_refs(str(finished.path / ".git"))


def test_the_worktrees_of_a_bare_repo_are_read(finished, hy, tmp_path):
    bare = tmp_path / "origin.git"
    sh(bare, "worktree", "add", "-q", "--detach", str(tmp_path / "of-bare"), "main")
    first, second = hy.worktrees(str(bare))
    assert "bare" in first
    assert "detached" in second


def test_a_branch_deleted_while_the_refs_are_read_is_no_damage(finished, hy, monkeypatch):
    log = str(finished.path / ".git/logs/refs/heads/just-now")
    monkeypatch.setattr(hy, "files_under", lambda folder: [log])
    hy.check_refs(str(finished.path))


@pytest.mark.parametrize("object_format", ["sha1", "sha256"])
@pytest.mark.parametrize("ref_format", ["files", "reftable"])
def test_a_branch_with_no_commit_yet_is_no_lost_head(
    finished, hy, tmp_path, object_format, ref_format
):
    repo, unborn, detached = tmp_path / "new", tmp_path / "unborn", tmp_path / "detached"
    make = ["git", "init", "-q", f"--object-format={object_format}", f"--ref-format={ref_format}"]
    subprocess.run([*make, str(repo)], check=True)
    assert "branch" in hy.worktrees(str(repo))[0]
    sh(repo, "commit", "-q", "--allow-empty", "-m", "first")
    sh(repo, "worktree", "add", "-q", "--orphan", "-b", "later", str(unborn))
    sh(repo, "worktree", "add", "-q", "--detach", str(detached))
    assert len(hy.worktrees(str(repo))) == 3
    lost = "HEAD" if ref_format == "files" else "reftable/tables.list"
    (repo / ".git/worktrees/detached" / lost).unlink()
    with pytest.raises(hy.Unread, match=r"what the worktree .*detached has checked out"):
        hy.worktrees(str(repo))


def test_a_broken_ref_of_a_repo_it_borrows_from_is_named_by_auto(finished, hy, auto, tmp_path):
    lender, other = tmp_path / "lender", tmp_path / "other"
    for clone in (lender, other):
        subprocess.run(["git", "clone", "-q", str(tmp_path / "origin.git"), str(clone)], check=True)
    commit(other, "news")
    sh(other, "push", "-q", "origin", "HEAD:news")  # a commit to fetch that the lender lacks
    git_file(SimpleNamespace(path=lender), "refs/heads/theirs")
    git_file(finished, "objects/info/alternates", f"{lender}/.git/objects\n")
    text = auto()
    assert "this repo cannot be read (1)" in text
    assert "broken ref refs/heads/theirs`, perhaps of a repo this one borrows objects from" in text
    assert finished.wt.exists()


def test_a_worktree_with_a_commit_but_no_word_on_its_branch_is_unread(finished, hy, monkeypatch):
    tip = sh(finished.path, "rev-parse", "main")
    monkeypatch.setattr(hy, "git", lambda *args: f"worktree {finished.wt}\nHEAD {tip}\n")
    with pytest.raises(hy.Unread, match="cannot tell what the worktree"):
        hy.worktrees(str(finished.path))


def test_a_disk_that_ignores_case_may_keep_a_log_in_a_folder_of_another_name(finished, hy):
    sh(finished.path, "branch", "Case/x")
    sh(finished.path, "pack-refs", "--all")
    # what such a disk does: `case` is `Case`, where the log of the new branch lands
    (finished.path / ".git/logs/refs/heads/case").symlink_to("Case")
    sh(finished.path, "branch", "case/y")
    assert (finished.path / ".git/logs/refs/heads/Case/y").is_file()
    hy.check_refs(str(finished.path))


def test_a_branch_made_while_the_refs_are_read_is_no_damage(finished, hy, monkeypatch):
    real = hy.git

    def then_a_branch(path, *args):
        said = real(path, *args)
        if args[0] == "for-each-ref":
            sh(finished.path, "branch", "just-now")
        return said

    monkeypatch.setattr(hy, "git", then_a_branch)
    hy.check_refs(str(finished.path))
    assert (finished.path / ".git/logs/refs/heads/just-now").is_file()


def test_the_empty_log_of_a_branch_with_no_commit_yet_is_no_damage(finished, hy):
    sh(finished.path, "config", "core.logAllRefUpdates", "false")
    sh(finished.wt, "checkout", "-q", "--orphan", "later", "-l")
    assert not (finished.path / ".git/logs/refs/heads/later").stat().st_size
    hy.check_refs(str(finished.path))
    git_file(finished, "logs/refs/heads/later", "a commit was here")
    with pytest.raises(hy.Unread, match="refs/heads/later is gone"):
        hy.check_refs(str(finished.path))


@pytest.mark.parametrize("text", ["ref: refs/heads/feat/a", "ref: refs/heads/later\n"])
def test_a_head_that_names_a_whole_branch_is_no_cut_one(finished, hy, text):
    sh(finished.wt, "checkout", "-q", "--orphan", "later")
    git_file(finished, "worktrees/a/HEAD", text)
    assert len(hy.worktrees(str(finished.path))) == 2
