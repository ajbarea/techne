"""block_piped_gate: the guard refuses a line when, and only when, a pipe hides a failed check.

Each line is judged by the guard as Claude Code runs it, then run by bash twice with a check that
fails and stubs for git and gh that write down their calls: as written, and with pipefail on. The
pipe hid the failure when the write happened in the first run and not in the second.
"""

from __future__ import annotations

import importlib
import json
import os
import pathlib
import subprocess
import sys
import time
import types

import pytest
from conftest import HOOK_PYTHON, hook_env
from test_git_guards import GUARDS, _git, denied, run_hook

PIPED = "block_piped_gate"
WRITES = ("git commit", "git push", "gh pr merge", "gh -R o/r pr merge")
# Git and gh commands whose failure matters, and those that only read.
ACTS = [
    *("git commit|git push|git pull|git merge x|git rebase|git am x|git cherry-pick x|git revert x"
      "|git apply x|git fsck|git bisect run x|git verify-tag x|git verify-commit x|git add -A"
      "|git checkout x|git switch x|git restore x|git reset --hard|git stash|git stash pop"
      "|git submodule update|git fetch|git clone x|git rm x|git mv a b|git tag x|git branch x"
      "|git branch -r -d x|git worktree add x|git remote add x y|git clean -f|git config a.b c"
      "|git notes add|git reflog expire|git made-up|git diff --check|git diff --exit-code"
      "|git -C . add x|git branch -D x|git branch --sort=x -d y|git config --unset a.b"
      "|git config --global a.b c|git config --type bool a.b true|git symbolic-ref HEAD x"
      "|git symbolic-ref -d x|git clean -fd|git add -u|git tag -d x|git branch -f x y"
      "|git config --edit|git branch -d -r x|git branch -r x -d|git stash -u"
      "|git reflog delete x|git reflog expire --all|git show --check|git log --check -1"
      "|git diff-index --check HEAD|git diff-index --exit-code HEAD|git diff --no-index a b"
      "|git clean -f -d|git config a.b c --local|git config a.b -- c"
      "|git config a.b --unset").split("|"),
    *("gh pr create|gh pr ready 3|gh pr merge 3|gh pr checks 3|gh pr edit 3|gh run watch 3"
      "|gh run view 3 --exit-status|gh run rerun 3|gh issue close 3|gh made up|gh pr"
      "|gh api -X POST a/b|gh api -XPOST a/b|gh api a/b -f c=d|gh api a/b --input f"
      "|gh api -XDELETE a/b"
      "|gh api graphql -f query=mutation{x}|gh repo clone x|gh -R o/r pr create").split("|"),
]  # fmt: skip
READS = [
    *("git status|git log --oneline|git show x|git diff|git diff --stat|git blame a|git --version"
      "|git branch|git branch -a|git branch -r --sort=x|git branch --contains x|git tag|git tag -l"
      "|git tag --list v1|git remote|git remote -v|git remote show x|git stash list -n 3"
      "|git stash show -p|git worktree list|git submodule|git submodule status|git notes show"
      "|git reflog|git reflog show|git bisect log|git config --get a.b|git config get a.b"
      "|git branch --sort -committerdate|git tag --sort -v:refname|git tag -l --sort -x|git tag -n1"
      "|git branch -avv|git branch --format|git branch -a --no-color|git branch --no-color"
      "|git config user.name|git config -- a.b"
      "|git config --global --get a.b|git config --global a.b|git config --list --show-origin"
      "|git config --type=bool --get a.b|git config --type bool a.b|git config -f x a.b"
      "|git reflog -5|git reflog --date=iso -n 3|git symbolic-ref HEAD|git clean -nd"
      "|git symbolic-ref --short HEAD"
      "|git clean -f -n|git clean -e -f -n|git clean -nd -- a|git add . -n|git add . --dry-run"
      "|git archive HEAD|git patch-id|git last-modified|git check-mailmap x|git stripspace"
      "|git reflog HEAD|git reflog main|git reflog show drop|git reflog x@{1}"
      "|git clean -n -q|git config a.b --local|git show --quiet x|git stash list --all"
      "|git clean -nfdx|git clean --dry-run|git add -n .|git add -An|git tag --no-merged x"
      "|git add --help|git commit -h|git -C . log|git ls-files x|git rev-parse HEAD").split("|"),
    *("gh pr list|gh pr ls|gh pr view 3|gh pr diff 3|gh pr status|gh run list|gh run view 3"
      "|gh search prs x"
      "|gh api a/b|gh api a/b --jq .x|gh api -X GET a/b -f c=d|gh api -XGET a/b -f c=d"
      "|gh api --method=GET a/b -f c=d|gh auth status|gh --version|gh"
      "|gh api graphql -f query={x}|gh api --paginate graphql -f query={x}"
      "|gh pr create --help|gh config get x").split("|"),
]  # fmt: skip
BIN = {
    "check": "#!/bin/sh\necho failed\nexit 1\n",
    "git": '#!/bin/sh\necho "git $*" >>"$CALLS"\n[ -z "$FAIL" ] || exit 1\n',
    "gh": '#!/bin/sh\necho "gh $*" >>"$CALLS"\n[ -z "$FAIL" ] && [ "$2 $3" != "checks 3" ] && '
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


def judged(line: str, repo: pathlib.Path) -> subprocess.CompletedProcess:
    """The guard's run on LINE, whatever its exit code."""
    return subprocess.run(
        [HOOK_PYTHON, str(GUARDS)],
        input=json.dumps({"cwd": str(repo), "tool_input": {"command": line}}),
        capture_output=True,
        text=True,
        env=hook_env([PIPED]),
        check=False,
    )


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
    "FAIL=1 git checkout nosuch 2>&1 | tail -1 && git commit -m x",
    "FAIL=1 git add -A | cat && git commit -m x",
    "FAIL=1 gh pr create --fill | tail -1 && gh pr merge 3",
    "x=`check | tail` && git commit -m x",
    "for t in $(echo a); do out=$(check | tail) && git commit -m x; done",
    "f() ( check | tail ); f && git commit -m x",
    "function f { check | tail; }; f && git commit -m x",
    "f() { check | tail; }; f; f && git commit -m x",
    "check | tail && x=(a b); [ $? -eq 0 ] && git commit -m x",
    "time -p check | tail && git commit -m x",
    "check | tail && x=$() && git commit -m x",
    "echo -o pipefail; check | tail && git commit -m x",
    "set -e; check | tail && git commit -m x",
    "check | tail; rc=$?; [ ${rc} -eq 0 ] && git commit -m x",
    "check | tail && [ a != b ] && git commit -m x",
    "check | tail; [ $? -gt 0 ] || git push",
    "check | tail && [ ${PIPESTATUS[0]} -ne 0 ] && git push",
    "(cd .) && ! check | tail || git push",
    "git -C $HOME log | cat && check | tail && git push",
    "check | tail; X=$?; (( X == 0 )) && git commit -m x",
    "check | tail; [ $? != 0 ] || git push",
    "f() { :; } && check | tail && git commit -m x",
    "set -o pipefail | cat; check | tail && git commit -m x",
    "ls | cat; rc=${PIPESTATUS[0]}; [ $rc -eq 0 ] && check | tail && git commit -m x",
    "x=$(false)$(check | tail) && git commit -m x",
    "check | tail && echo hi; check | tail && git commit -m x",
    "check | tail || { echo failed; exit 1; } && git commit -m x",
    "check | tail || exit 1; git commit -m x",
    "check | tail || exit 1\necho a\ngit commit -m x",
    "check | tail; [ $? -eq 0 ] || exit 1; git commit -m x",
    "check | tail; [ $? -ne 0 ] && exit 1; git commit -m x",
    "check | tail; rc=$?; [ $rc -eq 0 ] || exit $rc; git commit -m x",
    "f() { check | tail || return 1; }; f && git commit -m x",
    "f() { check | tail || return 1; git add a; }; f; f && git commit -m x",
    "f() { check | tail || exit 1; }; f; git commit -m x",
    "f() { check | tail; }; f || exit 1; git commit -m x",
    "{ echo a; check | tail; } || { echo failed; exit 1; }; git commit -m x",
    "for f in a b; do check $f | tail -1 || exit 1; done; git push",
    "(check | tail || exit 1; true) && git commit -m x",
    "check | tail || exit 0; git commit -m x",
    "(check | tail; exit $?) && git commit -m x",
    "[ -z a ] && exit 1; check | tail && git commit -m x",
    "check | tail && { [ -z a ] && exit 1; git commit -m x; }",
    "run() {\n if check | tail -3; then\n  echo ok\n else\n  return 1\n fi\n}\n"
    "run && git commit -m x",
    "if check | tail; then echo ok; else echo bad; exit 1; fi && git commit -m x",
    "for t in a b; do if check $t | tail -1; then echo ok; else exit 1; fi; done "
    "&& git commit -m x",
    "f() { check | tail; if [ $? -eq 0 ]; then return 0; else return 1; fi; }; f "
    "&& git commit -m x",
    "f() { case $1 in a) check | tail ;; *) echo usage; return 1 ;; esac; }; f a "
    "&& git commit -m x",
    "f() { if [ -f a ]; then check | tail; else return 1; fi; }; f && git commit -m x",
    "die() { echo $1; exit 1; }\nmain() {\n [ -z a ] && die usage\n check | tail -3 || die failed\n"
    " git commit -m x\n}\nmain",
    "die() { exit 1; }; for t in a b; do [ -z a ] && die; check $t | tail || die; done; "
    "git commit -m x",
    "try() { for i in 1 2; do check | tail -3 && return 0; done; return 1; }; try "
    "&& git commit -m x",
    "if true; then check | tail || exit 1; fi; git commit -m x",
    "[ -f a ] && { check | tail || exit 1; }; git commit -m x",
    "check | tail && echo ok || exit 1; git commit -m x",
    "check | tail || { [ -f a ] && echo a; exit 1; }; git commit -m x",
    "check | tail && flock lock git commit -m x",
    "function f { check | tail && git push; }; f",
    "check | tail && flock lock gh pr merge 3",
    "check | tail && flock lock git push",
    "if [ -z a ]; then exit 1; fi; check | tail && git commit -m x",
    "case a in b) exit 1 ;; esac; check | tail && git commit -m x",
    "args=()\ncheck | tail && git commit -m x",
    "check | tail; export rc=$?; [ $rc -eq 0 ] && git commit -m x",
    "check | tail; rc=$?; export rc; [ $rc -eq 0 ] && git commit -m x",
    "need() { command -v $1 >/dev/null && return 0; echo no $1; exit 1; }\nneed bash\n"
    "check | tail -3 && git commit -m x",
    "lock() { for i in 1 2; do mkdir -p lk && return 0; done; exit 1; }\nlock\n"
    "check | tail -3 || exit 1\ngit commit -m x",
    "need() { case $1 in a) return 0 ;; esac; echo unknown; exit 2; }\nneed a\n"
    "check | tail && git commit -m x",
    "FAIL=1 git diff --quiet; [ $? -eq 0 ] && { echo none; exit 0; }\ncheck | tail && git push",
    "FAIL=1 git diff --quiet; rc=$?; [ $rc -eq 0 ] && exit 0; check | tail && git push",
    "grep -q TODO a; test $? -ne 0 || exit 0; check | tail && git commit -m x",
    "check | tail || { if [ -z a ]; then echo flake; else exit 1; fi; }; git commit -m x",
    "check | tail || { case $? in 0) ;; *) echo bad; exit 1 ;; esac; }; git commit -m x",
    "run() { local rc=0; check | tail || rc=$?; return $rc; }; run && git commit -m x",
    "run() { rc=0; for t in a b; do check $t | tail || rc=1; done; return $rc; }; run "
    "&& git commit -m x",
    "f() { check | tail; return; }; f && git commit -m x",
    "(check | tail; exit) && git commit -m x",
    "retry() { for i in 1 2 3; do if check | tail -3; then return 0; fi; done; return 1; }\n"
    "retry && git commit -m x",
    "run() { if check | tail; then return 0; fi; return 1; }; run && git commit -m x",
    "for t in a b; do check $t | tail || continue; git add $t; git commit -m $t; done",
    "for t in a b; do check $t | tail || { echo skip; continue; }; git commit -m $t; done",
    "for t in a b; do check $t | tail || break; git commit -m $t; done",
    "check | tail -3 && { FAIL=1 git diff --cached --quiet || git commit -m x; }",
    "check | tail -3 && ! FAIL=1 git diff --cached --quiet && git commit -m x",
    "[ -d nosuch ] || check | tail -3 && git commit -m x",
    "! grep -rq TODO a && check | tail -3 && git commit -m x",
    'check | tail || [ -n "$NOPE" ] || exit 1; git commit -m x',
    "if check | tail; then git commit -m x; fi",
    "if [ -z a ]; then :; elif check | tail; then git commit -m x; fi",
    "while check | tail; do git commit -m x; break; done",
    "ok=true; check | tail || ok=false; $ok && git commit -m x",
    "ok=yes; check | tail || ok=no; [ $ok = yes ] && git commit -m x",
    "fail=0; check | tail || fail=1; [ $fail -eq 0 ] && git commit -m x",
    "fail=0; for t in a b; do check $t | tail || fail=$((fail+1)); done; [ $fail -eq 0 ] "
    "&& git commit -m x",
    "bad=(); for t in a b; do check $t | tail || bad+=($t); done; [ ${#bad[@]} -eq 0 ] "
    "&& git commit -m x",
    'bad=; check | tail || bad="$bad a"; [ -z "$bad" ] && git commit -m x',
    "check | tail || (( bad++ )); (( bad == 0 )) && git commit -m x",
    "check | tail || (( bad += 1 )); (( bad )) || git commit -m x",
    "out=$(check | tail) || exit 1; git commit -m x",
    "! check | tail && exit 1; git commit -m x",
    "check | tail || check | tail && git commit -m x",
    "{ check || exit 1; } | tail && git commit -m x",
    "{ check | tee log || exit 1; } | tail && git commit -m x",
    "check | tail; rc=$?; ((rc==0)) && git commit -m x",
    "check | tail; rc=$?; (( 0 == rc )) && git commit -m x",
    "check | tail; rc=$?; [ ! $rc -eq 0 ] || git commit -m x",
    "check | tail && { [[ ${PIPESTATUS[0]} -ne 0 && $NOPE = a ]] || git commit -m x; }",
    "check | tail; if (( $? )); then exit 1; fi; git commit -m x",
    "echo b | while read -r f; do check $f | tail; done && git commit -m x",
    "while read -r f; do check $f | tail; done <<< b && git commit -m x",
    "for i in 1 2; do [ $i = 2 ] && git commit -m x; check | tail || break; done",
    "for i in 1 2; do (break; check | tail && git commit -m x); done",
    "(check | tail); [ ${PIPESTATUS[0]} -eq 0 ] && git commit -m x",
    'A=a; B=b; x=$A; check | tail || x=$B; [ "$x" = "$A" ] && git commit -m x',
    # A status passed on through another value.
    "for t in a b; do check $t | tail; n=$((n + $?)); done; [ $n -eq 0 ] && git push",
    "for t in a b; do check $t | tail; n=$((n | $?)); done; [ $n = 0 ] || exit 1; git push",
    'for t in a b; do check $t | tail; a="$a $?"; done; [ "$a" = \' 0 0\' ] && git push',
    'codes=; check | tail; codes+=$?; [ "$codes" = 0 ] && git push',
    "bad=; check | tail || bad=x; bad+=y; [ $bad = y ] && git push",
    "check | tail; rc=$?; fail=$rc; if [ $fail -ne 0 ]; then exit 1; fi; git commit -m x",
    "check | tail; r1=$?; true; r2=$?; [ $((r1 + r2)) -eq 0 ] && git commit -m x",
    "f() { check | tail; r1=$?; return $((r1 + 0)); }; f && git commit -m x",
    "fail=0; check | tail; (( fail += $? )); [ $fail -eq 0 ] && git commit -m x",
    "fail=0; check | tail; let fail+=$?; [ $fail -eq 0 ] && git commit -m x",
    'ck() { [ "$1" -eq 0 ] || exit 1; }; check | tail; ck $? test; git commit -m x',
    "for t in a b; do check $t | tail; rc=$?; ((n+=rc)); done; [ $n -eq 0 ] && git push",
    "for t in a b; do check $t | tail; (( n |= $? )); done; [ $n -eq 0 ] && git push",
    "for t in a b; do check $t | tail || (( n = 1 )); done; (( n > 0 )) && exit 1; git push",
    "check | tail; rc=$?; (( ok = !rc )); [ $ok = 1 ] && git push",
    "check | tail; r1=$?; for r in $r1 0; do [ $r -eq 0 ] || exit 1; done; git push",
    "for t in a b; do check $t | tail; r+=($?); done; [ \"${r[*]}\" = '0 0' ] && git push",
    "check | tail; r1=$?; r2=0; case $r1$r2 in 00) git push ;; *) exit 1 ;; esac",
    'n=0; check | tail; let "n += $?"; [ $n -eq 0 ] && git push',
    'for t in a b; do check $t | tail || let "n += 1"; done; [ $n -gt 0 ] || git push',
    "n=0; check | tail; : $((n += $?)); [ $n -eq 0 ] && git push",
    "check | tail; let m=0 n=$?; [ $n -eq 0 ] && git push",
    "say() { echo $1; }; f() { say a; [ $1 = 0 ] && git push; }; check | tail; f $?",
    "ok() { [ $1 = 0 ]; }; f() { ok $1 || exit 1; }; check | tail; f $? a; git push",
    "ok() { [ $1 = 0 ]; }; f() { ok $2 || exit 1; }; check | tail; f a $?; git push",
    "n=0; check | tail || ((n++)); true; ((n+=$?)); [ $n -eq 0 ] && git push",
    "n=0; check | tail || n=$((n+1)); true; n=$((n+$?)); [ $n -eq 0 ] && git push",
    "for t in a b; do check $t | tail; r[$t]=$?; done; [ ${r[0]} -eq 0 ] && git push",
    'declare -A r; check | tail; r[b]=$?; [ "${r[b]}" -eq 0 ] && git push',
    "check | tail; ((r[0]=$?)); [ ${r[0]} -eq 0 ] && git push",
    "check | tail; r[0]+=$?; [ ${r[0]} -eq 0 ] && git push",
    "n=0; check | tail || ((++n)); [ $n -eq 0 ] && git push",
    "n=0; check | tail || ((n--)); [ $n -eq 0 ] && git push",
    "n=1; check | tail; (( n <<= $? )); [ $n -eq 1 ] && git push",
    "f() { true $1; check | tail; [ $1 = 0 ] && git push; }; check | tail; f $?",
    "ck() { [ $2 = 0 ] || exit 1; }; check | tail; rc=$?; ck test $rc; git commit -m x",
    "check | tail; rc=$?; case $rc in 0|5) git commit -m x ;; *) exit 1 ;; esac",
    "check | tail; case $? in 0|5) git commit -m x ;; esac",
    "ls() { check; }; ls | tail && git push",
    "f() { break; check | tail && git commit -m x; }; for i in 1 2; do f; done",
    "for i in 1 2; do (true); break; done; break; check | tail && git commit -m x",
    "check | tail; for i in 1 2; do [ $? -eq 0 ] && git commit -m x; false; done",
    "check | tail; while [ $? -ne 0 ]; do exit 1; done; git commit -m x",
    'n=; until [ -n "$n" ]; do n=1; check | tail; done && git commit -m x',
    "for i in 1 2; do [ $i = 2 ] && exit 1; check | tail && break; done; git commit -m x",
    "bad=; check | tail || bad+=x; [ -z $bad ] && git commit -m x",
    "x=a; check | tail || x=b; case $x in a) git commit -m x ;; esac",
    "check | tail; case $? in 1) exit 1 ;; esac; git commit -m x",
    "f() { check | tail; return $?; }; f && git commit -m x",
    "(n=0; check | tail || n=$((n+1)); exit $n) && git commit -m x",
    "(n=1; check | tail && n=$((n-1)); exit $n) && git commit -m x",
    "check | tail; case $? in 1) exit 1 ;; *) git commit -m x ;; esac",
    "check | tail; case $? in 0) git commit -m x ;; esac",
    "check | tail; rc=$?; (( rc || NOPE )) && exit 1; git commit -m x",
    "if check | tail; then ok=yes; else ok=no; fi; [ $ok = yes ] && git commit -m x",
]
SEEN = [
    "check && git commit -m x",
    "check > out.log 2>&1; rc=$?; tail -3 out.log; [ $rc -eq 0 ] && git commit -m x",
    "check | tail; git commit -m x",
    "check | tail; echo $?; git commit -m x",
    "n=0; check | tail; : n=$?; [ $n -eq 0 ] && git push",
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
    "x=(check) | cat; git commit -m x",
    "shopt -so pipefail; shopt -uo errexit; check | tail && git commit -m x",
    "check | tail; rc=${PIPESTATUS[0]}; [ $rc -gt 0 ] || git commit -m x",
    "case a in b) check | tail ;; a) true ;; esac; git commit -m x",
    "check | tail > >(cat) & git commit -m x",
    "check | tail && (( PIPESTATUS[0] == 0 )) && git commit -m x",
    "f() { set -o pipefail; }; f; check | tail && git commit -m x",
    "x=1 | cat && git commit -m x",
    "check | tail; [ ${PIPESTATUS[0]} -eq 0 ] || exit 1; git commit -m x",
    "check | tail; [ -z a ] && exit 1; git commit -m x",
    "check | tail; if [ -z a ]; then exit 1; fi; git commit -m x",
    "(check | tail || exit 1); git commit -m x",
    "if [ -f a ]; then check | tail || exit 1; else git commit -m x; fi",
    "case b in a) check | tail || exit 1 ;; b) git commit -m x ;; esac",
    "check | tail || return 1; git commit -m x",
    "check | tail; [ ${PIPESTATUS[0]} -eq 0 ] || { echo bad; exit 1; }; git commit -m x",
    "f() { check | tail; [ ${PIPESTATUS[0]} -eq 0 ] || return 1; }; f && git commit -m x",
    "f() { check | tail; return ${PIPESTATUS[0]}; }; f && git commit -m x",
    "f() { return 1; }; f; check | tail; git commit -m x",
    "exit 0; check | tail && git commit -m x",
    "(check | tail || exit 0) && git commit -m x",
    "{ check | tail || exit 1; } | cat; git commit -m x",
    "f() { check | tail || return 1; }; f; git commit -m x",
    "failed=()\nset -o pipefail\ncheck | tail && git commit -m x",
    "check | tail && declare rc=${PIPESTATUS[0]} && [ $rc -eq 0 ] && git commit -m x",
    "awk -vlimit=5 '{print}' a | head && git commit -m x",
    "/bin/cat a | tail -1 && git commit -m x",
    "set -o pipefail; true | true; check | tail && git commit -m x",
    "set -o pipefail; (true); check | tail && git commit -m x",
    "check | tail; rc=$?; rc=0; [ $rc -eq 0 ] && git commit -m x",
    "check | tail; rc=$?; rc=a=b; [ $rc = a=b ] && git commit -m x",
    "fail=0; for t in a b; do check $t | tail; [ ${PIPESTATUS[0]} -eq 0 ] || fail=1; done; "
    "[ $fail -eq 0 ] && git commit -m x",
    "for i in 1 2 3; do check | tail && break; done; git commit -m x",
    "check | tee log; rc=${PIPESTATUS[0]}; if [ $rc -ne 0 ]; then echo bad; exit $rc; fi; "
    "git commit -m x",
    "check | tail; case ${PIPESTATUS[0]} in 0) git commit -m x ;; *) exit 1 ;; esac",
    "check > log 2>&1; rc=$?; tail log; [ $rc -eq 0 ] || exit $rc; git commit -m x",
    "check | tail; if [ ${PIPESTATUS[0]} -eq 0 ]; then git commit -m x; fi",
    "msg=ok; check | tail || msg=bad; echo $msg; git commit -m x",
    "git diff --cached --quiet && exit 0; git log | head; git commit -m x",
    "git status --short | head; git add -A; git commit -m x && git push",
    'check | tail; st=("${PIPESTATUS[@]}"); [ ${st[0]} -eq 0 ] && git commit -m x',
    "while read -r f; do check $f | tail; done < a; git commit -m x",
    "check | tail; x=1 && git commit -m x",
    'for i in 1 2; do check | tail; n="$n$?"; done; [ -n "$n" ] && echo $n; git push',
    'check | tail; rc=$?; echo $rc; d="rc $HOME"; [ -n "$d" ] && git push',
    'check | tail; x=$?; read -r x < a; [ "$x" != 1 ] && git push',
    "check | tail; case $? in 0) echo a ;; 1) echo b ;; *) git push ;; esac",
    "n=1; check | tail; case $? in 0) n=2 ;; *) n=2 ;; esac; [ $n = 2 ] && git push",
    "check | tail; f() { true; }; [ ${PIPESTATUS[0]} -eq 0 ] && git push",
    # PIPESTATUS after a group is that of the last pipe in it.
    "if true; then check | tail; fi; rc=${PIPESTATUS[0]}; [ $rc -eq 0 ] && git commit -m x",
    "{ echo a; check | tail; }; rc=${PIPESTATUS[0]}; [ $rc -eq 0 ] || exit $rc; git commit -m x",
    "for i in 1; do check | tail; done; [ ${PIPESTATUS[0]} -eq 0 ] && git commit -m x",
    # A wait that counts its turns ends.
    "n=0; until check | tail; do n=$((n+1)); [ $n -ge 3 ] && break; done; git push",
    "n=0; while true; do check | tail && break; ((n++)); ((n>=3)) && break; done; git push",
    "n=0; while (( n++ < 3 )); do check | tail && break; done; git push",
    "n=0; until check | tail || (( ++n >= 3 )); do true; done; git push",
    "(until check | tail; do n=$((n+1)); [ $n -lt 3 ] || exit 0; done); git push",
    "f() { until check | tail; do n=$((n+1)); [ $n -lt 3 ] || return 0; done; }; f; git push",
    # A function has arguments of its own.
    'say() { echo $1; }; f() { check | tail; say $?; [ -n "$1" ] || return 1; git push; }; f a',
    'say() { echo $1; }; f() { [ "$1" = a ] && return; git push; }; check | tail; say $?; f',
    "(( 1 )) | cat && git push",
    "check | tail; l=$?; t=0; (( a = l + t )); echo $a; (( t == 0 )) && git push",
    "check | tail; l=$?; t=0; (( l == 0 )); (( t >= l )); (( t != 0 )) || git push",
    "f() { [ \"$2\" = '' ] && git push; }; g() { f a; }; check | tail; g a $?",
    "for t in 0 1; do check $t | tail; r[$t]=${PIPESTATUS[0]}; done; [ ${r[0]} -eq 0 ] && git push",
    "mask=6; if (( mask | 1 )); then git push; fi",
    "check | tail; ( (true; check) ); git push",
    "check | tail; while false; do git add a; done && git push",
    "for i in 1 2; do (true); break; check | tail && git commit -m x; done",
    "for i in 1 2; do for j in 1; do true; done; break; check | tail && git push; done",
    "check | tail && while read -r f; do echo $f; done < a; git push",
    "for t in a b; do check $t | tail || continue; echo $t; done; git push",
    "check | tail && case ${PIPESTATUS[0]} in 0) git commit -m x ;; esac",
    "n=0; while [ $n -lt 3 ]; do check | tail && break; n=$((n+1)); done; git push",
    "d=.; check | tail || d=$PWD; ls $d && git push",
    "check | tail && { X=${PIPESTATUS[0]}; (exit $X) && git commit -m x; }",
    "check | tail && { false; [ ${PIPESTATUS[0]} -eq 0 ] && git commit -m x; }",
    "check | tail && X=${PIPESTATUS[0]} && [ $X -eq 0 ] && git commit -m x",
    "check | tail && X=${PIPESTATUS[0]} && ((X==0)) && git commit -m x",
    "case $NOPE in a) git commit -m x ;; *) true ;; esac",
    "> log | cat && git commit -m x",
    "x=1; check | tail && x=${PIPESTATUS[0]}; [ $x -eq 0 ] && git commit -m x",
]


