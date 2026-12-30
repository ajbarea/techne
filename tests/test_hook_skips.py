"""block_skipped_hooks: the guard refuses a git command when, and only when, git skips the hooks.

Each command is judged by the guard as Claude Code runs it, then run by bash in a throwaway
repository whose hooks write their name to a file. The hook managers' switches are read by the
manager's own script, which these repositories lack: there a hook that reads the switch stands in.
"""

from __future__ import annotations

import json
import os
import pathlib
import re
import subprocess
import sys
from typing import NamedTuple

import pytest
from conftest import HOOK_PYTHON, _load, hook_env
from test_git_guards import GUARDS, denied, run_hook

SKIPPED = "block_skipped_hooks"
ROOT = pathlib.Path(__file__).resolve().parent.parent
HOOKS = (
    "pre-commit",
    "commit-msg",
    "pre-push",
    "pre-merge-commit",
    "pre-rebase",
    "applypatch-msg",
    "pre-applypatch",
)
SWITCH = (
    '[ "$HUSKY_SKIP_HOOKS" = true ] || [ "$HUSKY_SKIP_HOOKS" = 1 ] || '
    '[ -n "$PREK_SKIP" ] || [ -n "$PREK_ALLOW_NO_CONFIG" ] || '
    '[ "$HUSKY" = 0 ] || [ -n "$SKIP" ] || [ -n "$PRE_COMMIT_ALLOW_NO_CONFIG" ] || '
    '[ "$LEFTHOOK" = 0 ] || [ "$LEFTHOOK" = false ] || [ -n "$LEFTHOOK_EXCLUDE" ] || '
    '[ "${SKIP_SIMPLE_GIT_HOOKS:-0}" != 0 ] || [ "${OVERCOMMIT_DISABLE:-0}" != 0 ]'
)


class World(NamedTuple):
    repo: pathlib.Path
    ran: pathlib.Path
    env: dict[str, str]

    def bash(self, command: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["bash", "-c", command], cwd=self.repo, env=self.env, capture_output=True, text=True
        )

    def skipped(self, command: str) -> bool:
        """Whether COMMAND, really run, did its work with no hook run."""
        self.ran.unlink(missing_ok=True)
        return self.bash(command).returncode == 0 and not self.ran.exists()


@pytest.fixture
def world(tmp_path) -> World:
    """main with one commit more than side's base, a branch `side`, a patch, a staged file, a
    remote, a folder `good` with a working hook, an empty folder `empty` and a git config file
    `hooks.cfg` that names no folder of hooks."""
    repo, ran = tmp_path / "repo", tmp_path / "ran"
    env = {k: v for k, v in hook_env([SKIPPED], ("GIT_", "OLDPWD")).items() if k[:4] != "GIT_"}
    env |= {f"GIT_{r}_{f}": "t@t" for r in ("AUTHOR", "COMMITTER") for f in ("NAME", "EMAIL")}
    env |= {"HOME": str(tmp_path), "GIT_CONFIG_NOSYSTEM": "1", "GIT_EDITOR": "true"}
    repo.mkdir()
    w = World(repo, ran, env)
    made = w.bash(
        "set -e; git init -q -b main; git init -q --bare ../o.git; git remote add o ../o.git\n"
        "echo a >a; git add a; git commit -qm a; git push -q o main; git checkout -q -b side\n"
        "echo s >s; git add s; git commit -qm s; git format-patch -q -1 -o ..\n"
        "git checkout -q main; "
        "echo b >b; git add b; git commit -qm b; mkdir sub ../empty ../good ../plain ../samples\n"
        "git config alias.ci commit; git config alias.same '-c core.hooksPath=.git/hooks commit'\n"
        "git config alias.from-h '--config-env=core.hooksPath=H commit'; git config alias.cut -c\n"
        "git config alias.quick 'commit --no-verify'; git config alias.off "
        "'-c core.hooksPath=/dev/null commit'"
    )
    assert made.returncode == 0, made.stderr
    for name in HOOKS:
        for folder in (repo / ".git" / "hooks", tmp_path / "good"):
            hook = folder / name
            hook.write_text(f"#!/bin/sh\n{SWITCH} && exit 0\necho {name} >>'{ran}'\n")
            hook.chmod(0o755)
    (tmp_path / "plain/pre-commit").write_text((tmp_path / "good/pre-commit").read_text())
    (tmp_path / "hooks.cfg").write_text("[core]\nhooksPath = /dev/null\n")
    sample = tmp_path / "samples/pre-commit.sample"
    sample.write_text("#!/bin/sh\n")
    sample.chmod(0o755)
    return w


