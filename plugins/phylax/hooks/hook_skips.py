"""block_skipped_hooks: whether a git command would skip the repo's git hooks.

git_checks.py calls reason() on each git command it parsed while the option is on. Three ways
count: an option of the command itself (`--no-verify`, `-n` of commit and am), a hooks folder
other than the repo's own named for this one command (`-c core.hooksPath=`, `GIT_CONFIG_*`) or
written with `git config` where no hook is, and a hook manager's own switch (`HUSKY=0`).
tests/test_hook_skips.py holds each verdict equal to what git does in a real repository.

Runs on the system python3, so it stays compatible with 3.9 (macOS's).
"""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple

from git_checks import (
    COMMIT_LONG_VALUE,
    COMMIT_SHORT_ATTACHED,
    COMMIT_SHORT_VALUE,
    HOOKED,
    PUSH_VALUE,
    VAR_RE,
    Command,
    expand,
    run_git,
)


class Options(NamedTuple):
    """How one git command reads its options, as far as finding `--no-verify` needs it."""

    shortest: str  # the shortest spelling of --no-verify git takes: a shorter one is ambiguous
    short: str = ""  # its short form
    value: frozenset[str] = frozenset()  # short options whose value may be the next word
    attached: frozenset[str] = frozenset()  # short options whose value is only ever attached
    long_value: frozenset[str] = frozenset()  # long options whose value may be the next word


_STRATEGY = {"--strategy", "--strategy-option"}
# The commands whose manual lists --no-verify. cherry-pick and revert have no such option: git
# rejects it there and runs nothing.
NO_VERIFY = {
    "commit": Options(
        "--no-veri",
        "n",
        frozenset(COMMIT_SHORT_VALUE | {"U"}),
        frozenset(COMMIT_SHORT_ATTACHED),
        frozenset(COMMIT_LONG_VALUE | {"--unified", "--inter-hunk-context"}),
    ),
    "am": Options(
        "--no-v",
        "n",
        frozenset("Cp"),
        frozenset("S"),
        frozenset(
            {
                "--quoted-cr",
                "--whitespace",
                "--directory",
                "--exclude",
                "--include",
                "--patch-format",
                "--empty",
            }
        ),
    ),
    # `-n` is --no-stat for merge and rebase, and a dry run for push.
    "merge": Options(
        "--no-verify",
        value=frozenset("sXmF"),
        attached=frozenset("S"),
        long_value=frozenset({"--cleanup", "--message", "--file", "--into-name"} | _STRATEGY),
    ),
    "pull": Options(
        "--no-verify",
        value=frozenset("sXo"),
        attached=frozenset("Srj"),
        long_value=frozenset(
            {
                "--cleanup",
                "--upload-pack",
                "--depth",
                "--shallow-since",
                "--shallow-exclude",
                "--deepen",
                "--refmap",
                "--server-option",
                "--negotiation-restrict",
                "--negotiation-tip",
                "--negotiation-include",
            }
            | _STRATEGY
        ),
    ),
    "push": Options(
        "--no-veri",
        value=frozenset("o"),
        long_value=frozenset(
            {o for o in PUSH_VALUE if o.startswith("--")} | {"--recurse-submodules"}
        ),
    ),
    "rebase": Options(
        "--no-veri",
        value=frozenset("CxsX"),
        attached=frozenset("Sr"),
        long_value=frozenset(
            {"--onto", "--trailer", "--whitespace", "--empty", "--exec"} | _STRATEGY
        ),
    ),
    "p4": Options("--no-v"),
}
OFF = {"", "0"}
# Each hook manager's own variable, and whether a value of it skips hooks:
# https://typicode.github.io/husky/how-to.html, https://pre-commit.com/#temporarily-disabling-hooks,
# https://github.com/pre-commit/pre-commit/blob/main/pre_commit/commands/hook_impl.py,
# https://lefthook.dev/usage/envs/LEFTHOOK/, https://github.com/toplenboren/simple-git-hooks and
# https://github.com/sds/overcommit (SKIP too).
SWITCHES = {
    "HUSKY": lambda v: v == "0",
    "SKIP": bool,
    "PRE_COMMIT_ALLOW_NO_CONFIG": bool,
    "LEFTHOOK": lambda v: v in {"0", "false"},
    "LEFTHOOK_EXCLUDE": bool,
    "SKIP_SIMPLE_GIT_HOOKS": lambda v: v not in OFF,
    "OVERCOMMIT_DISABLE": lambda v: v not in OFF,
}
HOOKS_PATH = "core.hookspath"
# What `git config core.hooksPath` often names the repo's own folder with.
TOP_CODE = "$(git rev-parse --show-toplevel)"
# `git config` options that take the next word as their value, and those that set nothing here:
# they read, remove, or work on a file named in the command.
CONFIG_VALUE = {"-t", "--type", "--default", "--comment", "--value", "--url"}
CONFIG_OTHER = {
    "--get",
    "--get-all",
    "--get-regexp",
    "--get-urlmatch",
    "--unset",
    "--unset-all",
    "-f",
    "--file",
    "--blob",
}
CONFIG_VERBS = {"list", "get", "unset", "edit", "rename-section", "remove-section"}