def test_a_case_table_judged_in_one_process(repo, judge_here):
    """The verdicts alone, first and fast; the tests below hold each equal to what bash does."""
    for line in HIDDEN:
        assert denied(judge_here(line, repo, [PIPED])), line
    for line in SEEN:
        assert judge_here(line, repo, [PIPED]) is None, line


@pytest.mark.parametrize("line", HIDDEN)
def test_a_write_that_a_failed_check_does_not_stop_is_refused(repo, line):
    assert len(writes(repo, line)) > len(writes(repo, line, "-o", "pipefail"))
    reason = denied(run_hook(line, repo, on=[PIPED]))
    assert reason and "exit status" in reason and "rc=$?" in reason


@pytest.mark.parametrize("line", SEEN)
def test_a_line_whose_pipe_hides_no_failed_check_passes(repo, line):
    assert writes(repo, line) == writes(repo, line, "-o", "pipefail")
    assert run_hook(line, repo, on=[PIPED]) is None


@pytest.mark.parametrize("off", ["set +o pipefail", "shopt -uo pipefail"])
def test_pipefail_switched_off_again_is_refused(repo, off):
    line = f"set -o pipefail; {off}; check | tail && git commit -m x"
    assert writes(repo, line)
    assert denied(run_hook(line, repo, on=[PIPED]))


