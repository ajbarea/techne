"""block_skipped_hooks: whether a git command would skip the repo's git hooks.

git_checks.py calls check() on a line with a git command that may skip hooks while the option is
on. It reads the line with command_shapes.py's lexer, as piped_gate.py does, so the words inside a
quoted `$(...)` stay part of that one word, as in bash. Three ways count: an option of the command
itself (`--no-verify`, `-n` of commit and am), a hooks folder other than the repo's own named for
this one command (`-c core.hooksPath=`, `GIT_CONFIG_*`) or written with `git config` where no hook
is, and a hook manager's own switch (`HUSKY=0`).
tests/test_hook_skips.py holds each verdict equal to what git does in a real repository.

Runs on the system python3, so it stays compatible with 3.9 (macOS's).
"""

from __future__ import annotations

import os
from collections.abc import Sequence
from pathlib import Path
from typing import NamedTuple

from git_checks import (
    ASSIGNMENT_RE,
    COMMIT_LONG_VALUE,
    COMMIT_SHORT_ATTACHED,
    COMMIT_SHORT_VALUE,
    DECLARERS,
    HOOKED,
    PUSH_VALUE,
    VAR_RE,
    Command,
    Guards,
    change_dir,
    expand,
    parse_git,
    resolve_alias,
    resolve_dir,
    run_git,
    unwrap,
    unwrap_wrappers,
    wrapper_name,
)
from piped_gate import Block, List, Node, Simple, commands, parse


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
# https://typicode.github.io/husky/how-to.html, https://github.com/typicode/husky/tree/v4.3.8 (the
# old one), https://prek.j178.dev/reference/environment-variables/, https://pre-commit.com/#temporarily-disabling-hooks,
# https://github.com/pre-commit/pre-commit/blob/main/pre_commit/commands/hook_impl.py,
# https://lefthook.dev/usage/envs/LEFTHOOK/, https://github.com/toplenboren/simple-git-hooks and
# https://github.com/sds/overcommit (SKIP too).
SWITCHES = {
    "HUSKY": lambda v: v == "0",
    "HUSKY_SKIP_HOOKS": lambda v: v in {"1", "true"},
    "PREK_SKIP": bool,
    "PREK_ALLOW_NO_CONFIG": bool,
    "SKIP": bool,
    "PRE_COMMIT_ALLOW_NO_CONFIG": bool,
    "LEFTHOOK": lambda v: v in {"0", "false"},
    "LEFTHOOK_EXCLUDE": bool,
    "SKIP_SIMPLE_GIT_HOOKS": lambda v: v not in OFF,
    "OVERCOMMIT_DISABLE": lambda v: v not in OFF,
}
HOOKS_PATH = "core.hookspath"
# The variables that tell git which repo it is in, besides GIT_CONFIG*.
GIT_FOLDERS = {
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_COMMON_DIR",
    "GIT_CEILING_DIRECTORIES",
    "GIT_DISCOVERY_ACROSS_FILESYSTEM",
}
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


def no_verify(sub: str, args: list[str]) -> str:
    """The word of `git SUB ARGS` that turns hooks off, or "". As git reads them: the last of
    --no-verify and --verify wins, a value is no option, and `--` ends the options."""
    opts = NO_VERIFY.get(sub)
    if opts is None:
        return ""
    found = "--verify"  # as with neither option
    i = 0
    while i < len(args):
        tok = args[i]
        i += 1
        if tok in {"--", "--end-of-options"}:
            break
        if tok.startswith("--"):
            off = tok.startswith(opts.shortest) and "--no-verify".startswith(tok)
            if off or "--verify".startswith(tok):
                found = tok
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
    return "" if "--verify".startswith(found) else found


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
    if len(words) < 2 or words[0].lower() != HOOKS_PATH:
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


def hooks_folder(
    cmd: Command, top: Path, config: Sequence[str] = (), env: dict[str, str] | None = None
) -> str | None:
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
    return os.path.realpath(out[:-1]) if out else None


def top_of(guards: Guards, cmd: Command) -> Path:
    """The top folder of the repo CMD runs in, or its folder when that is in none."""
    return guards.toplevel(cmd) or cmd.cwd