def no_verify(sub: str, args: list[str]) -> str | None:
    """The word of `git SUB ARGS` that turns hooks off, or None. As git reads them: the last of
    --no-verify and --verify wins, a value is no option, and `--` ends the options."""
    opts = NO_VERIFY.get(sub)
    if opts is None:
        return None
    found = None
    i = 0
    while i < len(args):
        tok = args[i]
        i += 1
        if tok in {"--", "--end-of-options"}:
            break
        if tok.startswith("--"):
            if "=" in tok:
                continue
            if tok.startswith(opts.shortest) and "--no-verify".startswith(tok):
                found = tok
            elif tok.startswith("--veri") and "--verify".startswith(tok):
                found = None
            elif tok in opts.long_value or sum(o.startswith(tok) for o in opts.long_value) == 1:
                i += 1
        elif tok.startswith("-"):
            for k, flag in enumerate(tok[1:], start=2):
                if flag in opts.attached:
                    break
                if flag in opts.value:
                    i += not tok[k:]  # its value is the next word
                    break
                if flag == opts.short:
                    found = tok
    return found


def option_words(args: list[str], env: dict[str, str]) -> list[str]:
    """ARGS with each word that is a whole `$NAME` replaced by the options NAME holds. A value
    that is no list of options (a message) stays one word, as `"$NAME"` would be."""
    out: list[str] = []
    for tok in args:
        words = expand(tok, env).split() if VAR_RE.fullmatch(tok) else []
        out.extend(words if words and all(w.startswith("-") for w in words) else [tok])
    return out


def config_sets(args: list[str]) -> str | None:
    """The value `git config ARGS` gives core.hooksPath in the repo's or the user's own config."""
    words: list[str] = []
    i = 0
    while i < len(args):
        tok = args[i]
        i += 1
        if tok.partition("=")[0] in CONFIG_OTHER:
            return None
        if tok in CONFIG_VALUE:
            i += 1
        elif not tok.startswith("-"):
            words.append(tok)
        elif tok == "--":
            words.extend(args[i:])
            break
    if words[:1] == ["set"]:
        words = words[1:]
    if len(words) < 2 or words[0] in CONFIG_VERBS or words[0].lower() != HOOKS_PATH:
        return None
    return words[1]


def holds_hook(folder: str, chmods: bool = False) -> bool:
    """Whether FOLDER has a file git would run as a hook: no `.sample`, and executable, or in a
    line that CHMODS."""
    try:
        with os.scandir(folder) as entries:
            files = [e for e in entries if "." not in e.name and e.is_file()]
            return any(chmods or os.access(e, os.X_OK) for e in files)
    except (OSError, ValueError):
        return False