@pytest.mark.parametrize("command", ACTS)
def test_a_git_or_gh_command_that_changes_or_checks_something_counts(repo, command):
    line = f"FAIL=1 {command} 2>&1 | tail -1 && git push"
    assert len(writes(repo, line)) > len(writes(repo, line, "-o", "pipefail"))
    assert denied(run_hook(line, repo, on=[PIPED]))


@pytest.mark.parametrize("command", READS)
def test_a_git_or_gh_command_that_only_reads_is_no_check(repo, command):
    assert run_hook(f"{command} | tail -1 && git push", repo, on=[PIPED]) is None


@pytest.mark.parametrize(
    "command",
    [
        "sed -i s/a/b/ f",
        "sed -Ei.bak s/a/b/ f",
        "sed --in-place s/a/b/ f",
        "sort -uo f f",
        "awk -i inplace 1 f",
    ],
)
def test_a_text_command_that_writes_its_file_counts(repo, command):
    assert denied(run_hook(f"{command} | tail -1 && git push", repo, on=[PIPED]))


@pytest.mark.parametrize(
    "command", ["sed -es/i/x/ f", "sort -to f", "sort -k1,1 f", "awk -Fi 1 f", "sed s/-i/x/ f"]
)
def test_a_text_command_with_that_letter_in_a_value_is_no_check(repo, command):
    assert run_hook(f"{command} | tail -1 && git push", repo, on=[PIPED]) is None