def refused(world: World, command: str) -> str | None:
    return denied(run_hook(command, world.repo, on=[SKIPPED]))


COUNT = "GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=core.hooksPath"
STAGE = "echo c >c && git add c && "
SKIPS = [
    "git commit --no-verify -m x",
    "git commit -m x --no-verify",
    "git commit -n -m x",
    "git commit -nm x",
    "git commit -anm x",
    "git commit -m x --no-veri",
    "git commit -m x --verify --no-verify",
    "git commit -m x a c -n",
    "git ci -n -m x",
    "git quick -m x",
    "git off -m x",
    "H=/dev/null git from-h -m x",
    "cd -- sub && git config core.hooksPath ../empty && git commit -m x",
    "F=--no-verify; git commit $F -m x",
    "timeout 60 git commit -nm x",
    "(cd . && git commit -nm x)",
    "git -C . commit -nm x",
    "git -c core.hooksPath=/dev/null commit -m x",
    "git -c CORE.HOOKSPATH=../empty commit -m x",
    "git -c core.hooksPath= commit -m x",
    "E=../empty; git -c core.hooksPath=$E commit -m x",
    "E=/dev/null git --config-env=core.hooksPath=E commit -m x",
    "E=/dev/null git --config-env core.hooksPath=E commit -m x",
    f"{COUNT} GIT_CONFIG_VALUE_0=/dev/null git commit -m x",
    f"export {COUNT} GIT_CONFIG_VALUE_0=; git commit -m x",
    "GIT_CONFIG_PARAMETERS=\"'core.hooksPath'='/dev/null'\" git commit -m x",
    "git config core.hooksPath /dev/null && git commit -m x",
    "git config --local core.hookspath ../empty && git commit -m x",
    "git config --global core.hooksPath ../missing && git commit -m x",
    "git config --add core.hooksPath '' && git commit -m x",
    "git config set core.hooksPath /dev/null && git commit -m x",
    "HUSKY=0 git commit -m x",
    "env HUSKY=0 git commit -m x",
    "export HUSKY=0 && git commit -m x",
    "HUSKY=0; export HUSKY; git commit -m x",
    "SKIP=flake8 git commit -m x",
    "PRE_COMMIT_ALLOW_NO_CONFIG=1 git commit -m x",
    "LEFTHOOK=0 git commit -m x",
    "LEFTHOOK=false git commit -m x",
    "LEFTHOOK_EXCLUDE=lint git commit -m x",
    "SKIP_SIMPLE_GIT_HOOKS=1 git commit -m x",
    "HUSKY_SKIP_HOOKS=1 git commit -m x",
    "HUSKY_SKIP_HOOKS=true git commit -m x",
    "PREK_SKIP=ruff git commit -m x",
    "PREK_ALLOW_NO_CONFIG=1 git commit -m x",
    "OVERCOMMIT_DISABLE=1 git commit -m x",
    "declare -x HUSKY=0; git commit -m x",
    "export HUSKY=0 CI; git commit -m x",
    "export HUSKY=1; HUSKY=0; git commit -m x",
    "mkdir ../fresh && git config core.hooksPath ../fresh && git commit -m x",
    "git config core.hooksPath ../samples && git commit -m x",
    "D=$(mktemp -d); git -c core.hooksPath=$D commit -m x",
    "git config core.hooksPath ../plain && git commit -m x",
    "git config core.hooksPath /dev/null && git commit -m x >/dev/null 2>&1",
    "mkdir ../fresh && chmod 755 ../fresh && git config core.hooksPath ../fresh && git commit -m x",
    'git commit -m "$(echo "a -m b")" -n',
    'git commit -m "$(echo "it\'s")" --no-verify -m "it\'s"',
    'git commit -m ";" -n',
    'git commit -m ">" -n',
    'git commit -m "`echo "a b"`" --no-verify',
    'echo "$(git commit -nm x)"',
    'echo "`git commit -nm x`"',
    "echo `git commit -nm x`",
    'git config core.hooksPath "$(echo "/dev/null")" && git commit -m x',
    "export HUSKY=0; export -n HUSKY; export HUSKY; git commit -m x",
    "env -u CI HUSKY=0 git commit -m x",
    "env -u HUSKY HUSKY=0 git commit -m x",
    "export HUSKY=0; env -u CI git commit -m x",
    "declare -gx HUSKY=0; git commit -m x",
    'git -c core.hooksPath="$(git rev-parse --show-toplevel)/../empty" commit -m x',
    'git -c core.hooksPath="$(pwd)/../empty" commit -m x',
    "H=/dev/null; H+=/x; git -c core.hooksPath=$H commit -m x",
    "cd sub && cd - >/dev/null && git -c core.hooksPath=../empty commit -m x",
    "HUSKY=0; { export HUSKY; }; if true; then git commit -m x; fi",
    "git commit -mx -n",
    "git config --type path core.hooksPath /dev/null && git commit -m x",
    "git config -- core.hooksPath /dev/null && git commit -m x",
    "git config --local --type path core.hooksPath /dev/null && git commit -m x",
    "git -c core.hooksPath=../empty -c include.path=$PWD/none commit -m x",
    "git -c core.hooksPath=../a=b commit -m x",
    "for x in $(git commit -nm x); do :; done",
    "case $(git commit -nm x) in a) ;; esac",
    "pushd sub >/dev/null; popd >/dev/null; git -c core.hooksPath=../empty commit -m x",
    "SKIP=a=b; export SKIP; git commit -m x",
    "flock ../lock git commit -nm x",
    "function f { git commit -nm x; }; f",
    "HUSKY+=0 git commit -m x",
    "read -r D <<<../empty/; git -c core.hooksPath=${D}.git/hooks commit -m x",
    "git config -- core.hooksPath -x && git commit -m x",
    "git -c include.path=$PWD/../hooks.cfg commit -m x",
    "git -c user.name=me -c core.hooksPath=/dev/null commit -m x",
    "git commit -n -m x -- c",
    "git commit -nuno -m x",
    "git commit --quiet -n -m x",
    "git commit --message x -n",
]
RUNS = [
    "git commit -m '--no-verify is banned'",
    "git commit -m --no-verify",
    "git commit -m '-n'",
    "git commit -m -n",
    "git commit --message -n",
    "git commit --mess --no-verify",
    "git commit -m x --no-verify --verify",
    "git commit -m x -n --veri",
    'M="fix -n and --no-verify"; git commit -m "$M"',
    "git commit -F - <<'EOF'\ngit commit --no-verify\nEOF",
    "git commit -m \"$(cat <<'EOF'\nuse git commit -n\nEOF\n)\"",
    "touch ./-n && git add -- -n && git commit -m x -- -n",
    "git commit -m x # --no-verify",
    "git -c core.hooksPath=.git/hooks commit -m x",
    "git same -m x",
    "H=$PWD/.git/hooks git from-h -m x",
    "H=$PWD/.git/hooks git --config-env=core.hooksPath=H commit -m x",
    "pushd >/dev/null 2>&1; git config core.hooksPath ../good && git commit -m x",
    "git -c core.hooksPath=$PWD/.git/hooks commit -m x",
    "git -c user.name=me commit -m x",
    "GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=user.name GIT_CONFIG_VALUE_0=me git commit -m x",
    "git config core.hooksPath ../good && git commit -m x",
    "git config core.hooksPath .git/hooks && git commit -m x",
    "chmod +x ../plain/* && git config core.hooksPath ../plain && git commit -m x",
    "chmod -R +x ../plain; git config core.hooksPath ../plain; git commit -m x",
    "git config core.hooksPath ../plain && chmod +x ../plain/pre-commit && git commit -m x",
    'cd sub && git config core.hooksPath "$(pwd)/../../good" && git commit -m x',
    "find ../plain -type f -exec chmod +x {} + && git config core.hooksPath ../plain && "
    "git commit -m x",
    'git config core.hooksPath "$(git rev-parse --show-toplevel)/../good" && git commit -m x',
    'git config core.hooksPath "$(pwd)/../good" && git commit -m x',
    "HUSKY=1 git commit -m x",
    "HUSKY_SKIP_HOOKS=0 git commit -m x",
    "HUSKY=0; git commit -m x",
    "export HUSKY=0; unset HUSKY; git commit -m x",
    "(export HUSKY=0); git commit -m x",
    "HUSKY=0 true && git commit -m x",
    "SKIP= git commit -m x",
    "LEFTHOOK=1 git commit -m x",
    'git commit -m "$(printf "fix: use find -name here")"',
    'git commit -m "$(echo "docs: say why --no-verify is banned")"',
    'git commit -m "$(echo "a $(echo "b --no-verify c") -n d")"',
    'git commit -m "`echo "a --no-verify b"`"',
    'git commit -m "${NOTHING:-"a --no-verify b"}"',
    'git commit -m "$(echo "x; git commit -n ")"',
    'git commit -m x -m "$(echo "a -c core.hooksPath=/dev/null b")"',
    'git -c user.name="$(echo "a --no-verify b")" commit -m x',
    'M="$(echo "HUSKY=0 -n")" git commit -m x',
    'M="$(echo "a -n b")"; git commit -m "$M"',
    'git commit -m "-n" -- c',
    'A=-n; git commit -m "-x $A"',
    "touch ./-n && git add -- -n && git commit -m x --end-of-options -n",
    "args=(git commit -n); git commit -m x",
    "export HUSKY=0; HUSKY=1; git commit -m x",
    "HUSKY=0; (cd sub; export HUSKY); git commit -m x",
    'git -c core.hooksPath="$(git rev-parse --show-toplevel)/.git/hooks" commit -m x',
    'git -c core.hooksPath="$(pwd)/.git/hooks" commit -m x',
    "export HUSKY=0; export -n HUSKY; git commit -m x",
    "declare -x HUSKY=0; declare +x HUSKY; git commit -m x",
    "export HUSKY=0; env -u HUSKY git commit -m x",
    "export HUSKY=0; env -uHUSKY git commit -m x",
    "export HUSKY=0; env --unset=HUSKY git commit -m x",
    "HUSKY=0 env --unset HUSKY git commit -m x",
    'export HUSKY=0; env -i PATH="$PATH" HOME="$HOME" GIT_AUTHOR_NAME=a GIT_AUTHOR_EMAIL=a '
    "GIT_COMMITTER_NAME=a GIT_COMMITTER_EMAIL=a git commit -m x",
    "true | export HUSKY=0; git commit -m x",
    "echo $(export HUSKY=0); git commit -m x",
    "declare -gx HUSKY=0; declare +gx HUSKY; git commit -m x",
    "DIR=../go; DIR+=od; git config core.hooksPath $DIR && git commit -m x",
    "NEW+=../good; git config core.hooksPath $NEW && git commit -m x",
    "A=../good; B=$A; git config core.hooksPath $B && git commit -m x",
    "cd sub && git config core.hooksPath ../good && git commit -m x",
    'pushd sub >/dev/null; git config core.hooksPath "$(pwd)/../../good" && git commit -m x',
    'pushd sub >/dev/null; popd >/dev/null; git config core.hooksPath "$(pwd)/../good" && '
    "git commit -m x",
    "(pushd sub >/dev/null; popd >/dev/null; git commit -m x)",
    "pushd sub >/dev/null; (popd >/dev/null); popd >/dev/null; "
    'git config core.hooksPath "$(pwd)/../good" && git commit -m x',
    "D=sub; env -C $D git commit -m x",
    "D=sub; git -C $D commit -m x",
    "export HUSKY=0; env -u HUSKY -C . git commit -m x",
    "unset NOPE; git commit -m x",
    "export HUSKY=0; unset HUSKY; export HUSKY; git commit -m x",
    "env -uNOPE git commit -m x",
    "export HUSKY=0; timeout 60 env -u HUSKY git commit -m x",
    'export HUSKY=0; env --ignore-environment PATH="$PATH" HOME="$HOME" GIT_AUTHOR_NAME=a '
    "GIT_AUTHOR_EMAIL=a GIT_COMMITTER_NAME=a GIT_COMMITTER_EMAIL=a git commit -m x",
    "git commit -m HUSKY=0",
]


