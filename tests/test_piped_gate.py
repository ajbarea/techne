"""block_piped_gate: the guard refuses a line when, and only when, a pipe hides a failed check.

Each line is judged by the guard as Claude Code runs it, then run by bash twice with a check that
fails and stubs for git and gh that write down their calls: as written, and with pipefail on. The
pipe hid the failure when the write happened in the first run and not in the second.
"""

from __future__ import annotations

import os
import pathlib
import subprocess

import pytest
from test_git_guards import _git, denied, run_hook

PIPED = "block_piped_gate"
WRITES = ("git commit", "git push", "gh pr merge", "gh -R o/r pr merge")
ACTS = "commit push pull merge rebase am cherry-pick revert apply fsck bisect verify-tag"
ACTS = f"{ACTS} verify-commit".split()
BIN = {
    "check": "#!/bin/sh\necho failed\nexit 1\n",
    "git": '#!/bin/sh\necho "git $*" >>"$CALLS"\n[ -z "$FAIL" ] || exit 1\n',
    "gh": '#!/bin/sh\necho "gh $*" >>"$CALLS"\n[ "$2 $3" != "checks 3" ] && '
    '[ "$2" != watch ] && [ "$4" != --exit-status ]\n',
    "make": "#!/bin/sh\necho made\n",
}


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "repo"
    r.mkdir()
    _git(r, "init", "-q")
    (r / "a").write_text("a|b\n")
    (tmp_path / "bin").mkdir()
    for name, body in BIN.items():
        (tmp_path / "bin" / name).write_text(body)
        (tmp_path / "bin" / name).chmod(0o755)
    return r


def writes(repo: pathlib.Path, line: str, *options: str) -> list[str]:
    """The commits, pushes and merges bash reaches in LINE."""
    calls = repo.parent / "calls"
    calls.unlink(missing_ok=True)
    env = {**os.environ, "PATH": f"{repo.parent / 'bin'}:{os.environ['PATH']}", "CALLS": str(calls)}
    env.pop("SHELLOPTS", None)
    subprocess.run(
        ["bash", *options, "-c", line], cwd=repo, env=env, capture_output=True, check=False
    )
    ran = calls.read_text().splitlines() if calls.exists() else []
    return [c for c in ran if c.startswith(WRITES)]


HIDDEN = [
    "check | tail -3 && git commit -m x",
    "check 2>&1 | tail -3 && git push",
    "check |& tail && gh pr merge 3 --squash",
    "check | tail && gh -R o/r pr merge 3",
    "check | tail &&\n git commit -m x",
    "check | grep -v warn | cat && git commit -m x",
    "make lint && check | tail && git commit -m x",
    "check | tail && git add -A && git commit -m x",
    "check | tail && { git add -A; git commit -m x; }",
    "check | tail && (git push)",
    "(cd . && check | tail) && git commit -m x",
    "{ check | tail; } && git commit -m x",
    "(cd . && check) | tail && git commit -m x",
    "{ check; } 2>&1 | tail && git commit -m x",
    "for t in a b; do check $t; done | tail && git commit -m x",
    "for t in a b; do check $t | tail && git commit -m x; done",
    "if true; then check | tail && git commit -m x; fi",
    "case a in a) check | tail && git commit -m x ;; esac",
    "timeout 60 check | tail && git commit -m x",
    "time check | tail && git commit -m x",
    "FOO=1 check | tail && FOO=1 git commit -m x",
    "out=$(check | tail) && git commit -m x",
    "t() { check | tail; }; t && git commit -m x",
    "gh pr checks 3 | cat && gh pr merge 3",
    "gh run watch 3 | cat && gh pr merge 3",
    "gh run view 3 --exit-status | cat && gh pr merge 3",
    "FAIL=1 git pull | tail && git push",
    "FAIL=1 git commit -m x | tail && gh pr merge 3",
    "FAIL=1 git diff --cached --check | tail && git commit -m x",
    "check | tail && echo ${PIPESTATUS[0]} && git commit -m x",
    "check | tail && git push; git push --tags",
    "check | tail; rc=$?; [ $rc -eq 0 ] && git commit -m x",
    "check | tail; [ $? -eq 0 ] && git commit -m x",
    "check | tail; (( $? == 0 )) && git commit -m x",
    "check | tail; rc=$?; (( $rc == 0 )) && git commit -m x",
    "check | tail; [ $? -ne 0 ] || git push",
    "! check | tail; [ $? -ne 0 ] && git push",
    "check | while read -r l; do echo $l; done && git commit -m x",
    "! check | tail || git commit -m x",
    "echo a && check | tail && [[ -d . && -d .. ]] && git commit -m x",
    "x=(a b) && check | tail && git commit -m x",
    "(set -o pipefail; true); check | tail && git commit -m x",
    "check | tail && git commit -F - <<'EOF'\nm && n\nEOF",
]
SEEN = [
    "check && git commit -m x",
    "check > out.log 2>&1; rc=$?; tail -3 out.log; [ $rc -eq 0 ] && git commit -m x",
    "check | tail; git commit -m x",
    "check | tail; echo $?; git commit -m x",
    "check | tail; true; [ $? -eq 0 ] && git commit -m x",
    "check; rc=$?; ls | tail; [ $rc -eq 0 ] && git commit -m x",
    "check | tail\ngit commit -m x",
    "check | tail & git commit -m x",
    "set -o pipefail; check | tail && git commit -m x",
    "set -euo pipefail\ncheck | tail && git commit -m x",
    "shopt -so pipefail; check | tail && git commit -m x",
    "(set -o pipefail; check | tail) && git commit -m x",
    "check | tail && [ ${PIPESTATUS[0]} -eq 0 ] && git commit -m x",
    "check | tail && [[ ${PIPESTATUS[0]} == 0 ]] && git commit -m x",
    "check | tail && rc=${PIPESTATUS[0]} && [ $rc -eq 0 ] && git commit -m x",
    "check | tail && rc=${PIPESTATUS[0]} && (( rc == 0 )) && git commit -m x",
    "check | tail; rc=${PIPESTATUS[0]}; [ $rc -ne 0 ] || git commit -m x",
    "check | tail && false && git commit -m x",
    "check | tail && git status",
    "check | tail && gh pr view 3",
    "echo a | check && git commit -m x",
    "git commit -m x && check | tail",
    "git log | head -3 && git commit -m x",
    "git diff --stat | tail -1 && git commit -m x",
    "ls | wc -l && git push",
    "gh pr list --json number | cat && git push",
    "grep -c '|' a | cat && git commit -m x",
    "git commit -m 'check | tail && git commit'",
    "echo 'check | tail' && git commit -m x",
    "grep 'a|b' f; git commit -m x",
    "cat <<'EOF' | tail && git commit -m x\ncheck | tail && git push\nEOF",
    "check || true && git commit -m x",
    "check | tail || echo no && git commit -m x",
    "true # check | tail &&\ngit commit -m x",
    "case a in b|a) git commit -m x ;; esac",
    "t() { check | tail && git commit -m x; }",
    "[[ a == a || b == c ]] && git commit -m x",
    "x=$(( 1 | 2 )) && git commit -m x",
]