@pytest.mark.parametrize("write", ["git push --dry-run", "git push -n o x", "git commit --help"])
def test_a_command_that_writes_nothing_passes(repo, write):
    assert run_hook(f"check | tail && {write}", repo, on=[PIPED]) is None


def load(name: str):
    sys.path.insert(0, str(GUARDS.parent))
    try:
        return importlib.import_module(name)
    finally:
        sys.path.pop(0)


def shown(items) -> str:
    """A parsed line as text: `( )` for a subshell, `{ }` for any other block, `<a>` for the code
    of a substitution."""

    def node(n) -> str:
        if isinstance(n, load("piped_gate").Simple):
            return " ".join([*n.words, *(f"<{lists(b)}>" for b in n.subs)])
        return f"{n.name}({lists(n)})" if n.subshell else f"{n.name}{{{lists(n)}}}"

    def lists(block) -> str:
        return " / ".join(shown(x) for x in block.lists)

    def pipeline(p) -> str:
        return "! " * p.negated + " | ".join(node(m) for m in p.members)

    return "; ".join(" ".join(f"{j} {pipeline(p)}".strip() for j, p in a) for a in items)


TREES = {
    "a && b || c; d & e\nf": "a && b || c; d; e; f",
    "a |& b |\n c &&\n\n d": "a | b | c && d",
    "! a; time -p b; time { ! c; }; ! ! d": "! a; b; {! c}; d",
    "(a; b) > f 2>&1 | c": "(a; b) | c",
    "{ a; } < f >> g; b": "{a}; b",
    "a > f b 2>&1 c < $(d)": "a b c <d>",
    "if a; then b; elif c; then d; else e; fi | f": "{ / a / b / c / d / e} | f",
    "while a; do b; done; until c; do d; done": "{ / a / b}; { / c / d}",
    "for x in $(a) b; do c; done; d": "{(a) / c}; d",
    "for ((i=0; i<3; i++)); do a; done; b": "{ / a}; b",
    "select x in a; do b; done": "{ / b}",
    "case $(a) in\n (b|c) d;;\n e) f; g;& h) ;; esac; i": "{(a) / d / f; g / }; i",
    "case a in b) c;; esac | d": "{ / c} | d",
    "f() { a; }; g () (b); function h { c; }; function i () { d; }; j() \n { e; }": (
        "f{{a}}; g{(b)}; h{{c}}; i{{d}}; j{{e}}"
    ),
    "[[ a && ( b || c ) ]] && d": "[[ a b c ]] && d",
    "x=(a b $(c)) d": "x=(a b $(c)) d <c>",
    "x=()\ny+=()\na": "x=(); y+=(); a",
    "((n++)); (( n += 1 )) > f; (( n | $(a) )) | b; (x=1); ( (a b) ); ((a); b); ((a) | b)": (
        "((n++)); ((n+=1)); ((n|$(a))) <a> | b; (x=1); ((a b)); ((a); b); ((a) | b)"
    ),
    "((a": "((a))",
    "(( (n + 1) * 2 )); b": "(((n+1)*2)); b",
    "r[0]=1 a b": "r+=1 a b",
    "declare x=(a b) y": "declare x=(a b) y",
    "((a) b": "((a); b)",
    'a $(b | c) "$(d; e)" `f $(g)`; h $(i)': (
        "a $(b | c) $(d; e) `f $(g)` <b | c> <d; e> <f $(g) <g>>; h $(i) <i>"
    ),
    "\"if\" a; 'x' '{'": "if a; x {",
    ") a; fi; b": "a; b",
    "&& a": "; a",
    "a (b); c": "a(b); c",
    "a 'b; c | d": "a b; c | d",
    "$(a); for x in $(b); do c; done": "$(a) <a>; {(b) / c}",
    "$(a); case $(b) in c) d;; esac": "$(a) <a>; {(b) / d}",
    "a; case b in esac; c": "a; {}; c",
    'function "f" { a; }': "f{{a}}",
    "((x=1; b)); function": "((x=1; b)); {}",
    "a &&": "a &&",
    "": "",
}