def test_a_case_table_judged_in_one_process(world, judge_here):
    """The verdicts alone, first and fast; the tests below hold each equal to what git does."""
    for command in SKIPS:
        assert denied(judge_here(STAGE + command, world.repo, [SKIPPED])), command
    for command in RUNS:
        assert judge_here(STAGE + command, world.repo, [SKIPPED]) is None, command


@pytest.mark.parametrize("command", SKIPS)
def test_a_commit_that_skips_the_hooks_is_refused(world, command):
    reason = refused(world, STAGE + command)
    assert reason and "hooks on" in reason and "background" in reason
    assert world.skipped(STAGE + command)


@pytest.mark.parametrize("command", RUNS)
def test_a_commit_that_runs_the_hooks_passes(world, command):
    assert refused(world, STAGE + command) is None
    done = world.bash(STAGE + command)
    assert done.returncode == 0 and "pre-commit" in world.ran.read_text(), done.stderr


PREFIXES = ["--no-verify"[:n] for n in range(3, 12)] + ["-n", "--verify"]
WORK = {
    "commit": "echo c >c && git add c && git commit -m x",
    "merge": "git merge --no-edit side",
    "pull": "git pull --no-rebase --no-edit . side",
    "push": "git push o main",
    "rebase": "git rebase side",
    "am": "git am ../0001-s.patch",
    "cherry-pick": "git cherry-pick side",
    "revert": "git revert --no-edit HEAD",
}