def moved(guards: Guards, cmd: Command, sets: dict[str, str], env: dict[str, str]) -> str | None:
    """What in this one command gives git another hooks folder than the repo's own, or None."""
    config: list[str] = []
    named: set[str] = set()
    what: list[str] = []
    for flag, setting in cmd.config:
        key, eq, value = setting.partition("=")
        if not eq or not key.lower().startswith((HOOKS_PATH, "include")):
            continue  # git stops at a core.hooksPath with no value, and runs nothing
        what.append(f"{flag} {key}")
        if flag == "-c":
            setting = f"{key}={expand(value, env, unknown=None)}"
        else:
            named.add(value)
        config += [flag, setting]
    overrides = {k: v for k, v in sets.items() if k.startswith("GIT_CONFIG")}
    what += overrides
    if not what:
        return None
    # Only what names a folder or a setting: a GIT_TRACE would make this check write its file.
    named = {n for n in named if not n.startswith("GIT_TRACE")}
    plain = {k: v for k, v in sets.items() if k in GIT_FOLDERS}
    git_env = {**plain, **overrides, **{k: v for k, v in sets.items() if k in named}}
    root = top_of(guards, cmd)
    if not root.is_dir():  # made earlier in this line: git cannot be asked there yet
        named_there = any(HOOKS_PATH in v.lower() for v in [*config, *git_env.values()])
        return f"`{what[0]}` names a hooks folder" if named_there else None
    own = hooks_folder(cmd, root, env=plain)
    if own is None or not holds_hook(own):
        return None  # no repo there, or one without hooks: nothing to skip
    if hooks_folder(cmd, root, config, git_env) == own:
        return None
    return f"`{what[0]}` gives git another hooks folder than this repo's, so its hooks do not run"


def strays(target: str, env: dict[str, str], stray: bool) -> bool:
    """Whether a `cd` or `-C` to TARGET, from a folder that is (STRAY) or is not a guess, ends in
    one that is: resolve_dir stays where it is for a loop's variable, say."""
    place = os.path.expanduser(expand(target, env, unknown=None))
    return "$" in place or "`" in place or (stray and not os.path.isabs(place))


def points_away(
    value: str, cmd: Command, root: Path | None, env: dict[str, str], chmods: bool
) -> str | None:
    """Why core.hooksPath set to VALUE in the repo at ROOT, None when that is not known, would
    leave it without hooks, or None. CHMODS: the line runs a chmod."""
    place = os.path.expanduser(expand(value, env, unknown=None))
    if "$" in place or "`" in place:
        return (
            "core.hooksPath would point at a folder this check cannot know, which may hold no "
            "hook. Name the folder as it is"
        )
    if (root is None or not root.is_dir()) and not os.path.isabs(place) and place:
        return None  # in a repo not known, or that this line makes: what it holds cannot be seen
    root = root or cmd.cwd
    folder = os.path.realpath(root / place)
    if place and (holds_hook(folder, chmods) or folder == hooks_folder(cmd, root)):
        return None
    return (
        f"core.hooksPath would point at {place!r}, which holds no hook, so git would run none; "
        "put the hooks there in a call of its own first"
    )


class Shell:
    """What a line has set by the time a command runs: the folder, the variables and, of these,
    the ones it exports, so that git gets them."""

    stray = False  # the folder is a guess

    def __init__(self, cwd: Path) -> None:
        self.cwd = cwd
        self.env = {**os.environ, "PWD": str(cwd)}
        self.exported: dict[str, str] = {}
        self.dirstack: list[Path] = []

    def copy(self) -> Shell:
        """A subshell's own, whose changes end with it."""
        new = Shell(self.cwd)
        new.stray = self.stray
        new.env, new.exported = dict(self.env), dict(self.exported)
        new.dirstack = list(self.dirstack)
        return new

    def known(self, word: str) -> str:
        """WORD with the two substitutions that name a folder here run."""
        word = word.replace("$(pwd)", self.env["PWD"])
        if TOP_CODE in word:
            top = run_git(self.cwd, [], "rev-parse", "--show-toplevel")
            word = word.replace(TOP_CODE, top.strip()) if top else word
        return word

    def read(self, word: str) -> tuple[str, str]:
        """The variable that the assignment WORD sets, and its value; `NAME+=` appends."""
        name, _, value = word.partition("=")
        value = expand(self.known(value), self.env)
        if name.endswith("+"):
            name = name[:-1]
            value = self.env.get(name, "") + value
        return name, value

    def assign(self, word: str) -> str:
        """Run the assignment WORD; the variable's name."""
        name, value = self.read(word)
        self.env[name] = value
        if name in self.exported or name in os.environ:
            self.exported[name] = value
        return name

    def declare(self, argv: list[str]) -> None:
        """Run ARGV, an `export`, `declare` or the like."""
        signs = {flag: a[0] for a in argv[1:] if a[:1] in {"-", "+"} for flag in a[1:]}
        ends = "n" in signs if argv[0] == "export" else signs.get("x") == "+"
        for word in argv[1:]:
            name = self.assign(word) if ASSIGNMENT_RE.match(word) else word
            if ends:
                self.exported.pop(name, None)
            elif name in self.env and (argv[0] == "export" or "x" in signs):
                self.exported[name] = self.env[name]

    def handed(self, ahead: list[str]) -> dict[str, str]:
        """The variables of this line that a command gets with the words AHEAD of it: its own
        assignments, and an `env` that drops some."""
        out = dict(self.exported)
        for k, word in enumerate(ahead):
            if ASSIGNMENT_RE.match(word):
                name, value = self.read(word)
                out[name] = value
            elif wrapper_name(word) == "env":
                options = unwrap_wrappers(ahead[k:])[2][0][1]
                for j, option in enumerate(options):
                    if option in {"-i", "--ignore-environment"}:
                        out.clear()
                    elif option in {"-u", "--unset"}:
                        out.pop(options[j + 1], None)
                    elif option.startswith(("-u", "--unset=")):
                        out.pop(option.removeprefix("--unset=").removeprefix("-u"), None)
        return out