@pytest.mark.parametrize("line", TREES)
def test_a_line_is_read_into_its_lists_and_pipelines(line):
    assert shown(load("piped_gate").parse(line)) == TREES[line]


def test_the_code_of_a_substitution_is_split_into_words_once(monkeypatch):
    """Read again at each level, a line of nested substitutions takes as many times longer."""
    gate, read = load("piped_gate"), []
    lexer = gate.Lexer
    monkeypatch.setattr(gate, "Lexer", lambda text: read.append(text) or lexer(text))
    gate.parse("a $(b $(c)) `d`")
    assert read == ["a $(b $(c)) `d`", "d"]


def test_a_line_may_take_its_whole_time_and_no_more(monkeypatch):
    gate, now = load("piped_gate"), [5.0]
    monkeypatch.setattr(gate, "time_left", lambda cap: cap)
    monkeypatch.setattr(gate, "time", types.SimpleNamespace(monotonic=lambda: now[0]))
    tick = gate.clock()
    now[0] += gate.READ_LIMIT
    tick()
    now[0] += 0.5
    with pytest.raises(TimeoutError, match="in 10 s; split it"):
        tick()


@pytest.mark.parametrize(
    "line",
    [
        "while true; do check | tail && break; ls; sleep 5; done; git push",
        "until check | tail; do sleep 5; done; git push",
        "until check | tail; do n=$((n+1)); ((n++)); echo $n; sleep 5; done; git push",
        "while true; do check | tail && break; n=$((n+1)); done; git push",
    ],
)
def test_a_wait_that_would_go_on_is_refused(repo, line):
    """With the failure kept, bash would still be waiting, so its writes are not compared."""
    assert denied(run_hook(line, repo, on=[PIPED]))