@pytest.mark.parametrize("option", PREFIXES)
@pytest.mark.parametrize("sub", WORK)
def test_every_spelling_on_every_command_is_judged_as_git_does(world, sub, option):
    command = f"{WORK[sub]} {option}"
    if sub in ("cherry-pick", "revert"):  # run no hook of these; --no-verify is an error there
        assert refused(world, command) is None
        assert option in ("-n", "--verify") or world.bash(command).returncode
        return
    assert bool(refused(world, command)) == world.skipped(command)


@pytest.mark.parametrize(
    "command",
    [
        "grep -n x a",
        "git log -n 5",
        "git log --oneline -n1 && git push o main",
        "git push --dry-run o main",
        "git config core.hooksPath",
        "git config --get core.hooksPath",
        "git config get core.hooksPath",
        "git config --unset core.hooksPath",
        "git config --file ../other core.hooksPath /dev/null",
        "git config --file=../other core.hooksPath /dev/null",
        "git config --file=../a=b core.hooksPath /dev/null",
        "git -c core.hooksPath commit -m x",
        "git config user.name x",
        "git -c core.hooksPath=/dev/null status",
        "HUSKY=0 git log",
        "HUSKY=0 npm ci && git status",
        "git clone -n o x",
        "echo 'git commit --no-verify'",
        "gh pr create --title x --body 'never use git commit --no-verify'",
        "git merge -m --no-verify side",
        "git rebase -x 'make -n' side",
        "git push -o --no-verify o main",
        'git push -o "ci.variable=$(echo "a --no-verify b")" o main',
        'git merge -m "$(echo "a --no-verify b")" side',
        'git tag -m "$(echo "a --no-verify b")" v1 && git push o v1',
    ],
)
def test_an_ordinary_command_passes(world, command):
    assert refused(world, command) is None