def hooks_folder(cmd: Command, top: Path, config: list[str], env: dict[str, str]) -> str | None:
    """The hooks folder git reads in TOP, as git itself says, under CONFIG's `-c` options and ENV;
    None when git gives none (no repo, or an empty core.hooksPath)."""
    out = run_git(
        top,
        [*cmd.repo_args, *config],
        "rev-parse",
        "--path-format=absolute",
        "--git-path",
        "hooks",
        env=env,
    )
    return os.path.realpath(out.rstrip("\n")) if out else None


def moved(
    cmd: Command, top: Callable[[], Path], sets: dict[str, str], env: dict[str, str]
) -> str | None:
    """What in this one command gives git another hooks folder than the repo's own, or None."""
    config: list[str] = []
    named: set[str] = set()
    what = None
    for flag, setting in cmd.config:
        key, eq, value = setting.partition("=")
        if not eq or not key.lower().startswith((HOOKS_PATH, "include")):
            continue  # git stops at a core.hooksPath with no value, and runs nothing
        what = f"{flag} {key}"
        if flag == "-c":
            setting = f"{key}={expand(value, env, unknown=None)}"
        else:
            named.add(value)
        config += [flag, setting]
    git_env = {k: v for k, v in sets.items() if k.startswith("GIT_") or k in named}
    overrides = [k for k in git_env if k.startswith("GIT_CONFIG")]
    what = what or (overrides[0] if overrides else None)
    if what is None:
        return None
    root = top()
    if not root.is_dir():  # made earlier in this line: git cannot be asked there yet
        named_there = any(HOOKS_PATH in v.lower() for v in [*config, *git_env.values()])
        return f"`{what}` names a hooks folder" if named_there else None
    plain = {k: v for k, v in git_env.items() if k not in overrides}
    own = hooks_folder(cmd, root, [], plain)
    if own is None or not holds_hook(own):
        return None  # no repo there, or one without hooks: nothing to skip
    if hooks_folder(cmd, root, config, git_env) == own:
        return None
    return f"`{what}` gives git another hooks folder than this repo's, so its hooks do not run"


def reason(
    cmd: Command,
    top: Callable[[], Path],
    sets: dict[str, str],
    env: dict[str, str],
    chmods: bool,
) -> str | None:
    """Why CMD skips the hooks of the repo, whose folder TOP finds, or None. SETS holds the
    variables this command line hands git, ENV every variable known here, CHMODS whether the
    line runs a chmod."""
    if cmd.sub == "config":
        value = config_sets(cmd.args)
        if value is None:
            return None
        root = top()
        here = env.get("PWD", "$(pwd)")
        value = value.replace("$(pwd)", here)
        if str(cmd.cwd) == here:  # not for `git -C`, whose top is another
            value = value.replace(TOP_CODE, str(root))
        place = os.path.expanduser(expand(value, env, unknown=None))
        if "$" in place or "`" in place:
            return (
                "core.hooksPath would point at a folder this check cannot know, which may hold no "
                "hook. Name the folder as it is"
            )
        if not root.is_dir() and not os.path.isabs(place) and place:
            return None  # in a repo this line makes: what it holds cannot be seen yet
        folder = os.path.realpath(root / place)
        if place and (holds_hook(folder, chmods) or folder == hooks_folder(cmd, root, [], {})):
            return None
        return (
            f"core.hooksPath would point at {place!r}, which holds no hook, so git would run none; "
            "put the hooks there in a call of its own first"
        )
    word = no_verify(cmd.sub, option_words(cmd.args, env))
    if word:
        return f"`git {cmd.sub} {word}` skips this repo's git hooks"
    if cmd.sub not in HOOKED:
        return None
    for name, skips in SWITCHES.items():
        if name in sets and skips(sets[name]):
            return f"`{name}={sets[name]}` makes the hook manager skip hooks"
    return moved(cmd, top, sets, env)