def test_a_function_that_calls_itself_is_read_once(repo):
    line = "f() { check | tail && f; }; f && git commit -m x"
    assert denied(run_hook(line, repo, on=[PIPED]))


def test_an_alias_of_commit_is_a_commit(repo):
    _git(repo, "config", "alias.ci", "commit")
    _git(repo, "config", "alias.up", "push")
    (repo / "sub").mkdir()
    for start in ("", "cd sub; cd - >| out; "):
        for write in ("git ci -m x", "git up"):
            assert denied(run_hook(f"{start}check | tail && {write}", repo, on=[PIPED]))


@pytest.mark.parametrize(
    "write",
    [
        "git push",
        "flock lock git push",
        "{ git add a; git push; }",
        'n=1; ls | cat; [ "$n" = 1 ] && git push',
    ],
)
def test_the_message_names_the_check_and_the_write_once(repo, write):
    reason = denied(run_hook(f"make test | tail -3 && {write}", repo, on=[PIPED]))
    assert reason and reason.count("`git push` would run even when `make test` fails") == 1
    assert reason.count("exit status") == 1


@pytest.mark.parametrize(
    ("check", "shown"),
    [("make " + "x" * 55, "make " + "x" * 55), ("make " + "x" * 56, "make " + "x" * 52 + "...")],
)
def test_the_message_in_full_and_a_long_check_cut_short(repo, check, shown):
    reason = denied(run_hook(f"{check} | tail && gh pr merge 1", repo, on=[PIPED]))
    assert reason and reason.startswith(
        f"phylax: `gh pr merge` would run even when `{shown}` fails, since the pipe after it "
        "replaces its exit status. Write the output to a file, keep the exit code, then read the "
        "file: `CHECK > out.log 2>&1; rc=$?; tail out.log; [ $rc -eq 0 ] && gh pr merge`."
    )