def test_the_guard_hands_git_only_the_variables_that_name_a_folder(world, tmp_path):
    trace = tmp_path / "trace"
    command = f"GIT_TRACE={trace} GIT_TRACE2_EVENT={trace} git -c core.hooksPath=../empty commit"
    assert refused(world, command)
    named = f"GIT_TRACE={trace} git --config-env=core.hooksPath=GIT_TRACE commit -m x"
    assert refused(world, named)
    assert not trace.exists()


def test_the_repository_a_variable_names_is_the_one_looked_at(world):
    world.bash("git init -q --template= ../fresh")
    command = "GIT_DIR=../fresh/.git git -c core.hooksPath=/dev/null commit --allow-empty -m x"
    assert refused(world, command) is None


def test_a_folder_that_is_not_there_yet_is_refused(world):
    command = "git worktree add -q ../new && cd ../new && git -c core.hooksPath=../empty commit"
    reason = refused(world, command)
    assert reason and "is not an existing folder" in reason


def test_a_folder_that_cannot_be_named_is_refused_as_unknown(world):
    reason = refused(world, "git config core.hooksPath $(mktemp -d)")
    assert reason and reason.startswith(
        "phylax: core.hooksPath would point at a folder this check cannot know, which may hold no "
        "hook. Name the folder as it is. "
    )
    assert "cannot know" in (refused(world, 'git config core.hooksPath "$NOPE"') or "")
    assert "cannot know" in (refused(world, "git config core.hooksPath `mktemp -d`") or "")
    reason = refused(world, "git -c core.hooksPath=../a=b commit -m x")
    assert reason and "`-c core.hooksPath` gives" in reason