class Walk:
    """Read a parsed line in the order bash runs it, and check each git command."""

    def __init__(self, guards: Guards, chmods: bool) -> None:
        self.guards = guards
        self.chmods = chmods

    def run(self, items: List, shell: Shell) -> None:
        for and_or in items:
            for _, pipeline in and_or:
                alone = len(pipeline.members) == 1
                for node in pipeline.members:  # each member of a pipe is a subshell
                    self.node(node, shell if alone else shell.copy())

    def node(self, node: Node, shell: Shell) -> None:
        if isinstance(node, Block):
            shell = shell.copy() if node.subshell else shell
            for items in node.lists:
                self.run(items, shell)
        elif isinstance(node, Simple):
            for block in node.subs:
                self.node(block, shell)
            try:
                self.simple(node, shell)
            except Exception as exc:  # one broken check must not skip the next command
                self.guards.errors.append(f"{' '.join(node.words)[:80]}: {exc}")

    def simple(self, simple: Simple, shell: Shell) -> None:
        if simple.assigns:
            for word in simple.words:
                shell.assign(word)
        if not simple.argv:
            return
        argv = [shell.known(w) for w in simple.argv]
        name = Path(argv[0]).name
        if name in DECLARERS:
            shell.declare(argv)
        elif name == "unset":
            for var in argv[1:]:
                shell.exported.pop(var, None)
                shell.env.pop(var, None)
        elif name in {"cd", "pushd", "popd"}:
            back = argv[-1] in {"cd", "-", "popd"}  # home, or where the line came from
            shell.stray = not back and strays(argv[-1], shell.env, shell.stray)
            shell.cwd = change_dir(argv, shell.cwd, shell.env, shell.dirstack)
        elif name == "git":
            cwd, stray = shell.cwd, shell.stray
            for target in unwrap(simple.words)[1]:  # `env -C DIR`
                stray = strays(target, shell.env, stray)
                cwd = resolve_dir(cwd, target, shell.env)
            for flag, target in zip(argv, argv[1:]):  # noqa: B905, RUF007 (Python 3.9 has neither)
                stray = strays(target, shell.env, stray) if flag == "-C" else stray
            cmd = parse_git(argv, cwd, shell.env)
            if cmd is not None:
                ahead = simple.words[: len(simple.words) - len(argv)]
                resolve_alias(cmd)
                if cmd.sub in HOOKED:
                    why = self.reason(cmd, shell.handed(ahead), shell.env, stray)
                    self.guards.deny_skipped_hooks(why, cmd)

    def reason(
        self, cmd: Command, sets: dict[str, str], env: dict[str, str], stray: bool
    ) -> str | None:
        """Why CMD skips the hooks of its repo, or None. SETS holds the variables this line hands
        git, ENV every variable known here. STRAY: the repo is a guess."""
        if cmd.sub == "config":
            value = config_sets(cmd.args)
            if value is None:
                return None
            root = None if stray else top_of(self.guards, cmd)
            return points_away(value, cmd, root, env, self.chmods)
        word = no_verify(cmd.sub, option_words(cmd.args, env))
        if word:
            return f"`git {cmd.sub} {word}` skips this repo's git hooks"
        for name, skips in SWITCHES.items():
            if name in sets and skips(sets[name]):
                return f"`{name}={sets[name]}` makes the hook manager skip hooks"
        return moved(self.guards, cmd, sets, env)


def check(guards: Guards, text: str, cwd: Path) -> None:
    """Refuse, through GUARDS, each git command of TEXT (strip_heredocs's output), run in CWD,
    that skips the hooks."""
    items = parse(text)
    chmods = any(Path(w).name == "chmod" for s in commands(items) for w in s.argv)
    Walk(guards, chmods).run(items, Shell(cwd))