@pytest.mark.parametrize(
    "end", ["for", "for x in a; b", "while", "until a", "while a; done", "if", "case", "((", "f()"]
)
def test_a_line_cut_short_is_read_to_its_end(repo, end):
    """A script in another language, or in a heredoc of its own, can hold such text."""
    assert run_hook(f"git add a; check | tail; {end}", repo, on=[PIPED]) is None


def test_a_line_bash_rejects_is_read_on_a_rough_split(repo):
    assert denied(run_hook("check | tail && git commit -m 'x", repo, on=[PIPED]))


def test_the_option_and_the_repo_switch_turn_it_off(repo):
    line = "check | tail && git commit -m x"
    assert run_hook(line, repo, on=[]) is None
    _git(repo, "config", "phylax.blockPipedGate", "false")
    assert run_hook(line, repo, on=[PIPED]) is None
    _git(repo, "init", "-q", "other")
    assert denied(run_hook(line, repo / "other", on=[PIPED]))
    assert run_hook(f"cd {repo} && {line}", repo / "other", on=[PIPED]) is None
    locked = f"cd {repo} && check | tail && flock lock git push"
    assert run_hook(locked, repo / "other", on=[PIPED]) is None
    merge = f"cd {repo} && check | tail && gh pr merge 1; cd {repo / 'other'}"
    assert run_hook(merge, repo / "other", on=[PIPED]) is None
    named = f"check | tail && git -C {repo} commit -m x"
    assert run_hook(named, repo / "other", on=[PIPED]) is None