@pytest.mark.parametrize(
    "command",
    [
        "git clone -q ../o.git ../new && cd ../new && git config core.hooksPath scripts",
        "git worktree add -q ../new -b w && git -C ../new config core.hooksPath scripts",
        "export GIT_CONFIG_GLOBAL=/dev/null; git clone ../o.git ../new && cd ../new && "
        "git checkout -q -b n",
    ],
)
def test_a_folder_made_in_the_same_line_is_no_skip(world, command):
    assert refused(world, command) is None


@pytest.mark.parametrize(
    ("line", "known"),
    [
        ("for r in ../new; do git -C $r SET; done", False),
        ("for r in ../new; do (cd $r && git SET); done", False),
        ("for r in ../new; do cd -- $r; git SET; done", False),
        ("for r in ../new; do env -C $r git SET; done", False),
        ("for r in ../new; do cd $r; cd scripts; cd ..; git SET; done", False),
        ("for r in ../new; do cd $r; git -C . SET; done", False),
        ("for r in ../new; do cd $r; env -C . git SET; done", False),
        ("for r in ../new; do cd $r; (git SET); done", False),
        ("cd `echo ../new`; git SET", False),
        ("git -c a.b=$NOPE SET", True),
        ("for r in ../new; do cd $r; cd $OLDPWD; git SET; done", True),
        ("cd ../new; cd - >/dev/null; git SET", True),
        ("for r in ../new; do cd $r; cd - >/dev/null; done; git SET", True),
        ("for r in ../new; do pushd $r; popd; done >/dev/null; git SET", True),
        ("HOME=$PWD; for r in ../new; do cd $r; cd; done; git SET", True),
        ("git -C . SET", True),
    ],
)
def test_a_hooks_folder_is_not_looked_for_in_a_repo_the_guard_cannot_know(world, line, known):
    """scripts/ holds a hook in ../new and none here."""
    world.bash(
        "git init -q ../new; mkdir scripts ../new/scripts; cp ../good/* ../new/scripts; "
        "cp ../good/pre-commit ../new/.git/hooks/"
    )
    command = line.replace("SET", "config core.hooksPath scripts")
    assert bool(refused(world, command)) == known
    for value in ("/dev/null", '""'):
        assert refused(world, line.replace("SET", f"config core.hooksPath {value}"))
    commit = "git commit --allow-empty -m x"
    assert world.bash(command).returncode == 0
    assert world.skipped(commit) == known
    assert known or not world.skipped(f"cd ../new && {commit}")