@pytest.mark.parametrize("line", HIDDEN)
def test_a_write_that_a_failed_check_does_not_stop_is_refused(repo, line):
    assert len(writes(repo, line)) > len(writes(repo, line, "-o", "pipefail"))
    reason = denied(run_hook(line, repo, on=[PIPED]))
    assert reason and "exit status" in reason and "rc=$?" in reason


@pytest.mark.parametrize("line", SEEN)
def test_a_line_whose_pipe_hides_no_failed_check_passes(repo, line):
    assert writes(repo, line) == writes(repo, line, "-o", "pipefail")
    assert run_hook(line, repo, on=[PIPED]) is None


def test_pipefail_switched_off_again_is_refused(repo):
    line = "set -o pipefail; set +o pipefail; check | tail && git commit -m x"
    assert writes(repo, line)
    assert denied(run_hook(line, repo, on=[PIPED]))


@pytest.mark.parametrize("sub", sorted(ACTS))
def test_a_git_command_that_writes_counts_as_a_check(repo, sub):
    assert denied(run_hook(f"git {sub} x | tail && git push", repo, on=[PIPED]))


@pytest.mark.parametrize("write", ["git push --dry-run", "git push -n o x", "git commit --help"])
def test_a_command_that_writes_nothing_passes(repo, write):
    assert run_hook(f"check | tail && {write}", repo, on=[PIPED]) is None


def test_a_function_that_calls_itself_is_read_once(repo):
    line = "f() { check | tail && f; }; f && git commit -m x"
    assert denied(run_hook(line, repo, on=[PIPED]))


def test_an_alias_of_commit_is_a_commit(repo):
    _git(repo, "config", "alias.ci", "commit")
    assert denied(run_hook("check | tail && git ci -m x", repo, on=[PIPED]))


def test_the_message_names_the_check_and_the_write(repo):
    reason = denied(run_hook("make test | tail -3 && git push", repo, on=[PIPED]))
    assert reason and "`git push`" in reason and "`make test`" in reason


def test_a_line_bash_rejects_is_read_on_a_rough_split(repo):
    assert denied(run_hook("check | tail && git commit -m 'x", repo, on=[PIPED]))


def test_the_option_and_the_repo_switch_turn_it_off(repo):
    line = "check | tail && git commit -m x"
    assert run_hook(line, repo, on=[]) is None
    _git(repo, "config", "phylax.blockPipedGate", "false")
    assert run_hook(line, repo, on=[PIPED]) is None


def test_a_long_script_is_read_in_time(repo):
    import time

    line = "check | tail && git add a\n" * 400 + "git commit -m x"
    start = time.monotonic()
    assert run_hook(line, repo, on=[PIPED]) is None
    assert time.monotonic() - start < 20