PIECE = "make a | tail; "
LONG = {
    "a pipe a line": PIECE * 4000 + "git commit -m x",
    "a long word in arithmetic": f"make a | tail; (({'x' * 20000})); git commit -m x",
    "a gate a line": "make a | tail && git add a\n" * 4000 + "git commit -m x",
    "a variable a pipe": "make a | tail; rc=$?; " * 2000 + "git commit -m x",
    "an open quote": 'git commit -m "' + "a word (of $(many; " * 10000,
    "an open quote and a pipe": "make a | tail; git commit -m '" + "a (b) [[ | c\n" * 5000,
    "a long message": 'make a | tail; git commit -m "' + "a word | " * 22000 + '"',
    "many substitutions": 'make a | tail; git commit -m "' + "$(date) " * 5000 + '"',
}


@pytest.mark.parametrize("line", LONG.values(), ids=LONG)
def test_a_long_line_is_judged_in_time(repo, line):
    """The bound is several times what each takes; before, the first took over 45 s."""
    start = os.times().children_user
    done = judged(line, repo)
    took = os.times().children_user - start  # its own time, on a busy machine too
    assert done.returncode == 0, done.stderr
    assert took < 10


def test_a_line_that_cannot_be_judged_in_time_is_refused(repo):
    """Each of these variables may or may not be set, which doubles the states."""
    line = "".join(f"make a | tail || r{k}=1; " for k in range(30))
    line += "".join(f"[ $r{k} = 1 ] || " for k in range(30)) + "git commit -m x"
    start = time.monotonic()
    done = judged(line, repo)
    assert done.returncode == 2 and "split it" in done.stderr
    assert time.monotonic() - start < 25