def test_the_folder_after_a_bare_cd_or_a_cd_with_no_way_back(world, monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("OLDPWD", raising=False)
    for line in ("cd; cd repo; git SET", "cd -; git SET"):  # the second stays where it is
        assert world.bash(line.replace("SET", "rev-parse --show-prefix")).stdout == "\n"
        reason = refused(world, line.replace("SET", "config core.hooksPath ../empty"))
        assert reason and "holds no hook" in reason
    assert refused(world, "cd -; git config core.hooksPath ../good") is None


def test_an_alias_of_an_option_alone_runs_nothing(world):
    assert world.bash("git cut").returncode
    assert refused(world, "git cut") is None


def test_a_folder_the_line_still_has_to_fill_is_refused_with_the_way_out(world):
    command = "mkdir .new && cp ../good/pre-commit .new/ && git config core.hooksPath .new"
    reason = refused(world, command)
    assert reason and "'.new', which" in reason and "in a call of its own first. " in reason


def test_a_worktree_added_without_the_hooks_is_refused(world):
    command = "git -c core.hooksPath=/dev/null worktree add ../new"
    assert refused(world, command) and world.skipped(command)


def test_the_top_is_the_one_of_the_folder_the_line_is_in(world):
    world.bash("git init -q ../fresh")
    top = '"$(git rev-parse --show-toplevel)/../good"'
    assert refused(world, f"git -C ../fresh config core.hooksPath {top}") is None
    reason = refused(world, f"cd ../empty; git -C ../fresh config core.hooksPath {top}")
    assert reason and "cannot know" in reason


def test_setting_the_folder_git_reads_already_changes_nothing(world, tmp_path):
    world.bash("git init -q --template= ../fresh")
    command = "git config core.hooksPath .git/hooks"
    assert run_hook(command, tmp_path / "fresh", on=[SKIPPED]) is None


def test_a_repository_without_hooks_has_none_to_skip(world, tmp_path):
    world.bash("git init -q ../bare-of-hooks")
    command = "git -c core.hooksPath=/dev/null commit --allow-empty -m x"
    fresh = tmp_path / "bare-of-hooks"
    assert run_hook(command, fresh, on=[SKIPPED]) is None
    assert refused(world, f"env -C ../bare-of-hooks {command}") is None
    (fresh / ".git/hooks/pre-commit").write_text("#!/bin/sh\nexit 1\n")  # git runs no such file
    assert run_hook(command, fresh, on=[SKIPPED]) is None
    assert world.bash("cd ../bare-of-hooks && git commit --allow-empty -m x").returncode == 0


def test_a_folder_without_a_repository_has_no_hooks_to_skip(world, tmp_path):
    command = "git -c core.hooksPath=/dev/null commit -m x"
    assert run_hook(command, tmp_path / "empty", on=[SKIPPED]) is None


def test_the_option_tables_name_every_option_with_a_value(world, monkeypatch):
    """Each option `git CMD -h` shows with a separate value is in that command's table."""
    monkeypatch.syspath_prepend(str(ROOT / "plugins/phylax/hooks"))
    skips = _load("phylax_hook_skips", ROOT / "plugins/phylax/hooks/hook_skips.py")
    for sub, opts in skips.NO_VERIFY.items():
        if sub == "p4":
            continue
        shown = world.bash(f"git {sub} -h").stdout
        for line in shown.splitlines():
            m = re.match(r"^ +(?:-(\w), )?(?:--(?:\[no-\])?([\w-]+))? ?([<(\[=]\S*)", line)
            m = m or re.match(r"^ +-(\w)() (<\S*)", line)
            if not m or (m.group(3)[0] in "[=" and not m.group(3).startswith("[(")):
                continue
            short, long, _ = m.groups()
            assert not short or short in opts.value, (sub, line)
            assert not long or f"--{long}" in opts.long_value, (sub, line)


def test_a_command_the_check_cannot_finish_is_named_and_the_next_one_still_read(world):
    world.bash('git config alias.bad "commit -m \'x"')
    broken = f"git bad {'a' * 40} {'b' * 40}"
    done = subprocess.run(
        [HOOK_PYTHON, str(GUARDS)],
        input=json.dumps(
            {"cwd": str(world.repo), "tool_input": {"command": f'echo "$({broken})"'}}
        ),
        capture_output=True,
        text=True,
        env=hook_env([SKIPPED]),
    )
    assert done.returncode == 2
    said = f"phylax git guard error: {broken[:80]}: No closing quotation"
    assert said in done.stderr.splitlines()
    assert refused(world, f"{broken}; git commit -nm x")


@pytest.mark.parametrize(
    ("command", "on", "module"),
    [
        ("git status", [SKIPPED], "hook_skips"),
        ("git commit -m x", ["block_piped_gate"], "hook_skips"),
        ("git log | head -3", [SKIPPED], "piped_gate"),
        ("git status", ["block_piped_gate"], "piped_gate"),
    ],
)
def test_a_command_with_nothing_to_judge_does_not_load_the_guard(
    world, judge_here, command, on, module
):
    assert judge_here(command, world.repo, on) is None
    assert module not in sys.modules


def test_the_repo_switch_and_the_option_turn_it_off(world):
    assert run_hook("git commit -nm x", world.repo, on=[]) is None
    world.bash("git config phylax.blockSkippedHooks false")
    assert refused(world, "git commit -nm x") is None


def test_antigravity_gets_the_refusal_in_its_own_shape(world):
    call = {"toolCall": {"args": {"CommandLine": "git commit -nm x", "Cwd": str(world.repo)}}}
    done = subprocess.run(
        [HOOK_PYTHON, str(GUARDS)],
        input=json.dumps(call),
        capture_output=True,
        text=True,
        env={**os.environ, **hook_env([SKIPPED])},
    )
    assert json.loads(done.stdout)["decision"] == "deny"
