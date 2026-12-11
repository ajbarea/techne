"""The checks behind git_guards.py, the phylax guard on git and gh commands.

git_guards.py decides whether a Bash command names git or gh and imports this module only
then, so its bytecode is cached between runs; check() takes the parsed hook input from there.
body_gate, secret_scan, shutil, subprocess and tempfile load in the checks that use them, so
a command that runs no git and commits, pushes or posts nothing does not pay for them.

Parsing is best effort: a command run from text other than the line's own words is not seen
(`$(...)` or backquotes as a command word, `su -c`, `script -c`, `watch`, a runner such as `uv
run`, `npx` or `flock`, a command word spelled with quotes or a backslash, a substitution in
an unquoted heredoc body, a shell fed on stdin: `bash <<EOF`, `... | bash`, `source <(...)`);
`eval`, `bash -c`, trap texts, command substitutions in a word (`$(...)` quoted or not,
backquotes) and the commands find -exec, xargs and parallel run are read as commands.
block_gh_implicit_repo fails closed: a gh write naming no repo passes only on a line
unresolved_form reads whole; on any other it refuses with one fix, `-R OWNER/REPO`.
Runs on the system python3, so it stays compatible with 3.9 (macOS's).
"""

from __future__ import annotations

import itertools
import json
import os
import re
import shlex
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hook_output
from git_options import (
    ATTRIBUTION,
    BLOCKING,
    BODIES,
    COMMITS_MD,
    IMPLICIT_REPO,
    MAIN_CHECKOUT,
    SECRETS,
    blocking_on,
    failed,
    option_on,
    time_left,
    unchecked,
)

# Not typing's: importing typing (and NamedTuple's annotationlib on 3.14) costs every hook run
# milliseconds; type checkers read a module-level TYPE_CHECKING = False the same way.
TYPE_CHECKING = False
if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from typing import Any


class LazyPattern:
    """A pattern compiled on its first use: compiling every pattern on import cost each git or
    gh hook run about 1.7 ms on python3 3.14, though most runs use a few. After that use, its
    methods are this object's own attributes, so later calls go straight to them."""

    METHODS = ("match", "search", "fullmatch", "sub", "subn", "split", "finditer", "findall")

    def __init__(self, pattern: str, flags: int = 0) -> None:
        self.pattern, self.flags = pattern, flags

    def __getattr__(self, name: str) -> Any:
        compiled = re.compile(self.pattern, self.flags)
        for method in self.METHODS:
            setattr(self, method, getattr(compiled, method))
        return getattr(compiled, name)


ATTRIBUTION_RE = LazyPattern(
    r"Claude-Session|claude\.ai/code/session|Co-Authored-By\s*[:=]\s*Claude"
    r"|Generated with \[?Claude Code",
    re.IGNORECASE,
)
# Exact case: a tracked docs/commits.md page is not the scratchpad.
SCRATCH_NAME = "COMMITS.md"
MAX_MESSAGE_FILE = 1 << 20
# Per git call. A commit runs at most six, inside register.ts's 40 s and hooks.json's 60 s.
GIT_TIMEOUT = 5
FALSE_VALUES = {"false", "no", "off", "0"}
# Never run a repo's fsmonitor, and print paths raw so a basename check sees them.
GIT_BASE = ("git", "-c", "core.fsmonitor=false", "-c", "core.quotePath=false")

# shlex joins adjacent punctuation, so a separator is any run of these, such as "&&\n".
SEPARATOR_RE = LazyPattern(r"^[;&|()\n]+$")
REDIRECT_RE = LazyPattern(r"^[<>&]*[<>][<>&]*$")
# `NAME=`, `NAME+=`, and `NAME[i]=` (bash refuses an element before a command, then runs it).
ASSIGNMENT_RE = LazyPattern(r"^[A-Za-z_][A-Za-z0-9_]*(?:\[[^\]]*\])?\+?=")
HEREDOC_RE = LazyPattern(r"<<(-?)\s*\\?(['\"]?)([A-Za-z_][\w.-]*)\2")
VAR_RE = LazyPattern(r"\$(?:\{(\w+)\}|(\w+))")
# Marker groups split_subcommands emits around a `( ... )` subshell or `$(...)`.
PUSH, POP = "\0(", "\0)"
# Marker groups split_subcommands emits for `&&`, `||` and the end of a list.
AND, OR, SEP = "\0&&", "\0||", "\0;"
# A marker group for "from here the shell may be in a folder this check cannot know" (a
# command find -execdir runs, a line whose compounds did not read): no command, so no
# variable a line or the environment sets can name a folder for it.
SOMEWHERE = "\0?"
# A value this check cannot know, as a variable's value: it names no repo and no folder.
UNKNOWN = "\0?"
# An option taking a value that stands in for an unknown word, and how many unknown words
# names_repo reads both ways before it stops.
DANGLING = "-\x01"
# gh_args' stand-in for an unknown word that was not quoted: it may vanish or split.
HOLE = "\0h"
MAX_HOLES = 4
# One control operator; shlex joins a run of them into one token (`);`, `&&\n`).
OPERATOR_RE = LazyPattern(r"\|\||&&|\|&|;;&?|;&|[;&|()\n]")
# A quoted or backslash-escaped piece of a command, and the stand-ins tokenize gives the
# operator characters in it so shlex keeps them in a word (`find -exec cmd \;`, `-b ';'`).
# Spans whose operator characters are text to the line: quotes, an escape, and a backquoted
# substitution (its own commands run in a subshell, read by hidden_substitutions).
QUOTED_RE = LazyPattern(r"'[^']*'|\"(?:[^\"\\]|\\.)*\"|`(?:[^`\\]|\\.)*`|\\.", re.DOTALL)
# Characters a quoted span keeps as text, each swapped for a private-use stand-in while shlex
# splits the line; a backquoted span keeps its blanks too, since shlex does not read backquotes.
# Braces and commas too, so a quoted `{a,b}` is never brace-expanded nor a reserved `{`.
OP_MARKS = str.maketrans(
    {c: chr(0xE000 + i) for i, c in enumerate(";&|()<>\n")}
    | {c: chr(0xE00A + i) for i, c in enumerate("{},")}
)
BQ_MARKS = str.maketrans(
    {c: chr(0xE000 + i) for i, c in enumerate(";&|()<>\n \t")}
    | {c: chr(0xE00A + i) for i, c in enumerate("{},")}
)
OP_UNMARKS = str.maketrans(
    {chr(0xE000 + i): c for i, c in enumerate(";&|()<>\n \t")}
    | {chr(0xE00A + i): c for i, c in enumerate("{},")}
)
OP_MARK_RE = LazyPattern("[\ue000-\ue00c]")


class Word(str):
    """A token holding a quoted or escaped operator character: always a word, never an
    operator, though it compares equal to one (find's `\\;` is still its `;`)."""


class OpenWord(Word):
    """A Word holding an unquoted backquoted span with a blank in it (`x=`echo a``): bash
    splits what it outputs, so unlike a quoted word with a blank it may become any words."""


def quoted_blank(word: str) -> bool:
    """Whether WORD has a blank that says it was quoted: one word whatever it expands to."""
    return not isinstance(word, OpenWord) and any(c.isspace() for c in word)


# Global git options that take the next token as their value.
GIT_GLOBAL_VALUE = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env"}
# git commit options that take a value; the message-bearing ones are read below.
COMMIT_SHORT_VALUE = set("mFcCt")
# Short options whose value is optional and attached only: `-uall`, `-S<keyid>`.
COMMIT_SHORT_ATTACHED = set("uS")
COMMIT_LONG_VALUE = {
    "--message",
    "--file",
    "--reuse-message",
    "--reedit-message",
    "--template",
    "--author",
    "--date",
    "--cleanup",
    "--fixup",
    "--squash",
    "--trailer",
    "--pathspec-from-file",
}
# Long options matched by unique prefix, as git does (`--mess` is `--message`).
COMMIT_LONG_KNOWN = COMMIT_LONG_VALUE | {"--all", "--include", "--only"}
ADD_SUBCOMMANDS = {"add", "stage"}
# Words that run the next command: wrapper -> (flags taking a value, flags naming a dir).
# A wrapper named by its path (`/usr/bin/sudo`) is the same wrapper.
WRAPPERS: dict[str, tuple[set[str], set[str]]] = {
    "env": ({"-u", "-S", "--unset", "--split-string"}, {"-C", "--chdir"}),
    "command": (set(), set()),
    "builtin": (set(), set()),
    "exec": ({"-a"}, set()),
    "time": ({"-f", "-o", "--format", "--output"}, set()),
    "nice": ({"-n", "--adjustment"}, set()),
    "nohup": (set(), set()),
    "coproc": (set(), set()),
    "setsid": (set(), set()),
    "ionice": (
        {"-c", "-n", "--class", "--classdata"},
        set(),
    ),
    "unbuffer": (set(), set()),
    "doas": ({"-u", "-C"}, set()),
    "stdbuf": ({"-i", "-o", "-e", "--input", "--output", "--error"}, set()),
    "timeout": ({"-k", "-s", "--kill-after", "--signal"}, set()),
    "gtimeout": ({"-k", "-s", "--kill-after", "--signal"}, set()),  # Homebrew coreutils
    "sudo": (
        {"-u", "-g", "-h", "-p", "-C", "-r", "-t", "-U", "-R", "-T", "--user", "--group", "--host"}
        | {"--prompt", "--close-from", "--chroot", "--role", "--type", "--other-user"}
        | {"--command-timeout", "--login-class"},
        {"-D", "--chdir"},
    ),
    "xargs": (
        {"-I", "-d", "-L", "-P", "-a", "-E", "-s", "-n", "--delimiter", "--arg-file", "--max-args"}
        | {"--max-chars", "--max-procs", "--process-slot-var"},
        set(),
    ),
}
# Each wrapper's long options that take no value, or one only after `=`: with WRAPPERS' own,
# the names a long option's unique prefix (`--uns`, as getopt_long reads it) resolves among.
WRAPPER_SWITCHES: dict[str, set[str]] = {
    "env": {"--ignore-environment", "--null", "--block-signal", "--default-signal"}
    | {"--ignore-signal", "--list-signal-handling", "--debug", "--help", "--version"},
    "time": {"--append", "--verbose", "--portability", "--quiet", "--help", "--version"},
    "nice": {"--help", "--version"},
    "ionice": {"--ignore", "--pid", "--pgid", "--uid", "--help", "--version"},
    "stdbuf": {"--help", "--version"},
    "timeout": {"--foreground", "--preserve-status", "--verbose", "--help", "--version"},
    "gtimeout": {"--foreground", "--preserve-status", "--verbose", "--help", "--version"},
    "setsid": {"--ctty", "--fork", "--wait", "--help", "--version"},
    "nohup": {"--help", "--version"},
    "sudo": {"--askpass", "--background", "--bell", "--edit", "--help", "--list", "--login"}
    | {"--non-interactive", "--preserve-env", "--preserve-groups", "--remove-timestamp"}
    | {"--reset-timestamp", "--set-home", "--shell", "--stdin", "--validate", "--version"},
    "xargs": {"--eof", "--exit", "--help", "--interactive", "--max-lines", "--no-run-if-empty"}
    | {"--null", "--open-tty", "--replace", "--show-limits", "--verbose", "--version"},
}


SPLIT = ("-S", "--split-string")
ENV_ESCAPES = {"f": "\f", "n": "\n", "r": "\r", "t": "\t", "v": "\v", "#": "#", "$": "$"}
ENV_ESCAPES.update({"\\": "\\", '"': '"', "'": "'"})
ENV_BLANKS = " \t\n\v\f\r"
ENV_VARS_RE = LazyPattern(r"(?:\$\{\w+\})*")


def env_split(text: str) -> list[str] | None:
    """The words GNU env's -S makes of TEXT: blanks part words, `\\_` too outside quotes (a
    space inside double quotes), `#` at a word's start begins a comment, `\\c` ends the text,
    single quotes keep all but `\\\\` and `\\'`, and `${NAME}` stays as written for the
    checks to read as unknown. None where env refuses the text (another `$`, an unknown
    escape, an open quote): it then runs nothing."""
    words: list[str] = []
    cur: list[str] = []
    started = False
    quote = ""
    i, n = 0, len(text)

    def flush() -> None:
        nonlocal started
        if cur or started:
            words.append("".join(cur))
        cur.clear()
        started = False

    while i < n:
        c = text[i]
        if quote == "'":
            if c == "'":
                quote = ""
            elif c == "\\" and text[i + 1 : i + 2] in ("\\", "'"):
                cur.append(text[i + 1])
                i += 1
            else:
                cur.append(c)
            i += 1
            continue
        if c == "\\":
            d = text[i + 1 : i + 2]
            if d == "c":
                break
            if d == "_":
                cur.append(" ") if quote else flush()
            elif d in ENV_ESCAPES:
                cur.append(ENV_ESCAPES[d])
            else:
                return None
            started = True if quote or d != "_" else started
            i += 2
            continue
        if c == "$":
            end = text.find("}", i)
            if text[i + 1 : i + 2] != "{" or end < 0 or not NAME_WORD_RE.match(text[i + 2 : end]):
                return None
            cur.append(text[i : end + 1])
            i = end + 1
            continue
        if quote == '"':
            if c == '"':
                quote = ""
            else:
                cur.append(c)
            i += 1
            continue
        if c in ENV_BLANKS:
            flush()
        elif c == "#" and not started and ENV_VARS_RE.fullmatch("".join(cur)):
            # After nothing, or after `${NAME}`s that may be empty, env reads a comment: read
            # it as one, so no word env may drop counts here.
            flush()
            break
        elif c in "'\"":
            quote, started = c, True
        else:
            cur.append(c)
        i += 1
    if quote:
        return None
    flush()
    return words


# Short options that take a value only attached to them (GNU xargs' -e, -i and -l).
WRAPPER_OPTIONAL = {"xargs": {"-e", "-i", "-l"}}


def long_option(name: str, known: set[str]) -> str:
    """NAME (`--uns`) as getopt_long reads it among KNOWN: itself when known, else the one
    option it is a prefix of; as written when none or several are."""
    if name in known:
        return name
    hits = [o for o in known if o.startswith(name)]
    return hits[0] if len(hits) == 1 else name


# Shell keywords that can precede a command in a list or compound command.
RESERVED = {"{", "}", "!", "if", "then", "else", "elif", "fi", "do", "done", "while", "until"}
CD_FLAGS = {"-L", "-P", "-e", "-@"}
# `$(cat FILE)` or `$(< FILE)` inside a message value.
CAT_SUBST_RE = LazyPattern(r"\$\(\s*(?:cat\s+|<\s*)([^\s()<]+)\s*\)")
# Redirections and commands that create the file they name.
CREATE_REDIRECTS = {">", ">>", ">|", "&>", "&>>"}
CREATORS = {"touch", "tee", "cp", "mv", "install"}
# Commands whose arguments become file content, for a message file the command writes.
WRITERS = {"echo", "printf"}
GH_GLOBAL_VALUE_FLAGS = {"-R", "--repo"}
# gh command groups that never act on the repo gh resolves, or only read it (none of their
# subcommands calls BaseRepo to write); every other group is checked, so a group this list does
# not know (a newer gh, an extension) is checked too. `scripts/gh_commands.py --check` fails
# when gh has an alias of a group listed here, or a help topic, that this list lacks.
GH_NO_REPO = {
    "auth", "browse", "codespace", "cs", "gist", "org", "alias", "attestation",
    "completion", "config", "copilot", "extension", "ext", "extensions", "gpg-key", "help",
    "licenses", "preview", "search", "ssh-key", "status", "version", "ruleset", "rs", "event",
    "at",
}  # fmt: skip
# gh's help topics (`gh reference`): help text only. `scripts/gh_commands.py --check` fails
# when gh's list differs, so a topic that becomes a command group is checked again.
GH_HELP_TOPICS = {
    "accessibility", "actions", "environment", "exit-codes", "formatting", "mintty",
    "reference", "telemetry",
}  # fmt: skip
GH_NO_REPO |= GH_HELP_TOPICS
# In a checked group, the subcommands that never change the resolved repo.
GH_REPO_READS = {
    "pr": {"view", "list", "ls", "status", "checks", "diff", "checkout", "co"},
    "issue": {"view", "list", "ls", "status"},
    "label": {"list", "ls"},
    "release": {"view", "list", "ls", "download", "verify", "verify-asset"},
    "workflow": {"view", "list", "ls"},
    "run": {"view", "list", "ls", "watch", "download"},
    "cache": {"list", "ls"},
    "variable": {"list", "ls", "get"},
    "secret": {"list", "ls"},
    "discussion": {"view", "list", "ls"},
    "agent-task": {"view", "list", "ls"},
    # publish writes to the resolved repo; the rest install or read skills.
    "skill": {"install", "list", "ls", "preview", "search", "update"},
    # link and unlink act on the resolved repo; the rest on a project of an owner.
    "project": {
        "close", "copy", "create", "delete", "edit", "field-create", "field-delete", "field-list",
        "item-add", "item-archive", "item-create", "item-delete", "item-edit", "item-list",
        "list", "ls", "mark-template", "view",
    },
    "repo": {
        "view", "list", "ls", "clone", "create", "new", "set-default", "sync",
        "license", "gitignore", "credits", "garden", "read-file", "read-dir",
    },
}  # fmt: skip
# The nested subcommands that only read (`gh repo deploy-key list`); the group alone prints help.
GH_NESTED_READS = {"list", "ls", "view", "download"}
# `gh secret` and `gh variable` act on an organization with a non-empty one of these, or on
# the user with one of these on, not on a repo.
GH_ORG_FLAGS = {"-o", "--org"}
GH_USER_FLAGS = {"-u", "--user"}
# A repo as -R or GH_REPO names it: [HOST/]OWNER/NAME, or its URL.
GH_REPO_RE = LazyPattern(r"^(?:https?://)?(?:[\w.-]+/)?[\w.-]+/[\w.-]+?(?:\.git)?/?$")
REPO_NAME_RE = LazyPattern(r"^[\w.-]+$")
# An issue or PR URL as the first argument names its repo itself.
GH_ITEM_URL_RE = LazyPattern(r"^https?://[^/\s]+/[^/\s]+/[^/\s]+/(?:pull|issues)/\d+(?:[/#?]\S*)?$")
# gh api fills these from the resolved repo; a request with fields or --input is a POST.
GH_API_PLACEHOLDER_RE = LazyPattern(r"\{owner\}|\{repo\}|:owner\b|:repo\b")
GH_API_FIELDS = {"-f", "--raw-field", "-F", "--field", "--input"}
GH_API_READS = {"GET", "HEAD", "OPTIONS"}
# A GraphQL document that only reads: it opens with `query` or `{` and holds no mutation and
# no command substitution (`$name` is a GraphQL variable).
GH_GRAPHQL_READ_RE = LazyPattern(r"^\s*(?:query\b|\{)(?!.*\bmutation\b)(?!.*(?:\$\(|`))", re.S)
# A `git remote -v` line's URL and kind, as gh's remoteRE reads it: the URL is the last word
# before the kind (a partial clone's fetch line ends `[blob:none]`).
REMOTE_LINE_RE = LazyPattern(r"(?:.*\s)?(\S+)\s+\((fetch|push)\)(?: \[[^\]]*\])?$", re.DOTALL)
# The URL schemes gh parses as written (git.ParseURL's isPossibleProtocol, case-sensitive);
# any other URL with a colon it reads as scp-like `HOST:PATH`.
GH_URL_SCHEMES = (
    "ssh:", "git+ssh:", "git:", "http:", "git+https:", "https:", "ftp:", "ftps:", "file:",
)  # fmt: skip
URL_SCHEME_RE = LazyPattern(r"^([A-Za-z][A-Za-z0-9+.-]*):")
URL_HOST_RE = LazyPattern(r"[A-Za-z0-9._~!$&'()*+,;=-]+")
PERCENT_RE = LazyPattern(r"%([0-9A-Fa-f]{2})")
PERCENT_BAD_RE = LazyPattern(r"%(?![0-9A-Fa-f]{2})")
ADD_INTERACTIVE = {"-p", "--patch", "-i", "--interactive", "-e", "--edit"}
# gh pr subcommands that write a PR title/body, or (merge) the squash commit message.
GH_PR_WRITERS = {"create", "new", "edit", "merge"}
GH_TEXT = {"-t": "text", "--title": "text", "--subject": "text", "-b": "text", "--body": "text"}
GH_FILE = {"-F": "file", "--body-file": "file", "-T": "file", "--template": "file"}
# gh subcommands that write an issue, PR or comment body, and that body's kind (body_gate).
GH_BODY_KINDS = {
    ("pr", "create"): "PR",
    ("pr", "new"): "PR",
    ("pr", "edit"): "PR",
    ("issue", "create"): "issue",
    ("issue", "new"): "issue",
    ("issue", "edit"): "issue",
    ("pr", "comment"): "comment",
    ("issue", "comment"): "comment",
    ("pr", "review"): "comment",
}
GH_BODY_TEXT = {"-b", "--body"}
# `gh pr create` options that build the body from commit messages.
GH_FILL = {"-f", "--fill", "--fill-first", "--fill-verbose"}
# A heredoc's opener (`<<EOF`, `<<-'EOF'`), not a here-string (`<<<`).
# strip_heredocs writes each heredoc's delimiter as this sentinel, numbered as `bodies`.
SENTINEL_RE = LazyPattern("\x00H(\\d+)\x00")
# A command substitution reading a heredoc, `$(cat <<EOF ...)`, after strip_heredocs.
HEREDOC_SUBST_RE = LazyPattern("\\$\\(([^()]*\x00H\\d+\x00[^()]*)\\)")
# A word of a heredoc redirection after strip_heredocs: `<<`, `<<-`, the sentinel or both.
HEREDOC_WORD_RE = LazyPattern("(?:<<-?)?(?:-?\x00H\\d+\x00)?")
# Paths gh reads as stdin, as it reads `-`.
STDIN_PATHS = {"/dev/stdin", "/dev/fd/0", "/proc/self/fd/0"}
# The place `resolve` tags an unknown command's output with, ` #3)`, never shown.
TAG_RE = LazyPattern(r" #\d+\)")
# A command substitution with no other inside it, `$(...)`.
SUBST_RE = LazyPattern(r"\$\(([^()]*)\)")
# strip_heredocs's sentinel for a file read `$(cat FILE)` captured by `capture`.
READ_RE = LazyPattern("\x00R(\\d+)\x00")
# A variable left in a body once the known ones are expanded: set some other way.
UNSET_VAR_RE = LazyPattern(r"\$(?:\{[^}]{0,200}\}|[A-Za-z_]\w*)")
# Commands that print one short line, and the words a body counts for it.
SHORT_OUTPUT = {
    ("git", "rev-parse"): 1,
    ("git", "branch", "--show-current"): 1,
    ("date",): 6,
    ("pwd",): 1,
    ("basename",): 1,
}
# Commands that read the files they name and write none.
READERS = {
    "cat",
    "head",
    "tail",
    "wc",
    "grep",
    "rg",
    "less",
    "more",
    "ls",
    "stat",
    "file",
    "diff",
    "cmp",
    "test",
    "[",
    "echo",
    "printf",
    "true",
    "false",
    "jq",
    "realpath",
    "readlink",
    "basename",
    "dirname",
    "cut",
    "tr",
    "chmod",
    "chown",
    "awk",
}
# Readers that write the files they name given one of these options, short ones
# also inside a cluster (`sed -Ei`, `sort -uo x`).
IN_PLACE = {"sed": ("i", "--in-place"), "sort": ("o", "--output"), "awk": ("i", "--include")}
# Builtins that assign their `NAME=VALUE` words, as a bare assignment does.
DECLARERS = {"export", "declare", "local", "typeset", "readonly"}
# An expansion this check cannot know, in a `gh api` path.
# The expansions in a word (`${C/x/}`, `$(...)`, backquotes, `$C`), whose `/` is no path's.
EXPANSION_RE = LazyPattern(r"\$\{[^}]*\}|\$\([^)]*\)|`[^`]*`|\$\w+")
# A brace expansion (`{cd,..}`), which bash turns into several words.
BRACE_RE = LazyPattern(r"\{[^{}]*,[^{}]*\}")
UNKNOWN_PART_RE = LazyPattern(r"\$\([^()]*\)|\$\{[^}]*\}|\$\w+|\$$|`")
NAMED_ENDPOINT_RE = LazyPattern(r"^/?repos/[^/$`{}\s]+/[^/$`{}\s]+(?:/|$)")
GH_BODY_FILE = {"-F", "--body-file"}
# The gh api REST paths whose `body` field is an issue, PR or comment.
GH_API_KINDS = (
    (
        LazyPattern(r"repos/[^/\s]+/[^/\s]+/(?:issues|pulls)/(?:\d+/comments|comments/\d+)/?$"),
        "comment",
    ),
    (LazyPattern(r"repos/[^/\s]+/[^/\s]+/pulls/\d+/reviews(?:/\d+)?/?$"), "comment"),
    (LazyPattern(r"repos/[^/\s]+/[^/\s]+/pulls/(?:\d+/)?comments/\d+/replies/?$"), "comment"),
    (LazyPattern(r"repos/[^/\s]+/[^/\s]+/pulls(?:/\d+)?/?$"), "PR"),
    (LazyPattern(r"repos/[^/\s]+/[^/\s]+/issues(?:/\d+)?/?$"), "issue"),
)
# git add flags that pick hunks or only report; the temporary index takes whole paths instead.
ADD_REPLAY_DROP = ADD_INTERACTIVE | {"-n", "--dry-run", "--ignore-missing"}
PUSH_VALUE = {"--repo", "-o", "--push-option", "--receive-pack", "--exec"}
PUSH_ALL = {"--all", "--branches"}
# A replayed add runs the repo's clean filters (git-lfs, git-crypt) on whole files.
ADD_TIMEOUT = 20
PUSH_DELETE = {"-d", "--delete"}
# Subcommands the guards act on or track; anything else may be an alias.
KNOWN_SUBS = {"add", "stage", "commit", "push", "status", "diff", "log", "show"}
# git subcommands that can create or move a ref before a later `git push` in the same command
# line runs; the push scan then cannot know its range at hook time and widens.
REF_MOVERS = {
    "checkout",
    "switch",
    "merge",
    "rebase",
    "reset",
    "pull",
    "cherry-pick",
    "am",
    "branch",
    "commit",
    "tag",
    "revert",
    "stash",
    "update-ref",
    "symbolic-ref",
    "worktree",
}


def repo_key(key: str) -> str:
    head, *rest = key.split("_")
    return "phylax." + head + "".join(part.capitalize() for part in rest)


class GitUnavailable(Exception):
    """git did not run or did not finish, so a check cannot tell what it would stage."""


# Set by the first git call that fails to run; later calls fail at once, so one hung git costs
# one GIT_TIMEOUT rather than one per call, well inside the hook's own timeout.
_git_down: str | None = None


def run_git(
    cwd: Path,
    repo_args: list[str],
    *args: str,
    check: bool = True,
    env: Mapping[str, str | None] | None = None,
    timeout: float = GIT_TIMEOUT,
) -> str | None:
    """Stdout of a git call, or None when git exits non-zero; `check=False` keeps stdout on any
    exit; `env` adds variables such as GIT_INDEX_FILE, and removes those set to None. Raises
    GitUnavailable when git cannot start or times out, so the check fails closed. A call given
    its own `timeout` (a replayed add, whose clean filters may be slow) does not mark git down
    for the calls after it."""
    global _git_down
    if _git_down is not None:
        raise GitUnavailable(_git_down)
    import subprocess

    try:
        limit = time_left(timeout)
    except TimeoutError as exc:
        raise GitUnavailable(str(exc)) from exc

    given = {**os.environ, "GIT_OPTIONAL_LOCKS": "0", **(env or {})}
    full = {k: v for k, v in given.items() if v is not None}
    try:
        proc = subprocess.run(
            [*GIT_BASE, "-C", str(cwd), *repo_args, *args],
            capture_output=True,
            text=True,
            timeout=limit,
            env=full,
        )
    except subprocess.TimeoutExpired as exc:
        why = f"git {args[0] if args else ''} timed out after {limit:g}s"
        if timeout == GIT_TIMEOUT:
            _git_down = why
        raise GitUnavailable(why) from exc
    except OSError as exc:
        _git_down = f"git could not run: {exc}"
        raise GitUnavailable(_git_down) from exc
    return proc.stdout if proc.returncode == 0 or not check else None


ARITH_SCAN = 2000


def in_arithmetic(stack: list[str]) -> bool:
    """Whether the innermost open frame, past plain `(` groups inside it, is arithmetic
    (`$(( (a<<b) ))`): there `<<` is a shift. A `$(` inside arithmetic runs commands."""
    for frame in reversed(stack):
        if frame != "(":
            return frame == "(("
    return False


def is_arith(text: str, start: int) -> bool:
    """Whether the `((` at TEXT[START] opens arithmetic: its inner paren closes right before the
    outer one (`((1+1))`, `((a*(b+c)))`), not earlier (`((cd a); (cd b))` is two subshells)."""
    depth, inner, j = 0, None, start
    # Arithmetic is short; looking no further than ARITH_SCAN keeps deep nesting linear.
    stop = min(len(text), start + ARITH_SCAN)
    while j < stop:
        char = text[j]
        if char in "'\"":  # a paren in quotes is text: skip to the closing quote
            j = text.find(char, j + 1)
            if j < 0:
                break
        elif char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 1 and inner is None:
                inner = j
            if depth == 0:
                return inner == j - 1
        j += 1
    # Past the scan, or never closed: read it as arithmetic. The other mistake, taking
    # arithmetic for subshells, would read its `<<` as a heredoc and hide the lines after it.
    return True


ANSI_C = {"a": "\a", "b": "\b", "e": "\x1b", "E": "\x1b", "f": "\f", "n": "\n", "r": "\r"}
ANSI_C.update({"t": "\t", "v": "\v", "\\": "\\", "'": "'", '"': '"', "?": "?"})
ANSI_C_NUMBER = (("x", 16, 2), ("u", 16, 4), ("U", 16, 8))


def ansi_c_escape(text: str, i: int) -> tuple[str, int]:
    """The character bash's `$'...'` makes of the escape whose letter is at TEXT[I], and how
    many characters it spans: `\\x63` is `c`, `\\143` too, `\\cA` a control character."""
    c = text[i]
    if c in ANSI_C:
        return ANSI_C[c], 1
    if c in "01234567":
        octal = text[i : i + 3]
        digits = octal[: next((k for k, d in enumerate(octal) if d not in "01234567"), 3)]
        return chr(int(digits, 8) & 0xFF), len(digits)
    for letter, base, most in ANSI_C_NUMBER:
        if c == letter:
            digits = re.match(rf"[0-9A-Fa-f]{{1,{most}}}", text[i + 1 :])
            hexes = digits.group(0) if digits else ""
            value = int(hexes, base) if hexes else -1
            if not 0 <= value <= 0x10FFFF or 0xD800 <= value <= 0xDFFF:
                return "\\" + c, 1  # no character: kept as written
            return chr(value), 1 + len(hexes)
    if c == "c" and i + 1 < len(text):
        if text[i + 1 : i + 3] == "\\\\":
            return "\x1c", 3  # `\\c\\\\`: control-backslash
        nxt = text[i + 1]
        return ("\x7f" if nxt == "?" else chr(ord(nxt.upper()) & 0x1F)), 2
    return "\\" + c, 1  # bash keeps an unknown escape as written


def ansi_c_decode(text: str) -> str:
    """The string bash's `$'TEXT'` makes, TEXT being what sits between its quotes."""
    out, i = [], 0
    while i < len(text):
        if text[i] == "\\" and i + 1 < len(text):
            char, size = ansi_c_escape(text, i + 1)
            if char == "\0":
                break  # bash's string ends at a NUL
            out.append(char)
            i += 1 + size
        else:
            out.append(text[i])
            i += 1
    return "".join(out)


def strip_heredocs(text: str) -> tuple[str, list[tuple[str, str, bool]]]:
    """Remove heredoc bodies and line continuations so the command tokenizes.

    Tracks quoting as bash does: `<<` inside quotes is literal, except inside a
    `$(...)` within double quotes, the `-m "$(cat <<'EOF' ...)"` commit idiom.
    Drops `#` comments and rewrites `$'...'` as a plain single-quoted string.
    Each heredoc's delimiter becomes a NUL-wrapped sentinel naming its index, so
    the value or redirection that opened it says which body is its own.
    Returns the stripped text and each heredoc as (the line that opened it, its body,
    whether its delimiter was quoted).
    """
    out: list[str] = []
    bodies: list[tuple[str, str, bool]] = []
    pending: list[tuple[str, bool, str, bool]] = []
    stack: list[str] = []  # "'", '"' or "$(" for each open quoting context
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        top = stack[-1] if stack else ""
        if ch == "\n" and pending:
            out.append(ch)
            i += 1
            for delim, dash, opener, quoted in pending:
                body: list[str] = []
                while i < n:
                    j = text.find("\n", i)
                    line = text[i:] if j < 0 else text[i:j]
                    i = n if j < 0 else j + 1
                    # Unquoted, bash joins a line ending in an odd run of backslashes to
                    # the next before it compares the line with the delimiter.
                    while not quoted and j >= 0 and (len(line) - len(line.rstrip("\\"))) % 2:
                        j = text.find("\n", i)
                        more = text[i:] if j < 0 else text[i:j]
                        i = n if j < 0 else j + 1
                        # `<<-` strips the joined line's leading tabs, not the continuation's.
                        line = line[:-1] + more
                    if (line.lstrip("\t") if dash else line) == delim:
                        break
                    body.append(line)
                bodies.append((opener, "\n".join(body), quoted))
            pending = []
            continue
        if top == "'":
            if ch == "'":
                stack.pop()
            out.append(ch)
            i += 1
            continue
        if ch == "\\" and i + 1 < n:
            if text[i + 1] != "\n":
                out.append(text[i : i + 2])
            i += 2
            continue
        if top == '"':
            if ch == '"':
                stack.pop()
            elif text.startswith("$(", i):
                stack.append("$(")
                out.append("$(")
                i += 2
                continue
            out.append(ch)
            i += 1
            continue
        if ch == "#" and top != "${" and (i == 0 or text[i - 1] in " \t\n;&|()"):
            j = text.find("\n", i)
            i = n if j < 0 else j
            continue
        if text.startswith("$'", i):
            # Where it ends first, as bash's lexer finds it (a backslash takes one character),
            # then what it holds: no escape can move its end.
            j = i + 2
            while j < n and text[j] != "'":
                j += 2 if text[j] == "\\" else 1
            decoded = ansi_c_decode(text[i + 2 : min(j, n)])
            out.append("'" + decoded.replace("'", "'\\''") + ("'" if j < n else ""))
            i = j + 1
            continue
        if ch in "'\"":
            stack.append(ch)
        elif text.startswith("$(", i):
            stack.append("$(")
            out.append("$(")
            i += 2
            continue
        elif text.startswith("${", i):
            stack.append("${")
            out.append("${")
            i += 2
            continue
        elif ch == "}" and top == "${":
            stack.pop()
        elif ch == "(" and top != "${":
            # `((` and `$((` open arithmetic, where `<<` is a shift: both parens are frames
            # of their own, so the `))` that closes it pops both. Any other `(` is a subshell,
            # a group or a process substitution that its own `)` closes.
            if text[i - 1 : i] == "(" and top in ("(", "$(") and is_arith(text, i - 1):
                stack[-1] = "(("
                stack.append("((")
            else:
                stack.append("(")
        elif ch == ")" and top in ("$(", "(", "(("):
            stack.pop()
        elif ch == "<" and in_arithmetic(stack):
            pass  # a shift, not a heredoc
        elif ch == "<":
            m = HEREDOC_RE.match(text, i)
            if m and not text.startswith("<<<", i) and not text.endswith("<", 0, i):
                start = text.rfind("\n", 0, i) + 1
                while start >= 2 and text[start - 2] == "\\":  # back over continued lines
                    start = text.rfind("\n", 0, start - 1) + 1
                stop = text.find("\n", i)
                opener = text[start : n if stop < 0 else stop]
                # A quoted delimiter (`'EOF'`, `"EOF"`, `\EOF`) keeps the body literal;
                # bash expands an unquoted one's `$VAR` and `$(...)`.
                quoted = bool(m.group(2)) or "\\" in m.group(0)
                # A CRLF opener's delimiter is `EOF\r`, as bash reads it.
                delim = m.group(3) + ("\r" if text[m.end() : m.end() + 2] == "\r\n" else "")
                pending.append((delim, m.group(1) == "-", opener, quoted))
                out.append(f"<<{m.group(1)}\x00H{len(bodies) + len(pending) - 1}\x00")
                i = m.end()
                continue
        out.append(ch)
        i += 1
    return "".join(out), bodies


def stdin_heredoc(group: list[str]) -> int | None:
    """The heredoc a subcommand reads on stdin (`<<` followed by its sentinel), not one
    inside a value; the last, as bash feeds the last of several."""
    found = None
    for j in range(len(group) - 1):
        if group[j] == "<<":
            m = SENTINEL_RE.fullmatch(group[j + 1].lstrip("-"))
            if m:
                found = int(m.group(1))
    return found


def unescape(text: str, keep: bool = False) -> str:
    r"""An unquoted heredoc's backslashes as bash reads them, left to right: `\\` is one
    backslash, `\$` and `\`` their character, a backslash-newline joins the lines, and
    any other backslash stays. KEEP marks the escaped `$` and backtick so a later
    expansion leaves them alone (`heredoc_text` puts them back)."""
    out: list[str] = []
    i = 0
    while i < len(text):
        ch = text[i]
        nxt = text[i + 1 : i + 2]
        if ch == "\\" and nxt in ("\\", "$", "`", "\n"):
            if nxt == "$":
                out.append("\x00D\x00" if keep else "$")
            elif nxt == "`":
                out.append("\x00B\x00" if keep else "`")
            elif nxt == "\\":
                out.append("\\")
            i += 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def last_redirect(group: list[str], ops: set[str]) -> int:
    """The place of the last of OPS in GROUP, -1 when there is none."""
    return max((j for j, t in enumerate(group) if t in ops), default=-1)


def stdin_redirect(group: list[str]) -> tuple[str, str] | None:
    """A subcommand's last stdin redirect that is no heredoc: `< FILE` or `<<< WORD`. A
    digit before `<` reads as an argument (`comment 12 < b.md`): the tokens lost the
    space that would tell it from a file descriptor."""
    found = None
    for j in range(len(group) - 1):
        if group[j] in {"<", "<<<"}:
            found = (group[j], group[j + 1])
    return found


def tokenize(text: str) -> list[str] | None:
    """The words and operators of TEXT. A token with a quoted or escaped operator character
    in it is a Word, so `find . -exec true \\; -exec gh ...` stays one command."""
    text = QUOTED_RE.sub(
        lambda m: m.group(0).translate(BQ_MARKS if m.group(0)[0] == "`" else OP_MARKS), text
    )
    lexer = shlex.shlex(text, posix=True, punctuation_chars=";&|()<>\n")
    lexer.whitespace = " \t\r"
    lexer.whitespace_split = True
    lexer.commenters = ""
    try:
        tokens = list(lexer)
    except ValueError:
        return None
    # shlex joins a run of punctuation: `$(< f)` gives `(<`, which must open a subshell
    # as `(` does, then redirect; a separator run (`);`) is split at its parens later.
    out: list[str] = []
    for tok in tokens:
        if OP_MARK_RE.search(tok):
            kind = OpenWord if "\ue008" in tok or "\ue009" in tok else Word
            out.append(kind(tok.translate(OP_UNMARKS)))
        elif len(tok) > 1 and set(tok) <= set("()<>") and set(tok) & set("()"):
            out.extend(re.findall(r"[()]|[<>]+", tok))
        else:
            out.append(tok)
    return out


def closing_paren(text: str, i: int) -> int | None:
    """The index of the `)` that closes a `$(` whose text starts at I, skipping quotes,
    escapes, backquotes and nested parens; None when it is not closed."""
    depth, n = 1, len(text)
    while i < n:
        c = text[i]
        if c == "\\":
            i += 2
            continue
        if c in "'`":
            end = text.find(c, i + 1) if c == "'" else backquote_end(text, i + 1)
            if end is None or end < 0:
                return None
            i = end + 1
            continue
        if c == '"':
            end = dquote_end(text, i + 1)
            if end is None:
                return None
            i = end + 1
            continue
        depth += c == "("
        depth -= c == ")"
        if not depth:
            return i
        i += 1
    return None


def backquote_end(text: str, i: int) -> int | None:
    """The index of the backquote that closes one opened just before I."""
    while i < len(text):
        if text[i] == "\\":
            i += 2
        elif text[i] == "`":
            return i
        else:
            i += 1
    return None


def dquote_end(text: str, i: int) -> int | None:
    """The index of the `"` that closes one opened just before I, past any `$(...)` in it."""
    while i < len(text):
        c = text[i]
        if c == "\\":
            i += 2
        elif c == '"':
            return i
        elif text.startswith("$(", i):
            end = closing_paren(text, i + 2)
            if end is None:
                return None
            i = end + 1
        else:
            i += 1
    return None


def hidden_substitutions(text: str) -> list[tuple[int, str, bool]]:
    """Each command substitution tokenize keeps inside one word, as (where it starts, its text,
    whether it sits in double quotes): a `$(...)` in double quotes and any backquoted one,
    not in single quotes; `$((...))` is arithmetic. An unquoted `$(...)` tokenize already
    splits into a subshell."""
    if "`" not in text and ('"' not in text or "$(" not in text):
        return []
    found: list[tuple[int, str, bool]] = []
    dq, i, n = False, 0, len(text)
    while i < n:
        c = text[i]
        if c == "\\":
            i += 2
        elif c == "'" and not dq:
            end = text.find("'", i + 1)
            if end < 0:
                break
            i = end + 1
        elif c == '"':
            dq = not dq
            i += 1
        elif c == "`":
            end = backquote_end(text, i + 1)
            if end is None:
                break
            found.append((i, re.sub(r"\\([$`\\])", r"\1", text[i + 1 : end]), dq))
            i = end + 1
        elif dq and text.startswith("$(", i) and not text.startswith("$((", i):
            end = closing_paren(text, i + 2)
            if end is None:
                break
            found.append((i, text[i + 2 : end], dq))
            i = end + 1
        else:
            i += 1
    return found


def splice_substitutions(
    text: str, groups: list[list[str]], lex: Callable[[str], list[str] | None] | None = None
) -> list[list[str]]:
    """GROUPS, the commands of TEXT as LEX (tokenize) splits them, with each command
    substitution tokenize left inside a word (hidden_substitutions) spliced in as a subshell
    just before the command whose word holds it, since bash expands a command's words before
    it runs it. That command is the last of the text before the substitution, split the same
    way; one that cannot be placed so is spliced at both ends of the line, so it is read in
    the first and in the last folder."""
    subs = hidden_substitutions(text)
    if not subs:
        return groups
    lex = lex or tokenize
    commands = [k for k, g in enumerate(groups) if not is_marker(g)]
    before: dict[int, list[list[str]]] = {}
    lost: list[list[str]] = []
    for start, sub, dq in subs:
        inner = command_groups(sub)
        if inner is None:
            inner = split_subcommands(rough_tokenize(sub))
        block = [[PUSH], *inner, [POP]]
        head = lex(text[:start] + ('X"' if dq else "X"))
        # The n-th command of the text before it is the n-th of the line: pipeline stages and
        # separators add marker groups only once the text after them is seen.
        n = sum(not is_marker(g) for g in split_subcommands(head)) if head else 0
        k = next((k for k in commands[n - 1 : n]), None) if n else None
        if k is None:
            lost.extend(block)
        else:
            before.setdefault(k, []).extend(block)
    spliced: list[list[str]] = list(lost)
    for k, g in enumerate(groups):
        spliced.extend(before.get(k, []))
        spliced.append(g)
    return spliced + lost


def strip_substitutions(word: str) -> str:
    """WORD without the `$(...)` and backquoted spans in it, which run as their own commands
    (spliced in), and without `$((...))`, which names variables."""
    out, i = [], 0
    while i < len(word):
        if word.startswith("$(", i):  # `$((...))` too: arithmetic runs no command
            end = closing_paren(word, i + 2)
            if end is not None:
                i = end + 1
                continue
        elif word[i] == "`":
            end = backquote_end(word, i + 1)
            if end is not None:
                i = end + 1
                continue
        out.append(word[i])
        i += 1
    return "".join(out)


def is_marker(group: list[str]) -> bool:
    """Whether GROUP is one split_subcommands adds: a `(`, a `)` or a separator."""
    return len(group) == 1 and group[0][:1] == "\0"


def command_groups(text: str) -> list[list[str]] | None:
    """The commands of TEXT (split_subcommands), with its hidden command substitutions spliced
    in; None when it does not tokenize."""
    tokens = tokenize(text)
    return None if tokens is None else splice_substitutions(text, split_subcommands(tokens))


def rough_tokenize(text: str) -> list[str]:
    """Whitespace split for a command shlex rejects; quotes are dropped, not honored."""
    words = re.findall(r"&&|\|\||[;|&\n()]|[^\s;|&()]+", text)
    return [w.replace("'", "").replace('"', "") for w in words]


def is_lead(tok: str) -> bool:
    """Whether TOK may come before a compound command's word at a command's start: a reserved
    word, `time` (and its -p) or `coproc`."""
    return tok in RESERVED or tok in ("time", "-p", "coproc")


# Words that open a compound command's list, that end one list and open the next in the same
# compound, and that close it, each only as a command's first word; BLOCK_ENDS maps each
# opening or next word to the word that closes its compound.
BLOCK_ENDS = {
    "{": "}", "if": "fi", "then": "fi", "elif": "fi", "else": "fi", "case": "esac",
    "while": "done", "until": "done", "for": "done", "select": "done", "do": "done",
}  # fmt: skip
BLOCK_OPEN = {"{", "if", "while", "until", "for", "select", "case"}
BLOCK_NEXT = {"then", "do", "else", "elif"}
BLOCK_CLOSE = {"}", "fi", "done", "esac"}


class Block:
    """An open compound command in split_subcommands: its inner list starts in out[group]
    after that group's first WORDS words (0: at out[group]); stage, start and piped are the
    outer ones, back in force once CLOSE closes it."""

    __slots__ = ("close", "group", "piped", "stage", "start", "words")

    def __init__(
        self, group: int, words: int, stage: int, start: int, piped: bool, close: str
    ) -> None:
        self.group, self.words, self.close = group, words, close
        self.stage, self.start, self.piped = stage, start, piped


def compound_may_start(words: list[str], tok: str) -> bool:
    """Whether TOK, after the words WORDS of a command, is a compound word bash reads as one:
    a closing or next word after reserved words alone; an opening word after reserved words,
    `time` (with -p or --), `function NAME` and `coproc` (with its NAME)."""
    if tok in BLOCK_CLOSE or tok in BLOCK_NEXT:
        # after reserved words, or right after a compound that ends: `esac }`, `[[ x ]] }`,
        # `if [[ x ]] then`, `while ! [[ x ]] do`
        rest = words[next((i for i, t in enumerate(words) if not is_lead(t)), len(words)) :]
        return all(t in RESERVED or t == "esac" for t in words) or (
            rest[:1] == ["[["] and rest[-1:] == ["]]"]
        )
    if tok not in BLOCK_OPEN:
        return False
    i = 0
    while i < len(words):
        if words[i] == "time":
            i += 1
            while i < len(words) and words[i] in ("-p", "--"):
                i += 1
        elif words[i] in RESERVED:
            i += 1
        elif words[i] == "function" and i + 1 < len(words):
            i += 2  # `function NAME`: its body is a compound command
        elif words[i] == "coproc":
            i += 1  # and its NAME, when a compound follows it
            i += i < len(words) and words[i] not in RESERVED
        else:
            return False
    return True


def is_case_head(words: list[str]) -> bool:
    """Whether WORDS are `case WORD`, after reserved words only: the `in` that follows, on the
    same line or the next, opens its patterns."""
    return words[-2:-1] == ["case"] and all(is_lead(t) for t in words[:-2])


def split_subcommands(tokens: list[str]) -> list[list[str]]:
    """Split at control operators. Each `(` and `)` becomes a PUSH or POP marker group, and so
    does each stage of a pipeline and each list a lone `&` sends to the background, since bash
    runs those in subshells too. `&&` and `||` become AND and OR marker groups, and the end of
    a list (`;`, a newline, `&`) a SEP group. A `case` pattern (`a|b)`) is dropped: its `)`
    and `|` are no operators. A compound command (`{ }`, if, a loop, a case arm) holds lists
    of its own: a `&` or a pipe inside one reaches back only to where its list starts, and
    after it closes, a `&` or pipe takes the whole compound with what came before it."""
    out: list[list[str]] = []
    cur: list[str] = []
    stage = start = 0  # where the current pipeline stage and and-or list begin in out
    piped = False  # the current stage follows a pipe
    stack: list[tuple[int, int, bool]] = []
    # One entry per open `case`: whether a pattern comes next (after `in`, `;;`, `;&`, `;;&`).
    cases: list[bool] = []
    blocks: list[Block] = []  # the open compounds, innermost last
    lost = False  # a closing or next word that is not the open compound's
    arrays: list[int] = []  # the `stack` depth of each open `NAME=(` list: its words are text

    def flush() -> None:
        if cur:
            out.append(cur.copy())
            cur.clear()

    def begin(at: int) -> int:
        """AT, or past the open compound's words when its inner list starts in AT's group:
        that group is split there, so the words that open the compound stay outside."""
        nonlocal stage, start
        top = blocks[-1] if blocks else None
        if top is None or top.group != at or not top.words:
            return at
        if top.words < len(out[at]):
            out[at : at + 1] = [out[at][: top.words], out[at][top.words :]]
        top.group, top.words = at + 1, 0
        stage, start = (at + 1 if stage == at else stage), (at + 1 if start == at else start)
        return at + 1

    def subshell(at: int) -> None:
        at = begin(at) if len(out) > at else at
        if len(out) > at:
            out.insert(at, [PUSH])
            out.append([POP])

    def ends(op: str) -> None:
        """What a list operator OP (not a paren) does once the command before it is out: a
        pipe or `&` makes subshells; `&&` and `||` mark the and-or list; the rest end it."""
        nonlocal stage, start, piped
        pipe = op in ("|", "|&")
        if pipe or piped:
            subshell(stage)
        piped = pipe
        if op == "&":
            subshell(start)
        if op in ("&&", "||"):
            out.append([AND if op == "&&" else OR])
        elif not pipe:
            if out and out[-1] not in ([SEP], [PUSH], [AND], [OR]):
                out.append([SEP])
            start = len(out)
        stage = len(out)

    def opens(tok: str) -> None:
        """Mark where the list a compound word at a command's start begins. A closing word
        closes the innermost compound only when it is that compound's (`}` a `{`, `fi` an
        if); one that is not (a syntax error to bash, or a compound this reading missed)
        leaves the line's folder unknown (SOMEWHERE), so its gh writes refuse."""
        nonlocal stage, start, piped, lost
        if tok in BLOCK_CLOSE or tok in BLOCK_NEXT:
            if blocks and blocks[-1].close == BLOCK_ENDS.get(tok, tok):
                top = blocks.pop()
                stage, start, piped = top.stage, top.start, top.piped
            else:
                lost = True
            if tok in BLOCK_CLOSE:
                return
        blocks.append(Block(len(out), len(cur), stage, start, piped, BLOCK_ENDS[tok]))
        stage = start = len(out)
        piped = False

    for tok in tokens:
        if isinstance(tok, Word) or not SEPARATOR_RE.match(tok):
            at_start = compound_may_start(cur, tok)
            if at_start and cur and (tok in BLOCK_CLOSE or tok in BLOCK_NEXT):
                if not all(t in RESERVED or t == "esac" for t in cur):
                    flush()  # `[[ x ]] then`: the test ends where its `]]` does, as at a `;`
                    ends(";")
            if tok == "esac" and cases and (cases[-1] or not cur):
                cases.pop()  # where a pattern or a command may start
                cur.append(tok)
                opens(tok)
                continue
            elif cases and cases[-1]:
                continue  # a pattern word
            elif tok == "in" and is_case_head(cur or (out[-2] if out[-1:] == [[SEP]] else [])):
                cases.append(True)
            cur.append(tok)
            if at_start and not isinstance(tok, Word) and not arrays:
                opens(tok)
            continue
        for op in OPERATOR_RE.findall(tok):
            if cases and cases[-1] and op in ("(", "|", "\n", ")"):
                if op == ")":  # the pattern ends; its commands follow
                    cases[-1] = False
                    flush()
                    stage = start = len(out)  # an arm's list starts here
                    piped = False
                continue
            if cases and op in (";;", ";&", ";;&"):
                cases[-1] = True
            if op == "(":
                if cur and not isinstance(cur[-1], Word) and cur[-1].endswith("="):
                    # `NAME=(a b)`, `NAME+=(c)`: NAME becomes an array, which bash never exports
                    word = ASSIGNMENT_RE.match(cur[-1])
                    if word:
                        cur[-1] = word.group(0).rstrip("+=") + "[@]="
                        arrays.append(len(stack) + 1)
                stack.append((stage, start, piped))
                flush()
                out.append([PUSH])
                stage = start = len(out)
                piped = False
                continue
            flush()
            if op == ")":
                if arrays and arrays[-1] == len(stack):
                    arrays.pop()
                if piped:
                    subshell(stage)
                while out and out[-1] == [SEP]:  # `$(cat <<EOF ... EOF\n)` ends a list too
                    out.pop()
                out.append([POP])
                if stack:  # the group, or the command `$(...)` sits in, goes on
                    stage, start, piped = stack.pop()
                continue
            ends(op)
    flush()
    if piped:
        subshell(stage)
    return [[SOMEWHERE], *out] if lost else out


def splice_evals(groups: list[list[str]]) -> list[list[str]]:
    """GROUPS with the commands other commands run spliced in as commands, so every check reads
    them: an `eval WORDS...` as the subcommands of its words joined, in this shell (after the
    reserved words before it); a `bash -c TEXT` (sh, dash, zsh, ksh) as TEXT's in a child
    shell with the words before it as its environment; the command `find -exec` or
    `-execdir` runs (in an unknown folder for -execdir) and the one `parallel` runs, each in a
    child shell with the words it is fed after it; a `trap TEXT SIGNAL` as a function's body,
    which may run any time after it; and `coproc NAME { ...; }` without NAME. An eval behind
    a wrapper or a `NAME=value`, or with a `$` or backtick its second expansion may turn into
    anything, also leaves a bare `eval` group, which set_names reads as setting anything.
    Text that does not parse stays as it is."""
    if not any(t in SPLICED or Path(t).name in SHELLS for g in groups for t in g):
        return groups
    out: list[list[str]] = []
    for g in groups:
        argv = drop_redirections(g)
        lead = next((j for j, t in enumerate(argv) if t not in RESERVED), len(argv))
        if argv[lead : lead + 1] == ["coproc"] and argv[lead + 2 : lead + 3] in (["{"], []):
            g = argv = [*argv[: lead + 1], *argv[lead + 2 :]]  # `coproc NAME { ...; }`
        command, _, wrappers = unwrap_wrappers(argv)
        name = Path(command[0]).name if command else ""
        ran = ran_command(name, command)
        if ran is not None:
            before, subs = ran
            out.append([*argv[: len(argv) - len(command)], *before])
            for sub, unknown_dir in subs:
                body = [[SOMEWHERE]] if unknown_dir else []
                out.extend([[PUSH], *body, *splice_evals([sub]), [POP]])
            continue
        if name == "trap":
            trap = trap_text(command)
            groups_of = command_groups(trap) if trap else None
            if groups_of is not None:
                body = splice_evals(groups_of)
                out.extend([["phylax-trap"], [PUSH], [POP], ["{"], *body, [SEP], ["}"]])
                continue
        shell = shell_c_text(command)
        text = " ".join(command[1:]) if command[:1] == ["eval"] else shell
        parsed = command_groups(text) if text else None
        if text is None or parsed is None:
            out.append(g)
            continue
        if lead:
            out.append(argv[:lead])
        inner = splice_evals(parsed)
        if shell is not None:
            # `bash -c TEXT` runs TEXT in a child shell, with the words before it as its env.
            given = [t for w, took in wrappers if w == "=" for t in took]
            out.extend([[PUSH], *([["export", *given]] if given else []), *inner, [POP]])
            continue
        if wrappers or "$" in text or "`" in text:
            out.append(["eval"])
        out.extend(inner)
    return out


# Command words splice_evals reads the text or command of.
SPLICED = {"eval", "find", "parallel", "trap", "coproc", "env"}  # env: its -S text


def ran_command(
    name: str, command: list[str]
) -> tuple[list[str], list[tuple[list[str], bool]]] | None:
    """For find's -exec, -execdir, -ok and -okdir actions and for parallel: the words before
    the first command run, and each command (with a word for what it is fed) with whether it
    runs in a folder unknown here (-execdir, --wd); else None."""
    if name == "find":
        subs = []
        first = None
        j = 1
        while j < len(command):
            if command[j] in FIND_EXEC:
                first = j if first is None else first
                end = next(
                    (k for k in range(j + 1, len(command)) if command[k] in (";", "+", "{}+")),
                    len(command),
                )
                if end > j + 1:
                    subs.append(([*command[j + 1 : end], "$FOUND"], command[j] in FIND_DIRS))
                j = end + 1
            else:
                j += 1
        return (command[:first], subs) if first is not None and subs else None
    if name == "parallel":
        # Its options are many, so each word whose shell reading names gh, git or a shell may
        # start the command (`parallel 'cd X && gh ...'`, an option value such as `--tagstring
        # 'sh {}'` too). parallel joins the command's words with spaces and runs them in a
        # shell (unless -q), so each start is read both as words and as that shell text.
        starts = [k for k, w in enumerate(command) if k and PARALLEL_STARTS & shell_names(w)]
        if not starts:
            return None
        inputs = next((k for k, w in enumerate(command) if w in PARALLEL_INPUTS), len(command))
        # A working folder named anywhere among its options (they may follow a start's word):
        # --wd, --workdir, --work-dir, or an abbreviation of one, which parallel's parser takes.
        wd = any(is_parallel_wd(w.partition("=")[0]) for w in command[1:inputs])
        runs: list[tuple[list[str], bool]] = []
        for j in starts:
            sub = command[j:]
            end = next((k for k, w in enumerate(sub) if w in PARALLEL_INPUTS), len(sub))
            words = [*sub[:end], "$INPUT"]
            runs += [(words, wd), (["sh", "-c", " ".join(words)], wd)]
        return command[: starts[0]], runs
    return None


def shell_names(word: str) -> set[str]:
    """The names of the words WORD splits into as shell text, its plain words if it does not."""
    return {Path(t).name for t in tokenize(word) or word.split()}


def is_parallel_wd(name: str) -> bool:
    """Whether NAME is parallel's working-folder option or a prefix of it (`--workd`)."""
    return name == "--wd" or (
        len(name) > 3 and ("--workdir".startswith(name) or "--work-dir".startswith(name))
    )


PARALLEL_INPUTS = {":::", "::::", ":::+", "::::+"}
FIND_EXEC = {"-exec", "-execdir", "-ok", "-okdir"}
FIND_DIRS = {"-execdir", "-okdir"}


def trap_text(command: list[str]) -> str:
    """The text of `trap TEXT SIGNAL...`, which bash may run at any point after it (EXIT at
    the end of the line, a signal from a timeout, ERR or DEBUG on the next command); "" for a
    reset (`trap - SIG`), a listing or a trap with no signal."""
    words = [w for w in command[1:] if w != "--"]
    if words[:1] in ([], ["-"], ["-p"], ["-l"]) or len(words) < 2:
        return ""
    return words[0]


SHELLS = {"sh", "bash", "dash", "zsh", "ksh", "ash", "mksh", "posh", "yash"}
# A command parallel runs is read from any word naming one of these: git too, since a
# `git remote add` or `git config remote.*` it runs changes the remotes gh reads.
PARALLEL_STARTS = SHELLS | {"gh", "git", "env", "eval"}


def shell_c_text(command: list[str]) -> str | None:
    """The TEXT of `bash -c TEXT` (sh, dash, zsh, ksh too): with -c among the options (`-lc`,
    `-o pipefail -c`, `-c -e`), the first word that is no option; else None."""
    if command[:1] and Path(command[0]).name == "busybox":
        command = command[1:]
    if not command or Path(command[0]).name not in SHELLS:
        return None
    given_c = False
    words = iter(command[1:])
    for word in words:
        if word in ("--rcfile", "--init-file"):
            next(words, None)
        elif word[:1] in ("-", "+") and word[1:2] != "-" and len(word) > 1:
            # A short cluster: each o or O takes the next word as its value (`-oc pipefail`).
            given_c = given_c or "c" in word[1:]
            for _ in range(word.count("o") + word.count("O")):
                next(words, None)
        elif word == "--":
            text = next(words, None)
            return text if given_c else None
        elif word[:2] == "--":
            pass  # a long option, `--norc`
        else:
            return word if given_c else None
    return None


def drop_redirections(argv: list[str]) -> list[str]:
    out: list[str] = []
    skip = False
    for tok in argv:
        if skip:
            skip = False
            continue
        if REDIRECT_RE.match(tok):
            if out and out[-1].isdigit():
                out.pop()
            skip = True
            continue
        out.append(tok)
    return out


# Folders the system's own tools live in: `/usr/bin/sudo` is sudo, `./sudo` is a script.
SYSTEM_BINS = {
    "/usr/bin", "/bin", "/usr/local/bin", "/usr/sbin", "/sbin", "/usr/local/sbin",
    "/opt/homebrew/bin", "/opt/homebrew/sbin", "/opt/homebrew/opt/coreutils/libexec/gnubin",
    "/usr/local/opt/coreutils/libexec/gnubin", "/run/current-system/sw/bin",
    "/nix/var/nix/profiles/default/bin", "/snap/bin",
}  # fmt: skip


def wrapper_name(word: str) -> str:
    """The command WORD names: the bare name, or the basename of a path into a system folder;
    a path anywhere else (`./time`, `scripts/timeout`) is a program of its own, so ''."""
    if "/" not in word:
        return word
    folder, _, name = word.rpartition("/")
    return name if folder in SYSTEM_BINS else ""


def unwrap(argv: list[str]) -> tuple[list[str], list[str]]:
    """Strip leading assignments and wrappers; return the command and any chdir targets."""
    out, chdirs, _ = unwrap_wrappers(argv)
    return out, chdirs


ELEMENT_OPEN_RE = LazyPattern(r"^[A-Za-z_][A-Za-z0-9_]*\[[^\]]*$")


def env_assignment(word: str, wrappers: list[tuple[str, list[str]]]) -> bool:
    """Whether WORD, among env's operands, is a NAME=VALUE env sets though bash would not
    (`A#=1`): env reads any word with `=` there as one, never as the command."""
    last = next((w for w, _ in reversed(wrappers) if w != "="), "")
    return (
        last == "env" and "=" in word and not word.startswith("-") and not ASSIGNMENT_RE.match(word)
    )


def element_words(words: list[str]) -> int:
    """How many of WORDS make one element assignment whose subscript holds a blank (`a[0 ]=1`
    is the words `a[0` and `]=1`); 0 when they do not start one."""
    if not words or not ELEMENT_OPEN_RE.match(words[0]):
        return 0
    end = next((k for k, w in enumerate(words) if k and "]" in w), None)
    if end is None or not ASSIGNMENT_RE.match(" ".join(words[: end + 1])):
        return 0
    return end + 1


BRACE_LIMIT = 64  # words; past it a brace word stays as written (bash would make 2^N)


def brace_expand(word: str) -> list[str]:
    """WORD's brace expansion as bash makes it (`{gh,p{r,}}` is gh pr p): the first `{...}`
    holding a comma at its own level gives one word per part, each expanded again, an empty
    one dropped; a `{...}` with none is looked into. `${...}`, sequences (`{1..3}`) and more
    than BRACE_LIMIT words stay as written."""
    out = _brace_expand(word)
    return out if 0 < len(out) <= BRACE_LIMIT else [word]


def _brace_expand(word: str) -> list[str]:
    depth, start, i = 0, -1, 0
    while i < len(word):
        c = word[i]
        if c == "$" and word[i + 1 : i + 2] == "{":
            end = word.find("}", i)
            i = len(word) if end < 0 else end + 1  # a parameter, never a brace expansion
            continue
        if c == "{":
            start = i if depth == 0 else start
            depth += 1
        elif c == "}" and depth:
            depth -= 1
            if depth == 0:
                head, inner, tail = word[:start], word[start + 1 : i], word[i + 1 :]
                parts, level, last = [], 0, 0
                for j, d in enumerate(inner):
                    level += (d == "{") - (d == "}")
                    if d == "," and level == 0:
                        parts.append(inner[last:j])
                        last = j + 1
                if parts:
                    parts.append(inner[last:])
                    out = []
                    for p in parts:
                        out += [w for w in _brace_expand(head + p + tail) if w]
                        if len(out) > BRACE_LIMIT:
                            return out
                    return out
                nested = _brace_expand(inner)
                if len(nested) > 1:  # `{x{env,}}` is `{xenv} {x}`
                    return [w for n in nested for w in _brace_expand(head + "{" + n + "}" + tail)]
        i += 1
    return [word]


def unwrap_wrappers(argv: list[str]) -> tuple[list[str], list[str], list[tuple[str, list[str]]]]:
    """As unwrap, and each wrapper it stripped: its name and the words it took (its options and
    their values, and for `timeout` its duration, last); a `NAME=value` word comes in its place
    as ("=", [word])."""
    out = list(argv)
    chdirs: list[str] = []
    wrappers: list[tuple[str, list[str]]] = []
    while out:
        if env_assignment(out[0], wrappers):  # env sets any NAME=VALUE (`A#=1`)
            wrappers.append(("=", [out.pop(0)]))
            continue
        n = element_words(out)
        if n:  # `a[0 ]=1 git ...`: bash refuses the element, then runs the command
            wrappers.append(("=", [" ".join(out[:n])]))
            del out[:n]
            continue
        if not (
            ASSIGNMENT_RE.match(out[0])
            or wrapper_name(out[0]) in WRAPPERS
            or out[0] in RESERVED
            or out[0] == "function"
        ):
            break
        word = out.pop(0)
        if ASSIGNMENT_RE.match(word):
            wrappers.append(("=", [word]))
            continue
        if word == "function":
            out = out[1:]  # its name; the body's `{` is a reserved word
            continue
        if wrapper_name(word) not in WRAPPERS:
            continue
        word = wrapper_name(word)
        value_flags, chdir_flags = WRAPPERS[word]
        took: list[str] = []
        # `env -` is `env -i`: an option, never the command.
        while out and out[0].startswith("-") and (out[0] != "-" or word == "env"):
            took.append(out.pop(0))
            flag, eq, value = took[-1].partition("=")
            if flag == "--":
                break
            if flag.startswith("--"):
                known = {f for f in value_flags | chdir_flags if f[:2] == "--"}
                flag = long_option(flag, known | WRAPPER_SWITCHES.get(word, set()))
                took[-1] = flag + eq + value
            elif len(flag) > 2:
                # Short options grouped or with a value attached (`-vu X`, `-C/dir`, `-n5`):
                # the first that takes a value takes the rest of the word, else the next one.
                for k in range(1, len(took[-1])):
                    short = "-" + took[-1][k]
                    if short in WRAPPER_OPTIONAL.get(word, ()):
                        break  # its value is the rest of the word, if any (`xargs -eI`)
                    if short in chdir_flags or short in value_flags:
                        rest = took[-1][k + 1 :]
                        if not rest and out:
                            took.append(rest := out.pop(0))
                        if short in chdir_flags:
                            chdirs.append(rest)
                        break
                continue
            if flag in chdir_flags and (eq or out):
                if not eq:
                    took.append(value := out.pop(0))  # kept, so -S after it is no value
                chdirs.append(value)
            elif flag in value_flags and not eq and out:
                took.append(out.pop(0))
        if word in ("timeout", "gtimeout") and out:
            took.append(out.pop(0))
        wrappers.append((word, took))
        if word == "env":
            # `env -S TEXT` splits TEXT into words that env reads again, options first
            # (`-S '-C dir gh ...'`), so they come back behind an `env` of their own.
            texts = [t for f, t in pflag_options(took, value_flags | chdir_flags) if f in SPLIT]
            for text in reversed([t for t in texts if t]):
                # Text env_split cannot read may hold what bash expands first (`"... $B"`):
                # split on blanks, so the words it may run are still read.
                words = env_split(text)
                if words is None:
                    try:
                        words = shlex.split(text)
                    except ValueError:
                        words = text.split()
                if words:
                    out[0:0] = ["env", *words]
    return out, chdirs, wrappers


SUDO_KEEP = {"-E", "--preserve-env"}
# Besides GIT_*, the variables that decide which config (url.*.insteadOf) git reads.
GIT_HOME_VARS = {"HOME", "XDG_CONFIG_HOME"}


def prefix_env(
    wrappers: list[tuple[str, list[str]]],
) -> tuple[dict[str, str | None], frozenset[str] | None]:
    """The environment the words before a command give it, from unwrap_wrappers' list: the
    variables they set (None for one `env -u` removes, UNKNOWN for a `NAME+=value`), and,
    when they clear the rest (`env -i`, `env -`, `exec -c`, or `sudo` and `doas`, which start from a
    reset environment unless sudo's -E or --preserve-env keeps it), the names still passed
    on (none, or those `--preserve-env=LIST` lists); None when nothing is cleared."""
    changes: dict[str, str | None] = {}
    kept: frozenset[str] | None = None
    for name, took in wrappers:
        if name == "=":
            key, _, value = took[0].partition("=")
            changes[key.rstrip("+")] = UNKNOWN if key.endswith("+") else value
        elif name == "env":
            values = WRAPPERS["env"][0] | WRAPPERS["env"][1]
            for flag, value in pflag_options(took, values):
                if flag in ("-i", "--ignore-environment") or (flag is None and value == "-"):
                    changes, kept = {}, frozenset()
                elif flag in ("-u", "--unset") and value:
                    changes[value] = None
        elif name == "exec":
            if any(f == "-c" for f, _ in pflag_options(took, WRAPPERS["exec"][0])):
                changes, kept = {}, frozenset()
        elif name in ("sudo", "doas"):
            options = list(pflag_options(took, WRAPPERS[name][0] | WRAPPERS[name][1]))
            lists = [v for f, v in options if f == "--preserve-env" and v]
            if name == "sudo" and any(f in SUDO_KEEP and not v for f, v in options):
                continue
            changes = {}
            kept = frozenset(n for v in lists for n in v.split(","))
    return changes, kept


# The words that open and close a compound command's body, as the first words of a command.
COMPOUND_OPEN = BLOCK_OPEN - {"{"}
COMPOUND_CLOSE = BLOCK_CLOSE - {"}"}
READ_VALUES = {"-a", "-d", "-i", "-n", "-N", "-p", "-t", "-u"}
MAPFILE_VALUES = {"-d", "-n", "-O", "-s", "-u", "-C", "-c"}
# A name `set_names` gives for `source`, `.` and `eval`: any variable may be set or unset.
ANY_NAME = "\0*"
ACTIVATE = {"activate", "activate.sh", "activate.bash", "activate.zsh"}
# Words of a body bash may run any number of times, later, or never (a loop, a function, a
# case, an if, a `{ }` after `&&`), as the first words of a command.
SHAPE_WORDS = {
    "for", "while", "until", "select", "case", "function", "if", "then", "else", "elif",
    "fi", "do", "done", "esac", "{", "}",
}  # fmt: skip
# How many folders a shaped line's cds may reach before the folder counts as unknown.
MAX_SHAPE_DIRS = 64
BODY_OPEN = BLOCK_OPEN
BODY_CLOSE = BLOCK_CLOSE
# Commands that change the shell's folder or variables.
STATE_CHANGERS = {
    "cd", "pushd", "popd", "export", "unset", "declare", "typeset", "local", "readonly",
    "source", ".", "eval", "exec", "alias", "trap",
}  # fmt: skip
# A word that stays one word, never an option, whatever bash does to it.
PLAIN_WORD_RE = LazyPattern(r"^[\w.,:@%+=/]+$")
VAR_WORD_RE = LazyPattern(r"^\$(?:\{(\w+)\}|(\w+))$")
NAME_WORD_RE = LazyPattern(r"^([A-Za-z_]\w*)(?:\+?=|$)")
# What a virtualenv's activate script never holds: a command that moves the shell or runs
# other text, or a variable that decides which remotes git and gh read.
ACTIVATE_RISK_RE = LazyPattern(
    r"^\s*(?:cd|pushd|popd|eval|exec|source|\.)\s|\b(?:GIT_\w*|GH_\w*|HOME|XDG_CONFIG_HOME)\b",
    re.M,
)


def compound_depth(group: list[str], depth: int) -> int:
    """DEPTH after the compound-command words GROUP starts with (`then if`, `fi`, `done`)."""
    for tok in group:
        if tok in COMPOUND_OPEN:
            depth += 1
        elif tok in COMPOUND_CLOSE:
            depth = max(0, depth - 1)
        elif not is_lead(tok):
            break
    return depth


ARRAY_WORD_RE = LazyPattern(r"^([A-Za-z_]\w*)\[")
# An element of a name a repo decision reads, where bash may set one: a word's start (`read
# 'NAME[1]'`, an assignment), after `${` or an arithmetic operator; never inside prose.
DECIDING_DEFAULT_RE = LazyPattern(r"\$\{(GH_\w+|GIT_\w+|HOME|XDG_CONFIG_HOME|OLDPWD):?=")
DECIDING_ELEMENT_RE = LazyPattern(
    r"(?:^|(?<=\$\{)|(?<=[(,=+*/%&|^!<>?:;\[{-]))(GH_\w+|GIT_\w+|HOME|XDG_CONFIG_HOME|OLDPWD)\["
)
ARRAY_TAKERS = {"unset", "export", "declare", "typeset", "local", "readonly"}


def set_names(argv: list[str]) -> set[str]:
    """set_names_of ARGV, each name without an element (`read 'GH_REPO[1]'` sets GH_REPO); a
    name this check cannot read (`printf -v "$v"`) may be any, GH_REPO and ANY_NAME."""
    names = {n.split("[", 1)[0] for n in set_names_of(argv)}
    if any("$" in n or "`" in n for n in names):
        names |= {"GH_REPO", ANY_NAME}
    return names


def set_names_of(argv: list[str]) -> set[str]:
    """The variables a command sets in a way `Guards.run` does not follow: the names `read`,
    `mapfile` (`readarray`), `getopts`, `let` and `printf -v` assign, and for `source`, `.`,
    `eval`, an alias and a trap that fires before the line ends, which may set or unset any,
    GH_REPO and ANY_NAME."""
    name = argv[0] if argv else ""
    if name in ("source", ".", "eval"):
        return {"GH_REPO", ANY_NAME}
    # An array element or array flag makes NAME an array, which bash never exports:
    # `NAME[0]=x`, `unset 'NAME[0]'`, `declare -a NAME`.
    words = argv if ARRAY_WORD_RE.match(name) else argv[1:] if name in ARRAY_TAKERS else []
    arrays = {m.group(1) for w in words if (m := ARRAY_WORD_RE.match(w))}
    if name in DECLARERS and any(w[:1] == "-" and set(w[1:]) & {"a", "A"} for w in argv[1:]):
        arrays |= {m.group(1) for w in argv[1:] if (m := NAME_WORD_RE.match(w))}
    if arrays:
        return arrays
    if name == "alias" and any("=" in a for a in argv[1:]):
        return {"GH_REPO", ANY_NAME}  # with expand_aliases on, a later word may run any text
    if name in ("for", "select"):  # each pass sets NAME
        return {argv[1]} if argv[1:2] and NAME_WORD_RE.match(argv[1]) else set()
    if name == "wait":
        return {v for f, v in pflag_options(argv[1:], {"-p"}) if f == "-p" and v}
    if name == "trap" and trap_text(argv) != "":
        return {"GH_REPO", ANY_NAME}  # text that did not parse, or a signal this check lacks
    if name == "read":
        return {v for f, v in pflag_options(argv[1:], READ_VALUES) if v and f in (None, "-a")}
    if name in ("mapfile", "readarray"):
        return {v for f, v in pflag_options(argv[1:], MAPFILE_VALUES) if f is None and v}
    if name == "getopts":
        return set([v for f, v in pflag_options(argv[1:], set()) if f is None][1:2])
    if name == "let":
        return {n for a in argv[1:] for n in re.findall(r"[A-Za-z_]\w*", a)}
    if name == "printf":
        return {v for f, v in pflag_options(argv[1:], {"-v"}) if f == "-v" and v}
    return set()


def expand(text: str, env: dict[str, str], unknown: str | None = "") -> str:
    """Expand `$VAR` and `${VAR}` from `env`; `unknown=None` leaves unset ones as written."""
    return VAR_RE.sub(
        lambda m: env.get(m.group(1) or m.group(2), m.group(0) if unknown is None else unknown),
        text,
    )


def resolve_dir(cwd: Path, target: str, env: dict[str, str]) -> Path:
    """Join a `cd` or `-C` target, expanding variables from `env`.

    A target that still holds `$` or a backtick (an unknown variable, `$(...)`)
    stays in cwd: the same repo is the likeliest guess.
    """
    expanded = expand(target, env, unknown=None)
    if expanded == "~" or expanded.startswith("~/"):
        expanded = env.get("HOME", "~") + expanded[1:]
    expanded = os.path.expanduser(expanded)
    if "$" in expanded or "`" in expanded:
        return cwd
    # Logical, as bash's cd: `cd ..` out of a removed folder still lands in its parent.
    return Path(os.path.normpath(cwd / expanded))


# A folder the shell may be in that this check cannot know: a cd to an unknown target, a `cd -`
# or `popd` after a cd bash may have skipped, a sourced file.
UNKNOWN_DIR = Path("/\0unknown")
# child_env's value for a name `export NAME` marked while unset: exported once assigned.
MARKED = "\0marked"
MAYBE_MARKED = "\0maybe-marked"  # marked by an export bash may have skipped
SET_A_RE = LazyPattern(r"^-[A-Za-z]*a")
# `cd` targets that name the clone's own top folder, which has the same remotes as cwd.
TOPLEVEL_TARGETS = {"$(git rev-parse --show-toplevel)", "`git rev-parse --show-toplevel`"}


def cd_target_known(target: str, env: dict[str, str]) -> bool:
    """Whether resolve_dir can know where a cd to TARGET lands."""
    if target in TOPLEVEL_TARGETS:
        return True
    expanded = expand(target, env, unknown=None)
    if expanded.startswith("~") and expanded != "~" and not expanded.startswith("~/"):
        return False  # `~-`, `~+`, `~user`
    return "$" not in expanded and "`" not in expanded


class Frame:
    """The shell state Guards.run saves at a `(` and restores at its `)`."""

    __slots__ = (
        "alts",
        "chain",
        "chain_dirs",
        "child_env",
        "cond",
        "cwd",
        "depth",
        "dirstack",
        "doubtful",
        "env",
        "moved_maybe",
        "raw",
    )

    def __init__(
        self,
        cwd: Path,
        env: dict[str, str],
        raw: dict[str, str],
        child_env: dict[str, str | None],
        doubtful: set[str],
        cond: str,
        chain: set[str],
        depth: int,
        alts: set[Path],
        chain_dirs: set[Path],
        dirstack: list[Path],
        moved_maybe: bool,
    ) -> None:
        self.cwd = cwd
        self.env = env
        self.raw = raw
        self.child_env = child_env
        self.doubtful = doubtful
        self.cond = cond
        self.chain = chain
        self.depth = depth
        self.alts = alts
        self.chain_dirs = chain_dirs
        self.dirstack = dirstack
        self.moved_maybe = moved_maybe


class Shape:
    """read_shape's reading of a line: whether each command sits in a body, each change a
    command makes, as (index, in a body, names, cd targets, unknown folder), and the `for`
    variables that only ever hold one plain word (`for n in 1 2`)."""

    __slots__ = ("changes", "inside", "made", "plain")

    def __init__(
        self,
        inside: list[bool],
        changes: list[tuple[int, bool, set[str], list[str], bool]],
        plain: set[str],
        made: set[str],
    ) -> None:
        self.inside = inside
        self.changes = changes
        self.plain = plain
        self.made = made


def shape_cd_target(name: str, argv: list[str], env: dict[str, str]) -> tuple[str, bool]:
    """The folder a cd or pushd in a body names ("" for one already reached: `-`, `+N`, or
    one bash refuses), and whether where it lands is unknown here."""
    args = [a for a in argv[1:] if a not in CD_FLAGS]
    args = args[1:] if args[:1] == ["--"] else args
    if args[:1] == ["-"]:
        return "-", False  # OLDPWD: a folder already reached, unless the line sets OLDPWD
    if len(args) > 1 or (name == "pushd" and args[:1] and args[0][:1] in "+-"):
        return "", name == "pushd"  # cd refuses it; a pushd form that moves the stack
    target = args[0] if args else "~"
    end = argv.index("--") if "--" in argv else len(argv)
    physical = any(a[:1] == "-" and "P" in a for a in argv[1:end])
    relative = not target.startswith(("/", "~", "./", "../")) and target not in (".", "..")
    unknown = (
        (("$" in target or "`" in target) and target not in TOPLEVEL_TARGETS)
        or (relative and bool(env.get("CDPATH")))
        or (physical and ".." in Path(target).parts)
        or not cd_target_known(target, env)
    )
    return ("" if unknown else target), unknown


def move_alts(alts: set[Path], target: str, env: dict[str, str]) -> set[Path]:
    """Where a cd to TARGET leaves the shell from each folder in ALTS: a target that is not a
    folder there leaves it where it was, as bash's failed cd does; an unknown one, unknown."""
    if not cd_target_known(target, env):
        return {UNKNOWN_DIR} if alts else set()
    out = set()
    for a in alts:
        moved = a if a == UNKNOWN_DIR else resolve_dir(a, target, env)
        out.add(moved if a == UNKNOWN_DIR or moved.is_dir() else a)
    return out


def plain_activate(argv: list[str], cwd: Path, env: dict[str, str]) -> bool:
    """Whether ARGV sources a virtualenv's activate script that sets only the venv's own
    variables: named activate*, readable now, and holding nothing ACTIVATE_RISK_RE finds."""
    if argv[:1] not in (["source"], ["."]) or len(argv) < 2:
        return False
    path = expand(argv[1], env, unknown=None)
    if "$" in path or "`" in path or Path(path).name not in ACTIVATE:
        return False
    text = read_message_file(path, cwd)
    return text is not None and not ACTIVATE_RISK_RE.search(text)


def read_message_file(path: str, cwd: Path) -> str | None:
    target = Path(os.path.expanduser(path))
    if not target.is_absolute():
        target = cwd / target
    if not os.path.isfile(target):  # a FIFO or a device would hang the hook
        return None
    try:
        with open(target, encoding="utf-8", errors="replace") as fh:
            return fh.read(MAX_MESSAGE_FILE)
    except OSError:
        return None


def is_scratch_name(path: str) -> bool:
    return Path(path).name == SCRATCH_NAME


def is_scratch_path(spec: str) -> bool:
    """True for a pathspec naming COMMITS.md; exclusion pathspecs never count."""
    if spec.startswith(":"):
        magic = re.match(r"^:(\([^)]*\)|[/!^]*)", spec)
        prefix = magic.group(0) if magic else ":"
        if "!" in prefix or "^" in prefix or "exclude" in prefix:
            return False
        spec = spec[len(prefix) :]
    return is_scratch_name(spec)


def names_scratch(lines: str | None) -> list[str]:
    if not lines:
        return []
    return [p for p in lines.split("\0") if is_scratch_name(p)]


def status_entries(cmd: Command, pathspecs: list[str] | None = None) -> list[tuple[str, str, str]]:
    """Tracked entries of `git status` as (path, X, Y)."""
    args = ["status", "--porcelain=v1", "-z", "--untracked-files=no"]
    if pathspecs:
        args += ["--", *pathspecs]
    out = run_git(cmd.cwd, cmd.repo_args, *args) or ""
    fields = out.split("\0")
    entries: list[tuple[str, str, str]] = []
    i = 0
    while i < len(fields):
        field = fields[i]
        i += 1
        if len(field) < 4:
            continue
        x, y, path = field[0], field[1], field[3:]
        if x in "RC":
            i += 1  # the rename source follows as its own field
        entries.append((path, x, y))
    return entries


class Command:
    """One git or gh invocation with the directory it runs in."""

    def __init__(self, cwd: Path, env: Mapping[str, str | None] | None = None):
        self.cwd = cwd
        self.env = env  # what gh's git calls get beyond the hook's own environment
        self.repo_args: list[str] = []
        self.sub = ""
        self.args: list[str] = []


def parse_git(argv: list[str], cwd: Path, env: dict[str, str]) -> Command | None:
    cmd = Command(cwd)
    i = 1
    while i < len(argv):
        tok = argv[i]
        if tok in GIT_GLOBAL_VALUE and i + 1 < len(argv):
            value = argv[i + 1]
            if tok == "-C":
                cmd.cwd = resolve_dir(cmd.cwd, value, env)
            elif tok in {"--git-dir", "--work-tree"}:
                cmd.repo_args += [tok, str(cmd.cwd / os.path.expanduser(value))]
            i += 2
            continue
        if tok.startswith(("--git-dir=", "--work-tree=")):
            name, _, value = tok.partition("=")
            cmd.repo_args += [name, str(cmd.cwd / os.path.expanduser(value))]
        elif not tok.startswith("-"):
            cmd.sub = tok
            cmd.args = argv[i + 1 :]
            return cmd
        i += 1
    return None


_builtins: set[str] | None = None


# Options git accepts at the start of an alias and still runs it; the bool says one value follows.
ALIAS_OPTIONS = {
    "-p": False,
    "--paginate": False,
    "-P": False,
    "--no-pager": False,
    "-c": True,
    "--config-env": True,
}
ALIAS_OPTION_PREFIXES = ("--config-env=", "--exec-path=")


def resolve_alias(cmd: Command) -> None:
    """Expand `git <alias>` to the command it stands for (`alias.ci = commit` makes `git ci`
    a commit), following an alias of an alias as git does, until a loop. git ignores an alias
    that shadows one of its own commands, and a shell alias (`!...`) is left as it is. A git
    call that fails here raises GitUnavailable, so the check fails closed."""
    global _builtins
    seen: set[str] = set()
    while cmd.sub and cmd.sub not in KNOWN_SUBS and cmd.sub not in seen:
        seen.add(cmd.sub)
        alias = run_git(cmd.cwd, cmd.repo_args, "config", "--get", f"alias.{cmd.sub}")
        if not alias or alias.lstrip().startswith("!"):
            return
        if _builtins is None:
            listed = run_git(cmd.cwd, [], "--list-cmds=builtins,main,others")
            if listed is not None:
                _builtins = set(listed.split())
        if cmd.sub in (_builtins or ()):
            return
        words = shlex.split(alias)
        while words and (words[0] in ALIAS_OPTIONS or words[0].startswith(ALIAS_OPTION_PREFIXES)):
            words = words[1 + ALIAS_OPTIONS.get(words[0], False) :]
        if not words or words[0].startswith("-"):
            return  # an option git refuses before an alias's command
        cmd.sub, cmd.args = words[0], words[1:] + cmd.args


def repo_env(cmd: Command) -> dict[str, str]:
    """`--git-dir`/`--work-tree` as the environment a scanner's own git calls read."""
    env: dict[str, str] = {}
    args = cmd.repo_args
    for k in range(0, len(args) - 1, 2):
        env["GIT_DIR" if args[k] == "--git-dir" else "GIT_WORK_TREE"] = args[k + 1]
    return env


def parse_push(args: list[str]) -> tuple[str | None, list[str], set[str]]:
    """(remote, refspecs, flags) of `git push` arguments; `tag <name>` gives the tag."""
    flags: set[str] = set()
    positional: list[str] = []
    i = 0
    while i < len(args):
        tok = args[i]
        if tok == "--":
            positional += args[i + 1 :]
            break
        if tok.startswith("--"):
            name, eq, _ = tok.partition("=")
            flags.add(name)
            if name in PUSH_VALUE and not eq:
                i += 1
        elif tok.startswith("-") and len(tok) > 1:
            if tok == "-o":
                i += 1
            flags.update(f"-{c}" for c in tok[1:])
        else:
            positional.append(tok)
        i += 1
    remote = positional[0] if positional else None
    refspecs = [p for p in positional[1:] if p != "tag"]
    return remote, refspecs, flags


class Commit:
    def __init__(self) -> None:
        self.texts: list[str] = []
        self.files: list[str] = []
        self.pathspecs: list[str] = []
        self.all = False
        self.include = False
        self.pathspec_file = False


def parse_commit(args: list[str]) -> Commit:
    c = Commit()
    i = 0
    while i < len(args):
        tok = args[i]
        nxt = args[i + 1] if i + 1 < len(args) else None
        if tok == "--":
            c.pathspecs += args[i + 1 :]
            break
        if tok.startswith("--"):
            name, eq, value = tok.partition("=")
            if name not in COMMIT_LONG_KNOWN:
                matches = [o for o in COMMIT_LONG_KNOWN if o.startswith(name)]
                name = matches[0] if len(matches) == 1 else name
            if name in COMMIT_LONG_VALUE:
                if not eq:
                    value = nxt or ""
                    i += 1
                if name in {"--message", "--trailer"}:
                    c.texts.append(value)
                elif name == "--file":
                    c.files.append(value)
                elif name == "--pathspec-from-file":
                    c.pathspec_file = True
            elif name == "--all":
                c.all = True
            elif name == "--include":
                c.include = True
        elif tok.startswith("-") and len(tok) > 1:
            for j, flag in enumerate(tok[1:], start=1):
                if flag in COMMIT_SHORT_ATTACHED:
                    break
                if flag in COMMIT_SHORT_VALUE:
                    value = tok[j + 1 :]
                    if not value:
                        value = nxt or ""
                        i += 1
                    if flag == "m":
                        c.texts.append(value)
                    elif flag == "F":
                        c.files.append(value)
                    break
                if flag == "a":
                    c.all = True
                elif flag == "i":
                    c.include = True
        else:
            c.pathspecs.append(tok)
        i += 1
    return c


def parse_gh_pr(args: list[str], words: tuple[str, ...] = ()) -> tuple[list[str], list[str]]:
    """Every title and body text and file a `gh pr` command names, its options read as
    gh's parser reads them: grouped short options (`-dF msg.txt`), `=` values, and the
    values of its other options (`--label -F`) skipped."""
    values = gh_values(gh_table()["commands"].get(" ".join(words))) | GH_GLOBAL_VALUE_FLAGS
    texts: list[str] = []
    files: list[str] = []
    i = 0
    while i < len(args):
        tok = args[i]
        i += 1
        if tok.startswith("--"):
            name, eq, value = tok.partition("=")
            kind = GH_TEXT.get(name) or GH_FILE.get(name)
            if kind:
                if not eq:
                    value = args[i] if i < len(args) else ""
                    i += 1
                (texts if kind == "text" else files).append(value)
            elif name in values and not eq:
                i += 1
            continue
        if not tok.startswith("-") or tok == "-":
            continue
        for k in range(1, len(tok)):
            flag = "-" + tok[k]
            kind = GH_TEXT.get(flag) or GH_FILE.get(flag)
            if not kind and flag in values:
                if not tok[k + 1 :]:
                    i += 1  # its value is the next word
                break
            if kind:
                value = tok[k + 1 :]
                if len(value) > 1 and value[0] == "=":
                    value = value[1:]
                elif not value:
                    value = args[i] if i < len(args) else ""
                    i += 1
                (texts if kind == "text" else files).append(value)
                break
            if tok[k + 1 : k + 2] == "=":
                break
    return texts, files


def remote_repo(url: str) -> str | None:
    """The repo a remote URL names, as gh reads it (its git.ParseURL, then ghrepo.FromURL):
    HOST/OWNER/NAME lowercased; None when the URL has no host, which gh skips (a local path,
    `file:///srv/x.git`); "" when it has a host but no OWNER/NAME gh can read. A scheme gh
    does not know (`ssh+git:`, `HTTPS:`) is read as scp-like `HOST:PATH`, as gh reads it. A
    github.com subdomain (www., ssh.) reads as github.com, as gh folds it. gh resolves an ssh
    URL's host through ssh config, so any other ssh host reads as `ssh:HOST`."""
    if not url:
        return ""
    if not url.startswith(GH_URL_SCHEMES) and ":" in url and "\\" not in url:
        url = "ssh://" + url.replace(":", "/", 1)
    url = url.partition("#")[0].partition("?")[0]  # Go's url.Parse cuts these first
    m = URL_SCHEME_RE.match(url)
    scheme = m.group(1).lower() if m else ""
    rest = url[m.end() :] if m else url
    if not rest.startswith("//"):
        return None  # no host: a path, or an opaque `file:x`
    authority, slash, path = rest[2:].partition("/")
    host, colon, port = authority.rpartition("@")[2].partition(":")
    if not host and not colon:
        return None
    if not URL_HOST_RE.fullmatch(host) or (port and not port.isdigit()):
        return ""  # an IPv6 literal, a stray character, a port that is no number: gh errs
    host = host.lower()
    scheme = {"git+https": "https", "git+ssh": "ssh"}.get(scheme, scheme)
    if "%" in slash + path:  # Go decodes the path; a bad escape is an error
        if PERCENT_BAD_RE.search(path):
            return ""
        path = PERCENT_RE.sub(lambda e: chr(int(e.group(1), 16)), path)
    parts = path.strip("/").split("/")
    if len(parts) != 2 or not all(parts):
        return ""
    owner, name = parts[0], parts[1][:-4] if parts[1].endswith(".git") else parts[1]
    host = "github.com" if host == "github.com" or host.endswith(".github.com") else host
    host = f"ssh:{host}" if scheme == "ssh" and host != "github.com" else host
    return f"{host}/{owner}/{name}".lower()


SSH_TIMEOUT = 5  # for all of one hook run's `ssh -G` calls together
_ssh_hosts: dict[str, str | None] = {}
_ssh_deadline: list[float] = []


def ssh_host(alias: str) -> str | None:
    """The host ssh connects to for ALIAS (`ssh -G`, which reads ssh config and never
    connects), as gh resolves an ssh remote's host; a github.com subdomain reads as
    github.com. None when ssh cannot say within SSH_TIMEOUT, shared by every alias of one
    hook run, and the hook's time left. Read once per alias;
    ssh runs in its own process group, killed whole on timeout (a `Match exec` helper too)."""
    if alias in _ssh_hosts:
        return _ssh_hosts[alias]
    import signal
    import subprocess
    import time

    host = None
    if not _ssh_deadline:
        _ssh_deadline.append(time.monotonic() + SSH_TIMEOUT)
    try:
        left = _ssh_deadline[0] - time.monotonic()
        if left <= 0:
            raise TimeoutError("ssh's share of the hook's time is spent")
        limit = time_left(left)
        proc = subprocess.Popen(
            ["ssh", "-G", "--", alias],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            start_new_session=True,
        )
    except (OSError, TimeoutError):
        proc = None
    if proc is not None:
        try:
            out, _ = proc.communicate(timeout=limit)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass
            # A helper that left the group may still hold the pipe: close it, wait for ssh.
            if proc.stdout:
                proc.stdout.close()
            proc.wait()
            out = ""
        for line in out.splitlines() if proc.returncode == 0 else []:
            key, _, value = line.partition(" ")
            if key == "hostname" and value.strip():
                host = value.strip().lower()
                host = "github.com" if host.endswith(".github.com") else host
                break
    _ssh_hosts[alias] = host
    return host


def resolved_repo(repo: str) -> str:
    """REPO with an ssh alias's host (`ssh:ALIAS/OWNER/NAME`) read through ssh config, as gh
    reads it; as it was when ssh cannot say."""
    if not repo.startswith("ssh:"):
        return repo
    alias, _, rest = repo[4:].partition("/")
    real = ssh_host(alias)
    return f"{real}/{rest}" if real else repo


def repo_flag(repo: str) -> str:
    """A repo key as `-R` takes it: HOST/OWNER/NAME, so gh does not read it on its default
    host. An ssh remote's host is the one ssh config maps it to, as gh maps it; HOST/OWNER/NAME
    with the alias named when ssh cannot say."""
    real = resolved_repo(repo)
    if not real.startswith("ssh:"):
        return real
    alias, _, rest = real[4:].partition("/")
    return f"HOST/{rest} (HOST: where ssh host {alias} goes)"


# What a gh write that names no repo reads; a command on the same line that changes them
# leaves implicit_repo's reading out of date.
REMOTE_SUBS = {"add", "rename", "remove", "rm", "set-url"}
CONFIG_READS = {"--get", "--get-all", "--get-regexp"}
# Config keys that change the URLs gh reads: the remotes, `url.<base>.insteadOf` rewrites and
# included files that may hold either.
REMOTE_KEYS = ("remote.", "url.", "include.", "includeif.")


def remote_change(argv: list[str]) -> str:
    """The words of ARGV when it changes the clone's remotes or the repo `gh repo set-default`
    marks (`git remote add|rename|remove|set-url`, `git config` writing a remote.*, url.*,
    include.* or includeIf.* key or `--edit`, `gh repo set-default NAME|--unset`, `gh repo
    fork`, `gh repo rename`, `gh repo create` with a source or remote); else "". A clone makes
    a folder of its own: clone_dests."""
    name = Path(argv[0]).name if argv else ""
    words = argv[1:]
    if name == "git":
        cmd = parse_git(argv, Path(), {})
        sub, args = (cmd.sub, cmd.args) if cmd else ("", [])
        bare = [a for a in args if not a.startswith("-")]
        if sub == "remote" and bare[:1] and bare[0] in REMOTE_SUBS:
            return f"git remote {bare[0]}"
        if sub == "config":
            if {"-e", "--edit"} & set(args) or bare[:1] == ["edit"]:
                return "git config --edit"
            reads = CONFIG_READS & set(args) or bare[:1] == ["get"]
            if not reads and any(a.lower().startswith(REMOTE_KEYS) for a in bare):
                return "git config remote.*"
    elif name == "gh" and words[:1] == ["repo"]:
        bare = [a for a in words[1:] if not a.startswith("-")]
        if bare[:1] in (["fork"], ["rename"]):
            return f"gh repo {bare[0]}"
        given = {a.partition("=")[0] if a.startswith("--") else a[:2] for a in words[2:]}
        if bare[:1] == ["create"] and {"-s", "--source", "-r", "--remote"} & given:
            return "gh repo create --source"
        if bare[:1] == ["set-default"] and not {"-v", "--view"} & given:
            return "gh repo set-default"
    return ""


# git clone's options that take a value (git's own parse-options, like pflag's here), and
# those that take none; an option in neither is read both ways (clone_dests).
GIT_CLONE_VALUES = {
    "-o", "--origin", "-b", "--branch", "-u", "--upload-pack", "--reference", "-c", "--config",
    "--reference-if-able", "--separate-git-dir", "--depth", "--shallow-since", "-j", "--jobs",
    "--shallow-exclude", "--server-option", "--template", "--filter", "--bundle-uri",
    "--ref-format", "--revision",
}  # fmt: skip
GIT_CLONE_SWITCHES = {
    "-v", "--verbose", "-q", "--quiet", "--progress", "-n", "--no-checkout", "--bare",
    "--mirror", "-l", "--local", "--no-hardlinks", "-s", "--shared", "--recursive",
    "--recurse-submodules", "--dissociate", "--single-branch", "--no-single-branch",
    "--no-tags", "--tags", "--shallow-submodules", "--no-shallow-submodules",
    "--remote-submodules", "--no-remote-submodules", "--sparse", "--reject-shallow",
    "--no-reject-shallow", "-4", "--ipv4", "-6", "--ipv6", "--also-filter-submodules",
}  # fmt: skip


def clone_dests(argv: list[str]) -> list[str] | None:
    """The folders a clone ARGV may make (`git clone URL [DIR]`, `gh repo clone REPO [DIR]`,
    `gh repo create NAME --clone`), as written or named after the repo; [] for no clone; None
    for a clone whose folder this check cannot read. An option this check does not know is
    read as taking a value and as not, so each folder it may make is named."""
    name = Path(argv[0]).name if argv else ""
    if name == "git":
        cmd = parse_git(argv, Path(), {})
        if not cmd or cmd.sub != "clone":
            return []
        args, known = cmd.args, GIT_CLONE_VALUES
        others: set[str] = set()  # options this check does not know, read both ways
        for a in args:
            if a == "--":
                break
            if not a.startswith("-") or "=" in a:
                continue
            if a.startswith("--"):
                if a not in known | GIT_CLONE_SWITCHES and not a.startswith("--no-"):
                    others.add(a)
                continue
            for letter in a[1:]:  # a cluster (`-qn`), read a letter at a time as pflag does
                if f"-{letter}" in known:
                    break  # takes the rest as its value
                if f"-{letter}" not in GIT_CLONE_SWITCHES:
                    others.add(f"-{letter}")
        readings = [known, known | others] if others else [known]
    elif name == "gh" and argv[1:3] == ["repo", "clone"]:
        # gh's parseCloneArgs: after the repo, the first word names the folder unless it is a
        # flag; the words after `--` go to git clone, and `--bare` there adds `.git`.
        values = gh_values(gh_table()["commands"].get("repo clone"))
        bare = [v for f, v in pflag_options(argv[3:], values) if f is None]
        if not bare:
            return None
        extra = bare[1:]
        gitflags = argv[argv.index("--") + 1 :] if "--" in argv else []
        bare_repo = any(
            f in ("--bare", "--mirror") for f, _ in pflag_options(gitflags, GIT_CLONE_VALUES)
        )
        if extra and not extra[0].startswith("-"):
            dest = extra[0]
        elif any(f is None for f, _ in pflag_options(gitflags, GIT_CLONE_VALUES)):
            return None  # a git clone positional among its flags: this check cannot place it
        else:
            dest = re.split(r"[/:]", bare[0].rstrip("/"))[-1]
            dest = dest[:-4] if dest.endswith(".git") else dest
            dest += ".git" if bare_repo else ""
        return None if not dest or "$" in dest or "`" in dest else [dest]
    elif name == "gh" and argv[1:3] == ["repo", "create"]:
        args = argv[3:]
        args = args[: args.index("--")] if "--" in args else args
        options = list(pflag_options(args, gh_values(gh_table()["commands"].get("repo create"))))
        if not any(f in ("-c", "--clone") and pflag_true(v) for f, v in options):
            return []
        names = [v.rstrip("/").rpartition("/")[2] for f, v in options if f is None]
        return [names[0]] if names and names[0] and "$" not in names[0] else None
    else:
        return []
    dests = []
    for values in readings:
        bare = [v for f, v in pflag_options(args, values) if f is None]
        # git clone --separate-git-dir makes that folder too
        dests += [v for f, v in pflag_options(args, values) if f == "--separate-git-dir" and v]
        if not bare:
            return None
        dest = bare[1] if len(bare) > 1 else re.split(r"[/:]", bare[0].rstrip("/"))[-1]
        dest = dest[:-4] if len(bare) == 1 and dest.endswith(".git") else dest
        if len(bare) == 1 and {"--bare", "--mirror"} & set(args):
            dest += ".git"  # git names a bare clone NAME.git
        if not dest or "$" in dest or "`" in dest:
            return None
        dests.append(dest)
    return list(dict.fromkeys(dests))


# Commands whose effect on the folder, the environment or what runs next this guard does not
# fully read: a gh write that names no repo on a line holding one refuses (unresolved_form).
UNRESOLVED_COMMANDS = {
    "eval", "source", ".", "exec", "trap", "alias", "unalias", "set", "shopt", "enable",
    "builtin", "command", "hash", "read", "mapfile", "readarray", "let", "getopts", "wait",
    "coproc", "declare", "typeset", "local", "readonly", "pushd", "popd", "function",
    "watch", "script", "su", "uv", "uvx", "npx", "flock", "parallel", "xargs", "busybox",
}  # fmt: skip
# Those that may run a word of their own as a command this guard does not read
# (unresolved_forms): builtins that keep the line from being read whole, and OWN_RUNNERS,
# separate processes that cannot change this shell.
RUNNERS = {"alias", "enable", "hash", "watch", "script", "su", "uv", "uvx", "npx", "flock"} | {
    "busybox",
}  # fmt: skip
OWN_RUNNERS = {"watch", "script", "su", "uv", "uvx", "npx", "flock", "busybox"}
# git subcommands that run no command named on the line; any other (`rebase --exec`, `bisect
# run`, an alias) may, as may any git given `-c`, `--config-env` or `--exec-path`.
GIT_RUNS_NOTHING = {
    "add", "am", "apply", "blame", "branch", "cat-file", "checkout", "cherry-pick", "clean",
    "clone", "commit", "config", "describe", "diff", "fetch", "format-patch", "gc", "grep",
    "init", "log", "ls-files", "ls-remote", "merge", "mv", "notes", "pull", "push", "reflog",
    "remote", "reset", "restore", "rev-list", "rev-parse", "revert", "rm", "shortlog", "show",
    "stash", "status", "switch", "tag", "worktree",
}  # fmt: skip
# `$(cat FILE)`, `$(< FILE)`, `$(cat <<'EOF' ...)` (its body stripped to a marker) and `$((...))`.
SUBSTITUTION_OK_RE = LazyPattern(
    r"\$\(\(|\$\(\s*(?:cat\s+[^()$`;&|<>\n]*|<\s*[^()$`;&|<>\n]*"
    r"|cat\s*<<-?\s*\0H\d+\0\s*)\)"
)
# gh as a word that may be a command name: `/usr/bin/gh` counts; `gh-pages`, `x.gh` and
# `test_gh_target` do not.
GH_WORD_RE = LazyPattern(r"(?<![\w.-])gh(?![\w.-])")


def live_starts(text: str, needle: str) -> list[int]:
    """Where NEEDLE starts in TEXT as bash reads it as syntax: outside single quotes and
    comments, not escaped by a backslash. Quoting starts afresh inside `$(...)`, as in bash;
    an unclosed single quote hides nothing."""
    if needle not in text:
        return []
    found: list[int] = []
    stack: list[bool] = []  # per open `$(`: whether it sits in double quotes; a `)` that
    # closes a subshell in it closes it early, which only finds more
    dq, i, n = False, 0, len(text)
    while i < n:
        c = text[i]
        if c == "\\":
            i += 2
            continue
        if c == "'" and not dq:
            end = text.find("'", i + 1)
            i = i + 1 if end < 0 else end + 1
            continue
        if c == "#" and not dq and (i == 0 or text[i - 1] in " \t\n;&|()"):
            end = text.find("\n", i)
            i = n if end < 0 else end
            continue
        if text.startswith(needle, i):
            found.append(i)
        if c == '"':
            dq = not dq
        elif text.startswith("$(", i):
            stack.append(dq)
            dq = False
            i += 2
            continue
        elif c == ")" and stack and not dq:
            dq = stack.pop()
        i += 1
    return found


def unresolved_form(
    groups: list[list[str]], text: str, bodies: list, raw: str = "", cwd: Path | None = None
) -> str:
    """The first shell form in a line (its GROUPS before splicing, its TEXT with heredoc
    bodies out, its heredoc BODIES, the line as given in RAW) whose effect on where gh runs,
    what it gets or whether it runs this guard does not fully read; "" for a line it reads
    whole. Read whole are plain commands joined by `;`, `&&`, `|` and newlines, literal
    `cd DIR`, `export NAME=VALUE`, `unset NAME`, `NAME=VALUE` prefixes, `$(cat FILE)` or
    `$(cat <<'EOF' ...)` values, commands run by another (a wrapper, `bash -c`, `uv run`),
    which cannot change this shell, a virtualenv's activate script (read in CWD), and any
    text in single quotes or after a backslash, which bash keeps as written."""
    forms = unresolved_forms(groups, text, bodies, raw, cwd)
    return next((what for what, _, whole, _ in forms if whole), "")


def unresolved_forms(
    groups: list[list[str]], text: str, bodies: list, raw: str = "", cwd: Path | None = None
):
    """Each form of the line, in its order, as (what it is, how a gh word may run there unread,
    whether it keeps the line from being read whole, its words). How it may run: "own" for a
    command that runs its own words unread (`uv run`, `npx`, a git that may run a command),
    "line" for one that may turn any word of the line into a command (a command word from an
    expansion, `xargs -I`, a shell reading its input, a heredoc body it does not read), else
    "". A substitution, subshell or `&` is read as commands; so is a loop or `if` body, a
    wrapper's command and a `bash -c` text."""
    if live_starts(text, "`"):
        yield "a backquoted substitution", "", True, []
    # strip_heredocs decodes `$'...'`, so the line as given is read, one line at a time so a
    # quote in a heredoc body hides nothing after it.
    if "$'" in raw and any(live_starts(line, "$'") for line in raw.splitlines()):
        yield "`$'...'` quoting", "", True, []
    toks = tokenize(text) or []
    for i, tok in enumerate(toks):
        if isinstance(tok, Word) or not SEPARATOR_RE.match(tok):
            continue
        for op in OPERATOR_RE.findall(tok):
            before = toks[i - 1] if i else ""
            after_dollar = before.endswith("$") and not isinstance(before, Word)
            arithmetic = i > 1 and before == "(" and toks[i - 2].endswith("$")
            if op == "(" and not (after_dollar or arithmetic):
                function = toks[i + 1 : i + 2] == [")"]
                yield ("a function" if function else "a subshell"), "", True, []
            if op == "&":
                yield "a background job (`&`)", "", True, []
    for at in live_starts(text, "$("):
        if not SUBSTITUTION_OK_RE.match(text, at):
            yield "a command substitution", "", True, []
    for _, body, quoted in bodies:
        if not quoted and ("$(" in body or "`" in body):
            yield "a substitution in a heredoc body", "line", True, []
    writes = any(t in CREATE_REDIRECTS or Path(t).name == "tee" for g in groups for t in g)
    states = False
    for g in groups:
        if g in ([PUSH], [POP]):
            continue
        if g == [OR]:
            if states:
                yield "a `||` after a cd or an export", "", True, []
            continue
        if is_marker(g):
            continue
        words = drop_redirections(g)
        k = 0
        while k < len(words) and ASSIGNMENT_RE.match(words[k]):
            if "$" in words[k] or "`" in words[k]:
                yield "an assignment from an expansion", "", True, []
            states = True
            k += 1
        if k == len(words):
            continue
        command, args = words[k], words[k + 1 :]
        name = Path(command).name
        if (BRACE_RE.search(command) and not isinstance(command, Word)) or (
            ("$" in command or "`" in command) and "/" not in EXPANSION_RE.sub("", command)
        ):
            # A quoted brace word is a Word, kept as written; a path (`"$VENV/bin/python"`)
            # runs a file.
            yield f"`{command}` as a command word", "line", True, words
        if command in RESERVED or command in BLOCK_ENDS or command in BLOCK_CLOSE:
            yield f"`{command}`", "", True, []
        inner = unwrap_wrappers(words[k:])[0] if name in WRAPPERS else words[k:]
        inner_name = Path(inner[0]).name if inner else ""
        if name == "parallel":
            yield "`parallel`", "line", False, words  # its input may be the command
        own_options = words[k + 1 : len(words) - len(inner)]  # a wrapper's, before its command
        if name == "xargs" and (
            any(a.startswith(("-I", "-i", "--replace")) for a in own_options)
            or inner_name in SHELLS | {"eval", "source", "."}
        ):
            yield "`xargs` building a command from its input", "line", False, words
        if name in ("source", ".") and plain_activate(words[k:], cwd or Path(), {}):
            pass  # a virtualenv's activate script, read now
        elif name == "set" and not set_exports(args):
            pass  # `set -euo pipefail`: no variable reaches gh that was not exported before
        elif name in UNRESOLVED_COMMANDS and name not in WRAPPERS:
            if name in ("source", ".") or (
                name == "eval" and any("$" in a or "`" in a for a in args)
            ):
                stdin = args[:1] in (["-"], ["/dev/stdin"])
                scope = "line" if name == "eval" or writes or stdin else ""
                yield f"`{name}`", scope, True, words
            elif name in RUNNERS:
                yield f"`{name}`", "own", name not in OWN_RUNNERS, words
            else:
                yield f"`{name}`", "", True, []
        c_text = shell_c_text(words[k:]) if name in SHELLS else None
        if c_text is not None and command_groups(c_text) is None:
            yield f"`{name} -c` text this check cannot read", "own", False, words
        elif name in SHELLS and c_text is None:
            # A script reads only what is in it: what the line writes, or its input.
            script = [a for a in args if not a.startswith(("-", "+"))]
            if not script or "-s" in args or writes:
                yield f"`{name}` reading a script or its input", "line", False, words
        if name == "git" and git_may_run(args):
            yield (
                "a git that may run a command (`-c`, an alias, `rebase --exec`)",
                "own",
                False,
                words,
            )
        if name == "find" and FIND_EXEC & set(args):
            yield "`find -exec`", "", True, []
        if name == "cd":
            if len(args) != 1 or args[0] == "-" or args[0].startswith("~") or "$" in args[0]:
                yield "a `cd` this check cannot place", "", True, []
            states = True
        elif name == "export":
            if any(a.startswith("-") or "=" not in a or "$" in a or "`" in a for a in args):
                yield "an `export` this check cannot read", "", True, []
            states = True
        elif name == "unset":
            states = True


def set_exports(args: list[str]) -> bool:
    """Whether `set` with ARGS may export what later assignments set: `-a` (allexport), `-k`
    (keyword), their `-o` names, or anything this check does not know as a plain switch."""
    named = iter(args)
    for tok in named:
        if tok in ("-o", "+o"):
            if next(named, "allexport") not in SET_SAFE_NAMES:
                return True
        elif tok == "--":
            return False
        elif tok[:1] not in "-+" or len(tok) < 2:
            return True
        elif tok[-1] == "o" and not set(tok[1:-1]) - SET_SAFE_FLAGS:
            if next(named, "allexport") not in SET_SAFE_NAMES:
                return True
        elif set(tok[1:]) - SET_SAFE_FLAGS:
            return True
    return False


SET_SAFE_FLAGS = set("eubvxfhmnBCEHPT")
SET_SAFE_NAMES = {
    "errexit", "nounset", "pipefail", "xtrace", "verbose", "noglob", "noclobber", "errtrace",
    "functrace", "hashall", "monitor", "noexec", "notify", "physical", "braceexpand",
    "histexpand", "history", "ignoreeof", "interactive-comments", "posix", "vi", "emacs",
}  # fmt: skip


def git_may_run(args: list[str]) -> bool:
    """Whether git with ARGS (its words after `git`) may run a command named on the line: a
    `-c`, `--config-env` or `--exec-path` option, or a subcommand not in GIT_RUNS_NOTHING."""
    i = 0
    while i < len(args):
        tok = args[i]
        if tok in ("-c", "--config-env") or tok.startswith(("-c", "--config-env=", "--exec-path")):
            return True
        if tok in GIT_GLOBAL_VALUE:
            i += 2
            continue
        if not tok.startswith("-"):
            return tok not in GIT_RUNS_NOTHING
        i += 1
    return False


def implicit_repo(
    cwd: Path, env: Mapping[str, str | None] | None = None
) -> tuple[str | None, str, str]:
    """The one repo a gh command naming none can act on in `cwd`, read from git config alone:
    every remote gh can read names it, and no `gh repo set-default` mark names another. gh
    picks among several remotes by an order, a mark only some commands read and the hosts it
    is signed in to, so several repos, or a remote this check cannot read, refuse instead of
    a guess. ENV is what gh's git calls get beyond this hook's environment (`GIT_DIR`); a
    `git remote -v` that fails reads as no remote, since gh's own, run the same way, fails too.
    Returns that repo ("" when no remote is readable: gh stops on its own), or None, why, and
    the repo to suggest (origin's, else "")."""
    listing = run_git(cwd, [], "remote", "-v", env=env) or ""
    urls: dict[str, dict[str, str]] = {}
    for line in listing.splitlines():
        name, _, rest = line.partition("\t")
        # A partial clone's fetch line ends `(fetch) [blob:none]`; gh's remoteRE reads past it.
        m = REMOTE_LINE_RE.match(rest)
        url, kind = (m.group(1), f"({m.group(2)})") if m else rest.rpartition(" ")[::2]
        urls.setdefault(name, {})[kind] = url
    remotes: dict[str, str] = {}
    for name, u in urls.items():
        fetch, push = remote_repo(u.get("(fetch)", "")), remote_repo(u.get("(push)", ""))
        repo = fetch or push  # gh reads the push URL when the fetch URL names no repo
        if repo:
            remotes[name] = repo
        elif fetch is not None or push is not None:
            remotes[name] = f"?{name}"
    home = next((r for n, r in remotes.items() if n.lower() == "origin"), "")
    home = "" if home.startswith("?") else home
    repos = sorted(set(remotes.values()))
    if len(repos) > 1 and any(r.startswith("ssh:") for r in repos):
        # gh maps an ssh alias to its host through ssh config: the same repo reached by an
        # alias and by https is one repo. Only a refusal pays for `ssh -G`.
        remotes = {n: resolved_repo(r) for n, r in remotes.items()}
        home = resolved_repo(home)
        repos = sorted(set(remotes.values()))
    if len(repos) > 1:
        named = ", ".join(
            f"remote `{r[1:]}` (a URL it cannot read)" if r.startswith("?") else repo_flag(r)
            for r in repos
        )
        return None, f"this clone's remotes name {named}", home
    if not repos:
        return "", "", ""
    repo = repos[0]
    marks = run_git(cwd, [], "config", "--get-regexp", r"^remote\..*\.gh-resolved$", env=env) or ""
    for line in marks.splitlines():
        key, _, value = line.partition(" ")
        name, value = key[len("remote.") : -len(".gh-resolved")], value.strip()
        own = repo.partition("/")[2]
        if name in remotes and value != "base" and (repo.startswith("?") or value.lower() != own):
            return None, f"`gh repo set-default` set remote `{name}` to {value}", home
    return repo, "", home


def cobra_width(tok: str) -> int:
    """How many words a word before a gh subcommand takes, as cobra finds the subcommand:
    0 for a plain word (the subcommand), 2 for an option cobra reads with a value there (-R,
    --repo, a bare --name but --help, a two-letter -x, -h too), else 1 (an empty word too,
    which cobra skips)."""
    if tok in GH_GLOBAL_VALUE_FLAGS:
        return 2
    if tok == "--help":
        return 1  # gh's --help is a switch; its -h has no such flag, so cobra reads a value
    if tok.startswith("--") and "=" not in tok and tok != "--":
        return 2
    if len(tok) == 2 and tok[0] == "-" and tok != "--":
        return 2
    return 1 if tok == "" or tok.startswith("-") else 0


def pflag_options(args: list[str], values: set[str]):
    """Each word of ARGS as gh's flag parser (pflag) reads it, as (flag, value): a long
    option's value after `=` or, for one in VALUES, in the next word; short options grouped in
    one word (`-fd TEXT`), the first in VALUES taking the rest of the word (dropping a leading
    `=`) or the next word. A switch's value is None, or what follows its `=`. An argument,
    and every word after `--`, comes as (None, word)."""
    i = 0
    while i < len(args):
        tok = args[i]
        i += 1
        if tok == "--":
            for word in args[i:]:
                yield None, word
            return
        if tok.startswith("--"):
            name, eq, value = tok.partition("=")
            if name in values and not eq:
                value = args[i] if i < len(args) else ""
                i += 1
            yield name, value if eq or name in values else None
            continue
        if not tok.startswith("-") or tok == "-":
            yield None, tok
            continue
        for k in range(1, len(tok)):
            flag = "-" + tok[k]
            if flag in values:
                value = tok[k + 1 :]
                if len(value) > 1 and value[0] == "=":  # pflag drops it after any letter
                    value = value[1:]
                elif not value:
                    value = args[i] if i < len(args) else ""
                    i += 1
                yield flag, value
                break
            if tok[k + 1 : k + 2] == "=":
                yield flag, tok[k + 2 :]
                break  # `-d=t`: the switch's own value, and no more options after it
            yield flag, None


def pflag_true(value: str | None) -> bool:
    """Whether a switch pflag_options read is on: given alone, or set to a value Go's
    strconv.ParseBool reads as true."""
    return value is None or value in ("1", "t", "T", "TRUE", "true", "True")


_GH_TABLE: dict | None = None


def gh_table() -> dict:
    """gh's commands as scripts/gh_commands.py read them from gh's own help: `groups`, the
    paths that have subcommands, and `commands`, each path's facts (R: it takes -R; h: its -h
    is help; values: its options that take a value; is: its own name, for an alias)."""
    global _GH_TABLE
    if _GH_TABLE is None:
        _GH_TABLE = json.loads(Path(__file__).with_name("gh_commands.json").read_bytes())
    return _GH_TABLE


def gh_values(spec: dict | None) -> set[str]:
    """The options of the command SPEC describes that take a value, -R/--repo among them when
    it takes one; none for a command the table lacks."""
    if spec is None:
        return set()
    return set(spec["values"]) | (GH_GLOBAL_VALUE_FLAGS if spec["R"] else set())


def gh_command(
    words: list[str], argv: list[str], at: list[int]
) -> tuple[str, dict | None, list[int]]:
    """The gh command WORDS (its first two words, found at AT in ARGV) runs: its path by its
    own name, its facts from gh_table (None for one the table lacks: a variable, an alias, an
    extension, a newer gh's), and where each of its words sits in ARGV. A nested group's
    subcommand (`gh repo deploy-key add`) is found as cobra finds the others; a group alone
    keeps the group's path."""
    table = gh_table()
    if words and words[0] in table["commands"]:  # `gh api`: its next word is an argument
        words, at = words[:1], at[:1]
    key = " ".join(words)
    if len(words) == 2 and key in table["groups"]:
        i = at[1] + 1
        while i < len(argv) and cobra_width(argv[i]):
            i += cobra_width(argv[i])
        if i < len(argv):
            key, at = f"{key} {argv[i]}", [*at, i]
    spec = table["commands"].get(key)
    return (spec.get("is", key) if spec else key), spec, at


def parse_gh_api(args: list[str]) -> tuple[str | None, list[tuple[str, str]]]:
    """A `gh api` command's endpoint (its first argument) and its value options in order, as
    (name, value), read as gh's flag parser reads them (pflag_options) with the options gh's
    own help lists for `gh api`: `--name=value`, `--name value`, `-Xvalue`, `-iXPOST` alike."""
    values = gh_values(gh_table()["commands"].get("api"))
    endpoint = None
    options: list[tuple[str, str]] = []
    for flag, value in pflag_options(args, values):
        if flag is None:
            endpoint = value if endpoint is None else endpoint
        elif flag in values and value is not None:
            options.append((flag, value))
    return endpoint, options


class Verdict:
    def __init__(self, agy: bool = False) -> None:
        self.denies: list[str] = []
        # The guard option each refusal in denies came from, in the same order.
        self.guards: list[str] = []
        self.warnings: list[str] = []
        self.agy = agy

    def deny(self, guard: str, why: str) -> None:
        self.denies.append(why)
        self.guards.append(guard)

    def reason(self) -> str:
        """The refusals, each once, in the order they were made."""
        return "\n".join(dict.fromkeys(self.denies))

    def emit(self) -> None:
        if self.denies:
            out = hook_output.deny(self.reason(), self.agy)
        elif self.warnings:
            out = hook_output.warn("\n".join(self.warnings), self.agy)
        else:
            return
        json.dump(out, sys.stdout)


class Guards:
    def __init__(self, bodies: list[tuple[str, str, bool]], who: str = ""):
        self.bodies = bodies
        # Files the subcommands so far write: the heredoc each was written from, or None
        # when that text cannot be known here.
        self.written: dict[str, int | None] = {}
        # The stdin heredoc of the subcommand being checked.
        self.stdin_heredoc: int | None = None
        # Its other stdin redirect, `< FILE` or `<<< WORD`, and whether one cannot be followed.
        self.stdin_other: tuple[str, str] | None = None
        self.stdin_odd = False
        self.stdin_redirects = 0
        # The variables as written, before heredocs and files (`run`'s `raw`).
        self.raw: dict[str, str] = {}
        # The subcommand's own environment changes (prefix_env): set or removed variables,
        # and the names it keeps when it clears the rest (None: it clears nothing).
        self.prefix: dict[str, str | None] = {}
        # The line's bodies and changes, from read_shape; None for a line with no body.
        self.shape: Shape | None = None
        self.visited: set[Path] = set()
        self.kept: frozenset[str] | None = None
        # What this command changed in the environment of what it runs: a value an `export`
        # set or an assignment to an exported name changed, or None for an `unset`.
        self.child_env: dict[str, str | None] = {}
        # Names a command bash may have skipped set (`false && R=x`): unknown to repo decisions.
        self.doubtful: set[str] = set()
        self.arrays: set[str] = set()  # names the line makes arrays (run)
        # Other folders the subcommand being checked may run in (a cd bash may have skipped).
        self.alt_cwds: set[Path] = set()
        # Each file's text as `resolve` read it, which READ_RE sentinels name.
        self.captured: list[str] = []
        # The agent the call came from ("" for the main thread), for the catch log.
        self.who = who
        # `git add` calls seen so far in this command, which a later commit would include.
        self.pending_adds: list[Command] = []
        # Repos where an earlier git subcommand in this command may move refs before a push runs,
        # and whether any git subcommand ran before (a push alone with a missing ref sends nothing).
        self.moved_in: set[Path] = set()
        self.git_before = False
        self.side_words: set[str] = set()
        self.created_scratch: list[str] = []
        self.writer_text = ""
        self.errors: list[str] = []
        self.verdict = Verdict()
        self._repo_off: dict[tuple, set[str]] = {}
        # implicit_repo's answer per folder and git environment, for a command of several gh.
        self._implicit: dict[tuple, tuple[str | None, str, str]] = {}
        # Each command on the line that changes the remotes or the set-default mark, by its
        # index (remote_change), and the index of the command being checked.
        self.remote_changes: dict[int, str] = {}
        self.unnamed = ""  # a command word from a variable or substitution (run)
        self.reread_argv: list[str] | None = None  # reread's command, when it finds one
        self.text = ""  # the line, heredoc bodies out (check)
        self.raw_text = ""  # the line as given (check)
        self.line_groups: list[list[str]] = []  # the line's commands before splicing (run)
        self._unresolved: str | None = None
        self.start_cwd: Path | None = None  # the folder the line starts in (run)
        self.rough = False  # tokenize rejected the line: its words are a rough split (check)
        self.gh_checked: set[tuple[str, ...]] = set()  # each gh command check_gh read
        self.clone_dirs: set[Path] = set()  # the folders clones on the line make (run)
        self.at = 0

    def enabled(self, key: str, cmd: Command, local: bool = True) -> bool:
        """Whether guard `key` checks this command. A folder that is not there (a removed
        worktree) leaves every lookup in it empty: a blocking guard refuses, the warning
        reports. `gh` (local=False) scans its own text, so it reads no repo there."""
        if not option_on(key):
            return False
        if "\0" in str(cmd.cwd):
            raise ValueError(f"a NUL byte in the folder {cmd.cwd!r}")
        if not cmd.cwd.is_dir():
            if not local:
                return True
            why = (
                f"phylax: this command runs in {cmd.cwd}, which is not an existing folder (a "
                "removed worktree?), so the git guard cannot check it. Run cd to an existing "
                "folder first."
            )
            if key in BLOCKING:
                self.verdict.deny(key, why)
            elif why not in self.errors:
                self.errors.append(why)
            return False
        env = cmd.env or {}
        cache_key = (str(cmd.cwd), tuple(cmd.repo_args), tuple(sorted(env.items())))
        if cache_key not in self._repo_off:
            listing = run_git(
                cmd.cwd, cmd.repo_args, "config", "--get-regexp", r"^phylax\.", env=env
            )
            last: dict[str, str] = {}  # git reads a key's last value, the repo's over global
            for line in (listing or "").splitlines():
                name, _, value = line.partition(" ")
                last[name.lower()] = value.strip().lower()
            self._repo_off[cache_key] = {n for n, v in last.items() if v in FALSE_VALUES}
        return repo_key(key).lower() not in self._repo_off[cache_key]

    def check_attribution(
        self,
        what: str,
        texts: list[str],
        files: list[str],
        cwd: Path,
        keyword: str,
        argv: list[str],
        env: dict[str, str],
    ) -> None:
        """Scan the message text, any message file, and text this command may write into it.

        Values are expanded with the variables known at this point, and the whole
        argv is scanned joined, since nested quotes inside `$(...)` split a value.
        A heredoc counts when the logical line that opens it names the guarded
        subcommand (`keyword`), a message file, or a variable a value uses.
        `$(cat FILE)` and `$(< FILE)` in a value read FILE. A file read from stdin,
        missing, or named by another command here (a redirect, `tee`) may be written
        by this command, so `echo`/`printf` arguments count too. Filters such as grep
        or sed are not scanned: they remove lines.
        """
        texts = [expand(t, env, unknown=None) for t in texts] + [" ".join(argv)]
        files = list(files) + [m.group(1) for t in texts for m in CAT_SUBST_RE.finditer(t)]
        variables = {m.group(1) or m.group(2) for t in texts for m in VAR_RE.finditer(t)}
        names = {keyword, *variables, *(os.path.normpath(f) for f in files)}
        scan = list(texts)
        for opener, body, _ in self.bodies:
            words = {os.path.normpath(w) for w in re.split(r"[\s;&|()<>\"'=$]+", opener) if w}
            if names & words:
                scan.append(body)
        side = {os.path.normpath(w) for w in self.side_words}
        for path in files:
            content = None if path == "-" else read_message_file(path, cwd)
            if content is not None:
                scan.append(content)
            if content is None or os.path.normpath(path) in side:
                scan.append(self.writer_text)
        for text in scan:
            for line in text.splitlines():
                if ATTRIBUTION_RE.search(line):
                    why = (
                        f"phylax: {what} carries an attribution line: {line.strip()!r}. "
                        "Remove it and retry. To allow attribution lines in this repo, run "
                        f"`git config {repo_key(ATTRIBUTION)} false`."
                    )
                    self.verdict.deny(ATTRIBUTION, why)
                    return

    def deny_scratch(self, how: str) -> None:
        why = (
            f"phylax: {how}. COMMITS.md is a local scratchpad and never goes in a commit. "
            "Unstage it with `git restore --staged COMMITS.md` if needed, and retry without it. "
            f"To allow it in this repo, run `git config {repo_key(COMMITS_MD)} false`."
        )
        self.verdict.deny(COMMITS_MD, why)

    def check_add(self, cmd: Command) -> None:
        if not self.enabled(COMMITS_MD, cmd):
            return
        named = [a for a in cmd.args if not a.startswith("-") and is_scratch_path(a)]
        if named:
            self.deny_scratch(f"`git add` names {named[0]}")
            return
        paths = [a for a in cmd.args if not a.startswith("-")]
        broad = not paths or any(a in {".", ":/", "-A", "--all"} for a in cmd.args)
        if self.created_scratch and broad:
            self.deny_scratch(f"this command creates {self.created_scratch[0]} and then stages it")
            return
        if any(a in ADD_INTERACTIVE for a in cmd.args):
            return
        # git add exits 1 when one named path is ignored, yet still adds the rest.
        dry = run_git(cmd.cwd, cmd.repo_args, "add", "--dry-run", *cmd.args, check=False)
        hits = [m.group(1) for m in re.finditer(r"^add '(.*)'$", dry or "", re.MULTILINE)]
        hits = [h for h in hits if is_scratch_name(h)]
        if hits:
            self.deny_scratch(f"`git add` would stage {hits[0]}")

    def check_commit_scratch(self, cmd: Command, commit: Commit) -> None:
        if not self.enabled(COMMITS_MD, cmd):
            return
        named = [p for p in commit.pathspecs if is_scratch_path(p)]
        if named:
            self.deny_scratch(f"`git commit` names {named[0]}")
            return
        # `git status` works before the first commit, which `git diff HEAD` does not.
        # X is index vs HEAD, Y is worktree vs index.
        # A deletion (D) removes the scratchpad from history's next commit; that passes.
        hits: list[str] = []
        specs = bool(commit.pathspecs or commit.pathspec_file)
        entries = [e for e in status_entries(cmd) if is_scratch_name(e[0])]
        for path, x, y in entries:
            staged, changed = x not in " ?D", y not in " ?D"
            if (staged and (not specs or commit.include)) or (commit.all and changed):
                hits.append(path)
            elif commit.pathspec_file and (staged or changed):  # unknown pathspec list
                hits.append(path)
        if commit.pathspecs and not commit.pathspec_file:
            for path, x, y in status_entries(cmd, commit.pathspecs):
                if is_scratch_name(path) and (x not in " ?D" or y not in " ?D"):
                    hits.append(path)
        if hits:
            self.deny_scratch(f"this commit would include {hits[0]}")

    def toplevel(self, cmd: Command) -> Path | None:
        top = run_git(cmd.cwd, cmd.repo_args, "rev-parse", "--show-toplevel")
        return Path(top.strip()) if top and top.strip() else None

    def check_commit_secrets(self, cmd: Command, commit: Commit) -> None:
        """Scan what this commit would add, including the paths an earlier `git add` in this
        command, `-a`, or the commit's own pathspecs stage. Those are staged into a copy of the
        index (GIT_INDEX_FILE), so the real index is untouched and the scan sees only added lines.
        Hunk-picking adds (`-p`) are taken as whole paths: a wider scan, never a narrower one.
        The replayed adds write blobs to the object store even when the commit is refused; they
        stay local and `git gc` removes them."""
        if not self.enabled(SECRETS, cmd):
            return
        top = self.toplevel(cmd)
        if top is None:
            return  # not a work tree: the commit itself will fail
        replay = [
            (a, [x for x in a.args if x not in ADD_REPLAY_DROP])
            for a in self.pending_adds
            if self.toplevel(a) == top
        ]
        if commit.all:
            replay.append((cmd, ["-u"]))
        if commit.pathspec_file:
            replay.append((cmd, ["-A"]))  # an unknown path list: everything it could name
        elif commit.pathspecs:
            replay.append((cmd, ["--", *commit.pathspecs]))
        import shutil
        import tempfile

        with tempfile.TemporaryDirectory(prefix="phylax-secrets-") as tmp:
            git_env = repo_env(cmd)
            if replay:
                real = run_git(
                    cmd.cwd,
                    cmd.repo_args,
                    "rev-parse",
                    "--path-format=absolute",
                    "--git-path",
                    "index",
                )
                index = Path(tmp) / "index"
                if real and Path(real.strip()).is_file():
                    shutil.copyfile(real.strip(), index)
                git_env["GIT_INDEX_FILE"] = str(index)
                for add, args in replay:
                    # A path the real add would refuse fails it too; the rest still stage here.
                    run_git(
                        add.cwd,
                        add.repo_args,
                        "add",
                        *args,
                        check=False,
                        env=git_env,
                        timeout=ADD_TIMEOUT,
                    )
            self.scan_secrets("this commit", "commit", top, git_env, None, Path(tmp))

    def check_push_secrets(self, cmd: Command) -> None:
        """Scan the commits this push would send that the remote's tracking refs do not hold yet.
        Stale tracking refs only widen the scan. Catches commits the commit guard never saw."""
        if not self.enabled(SECRETS, cmd):
            return
        top = self.toplevel(cmd)
        if top is None:
            return
        remote, refspecs, flags = parse_push(cmd.args)
        if flags & PUSH_DELETE or flags & {"-n", "--dry-run"}:
            return
        known = (run_git(cmd.cwd, cmd.repo_args, "remote") or "").split()
        if remote is None:
            remote = self.default_remote(cmd)

        def config(key: str) -> str:
            return (run_git(cmd.cwd, cmd.repo_args, "config", "--get-all", key) or "").strip()

        srcs: list[str] = []
        if "--mirror" in flags or (remote in known and config(f"remote.{remote}.mirror") == "true"):
            srcs.append("--all")
        if flags & PUSH_ALL:
            srcs.append("--branches")
        if "--tags" in flags:
            srcs.append("--tags")
        for spec in refspecs:
            src = spec.lstrip("+").split(":", 1)[0]
            if not src or src.startswith("^"):
                continue  # a deletion, or a negative refspec (it only narrows the push)
            if "*" in src:
                srcs.append(f"--glob={src}" if src.startswith("refs/") else "--branches")
            else:
                srcs.append(src)
        if not srcs and not refspecs:
            # A configured push refspec or push.default=matching sends more than HEAD.
            wide = remote in known and bool(config(f"remote.{remote}.push"))
            wide = wide or config("push.default") == "matching"
            srcs = ["--branches"] if wide else ["HEAD"]
        if not srcs:
            return  # only deletions (`:branch`)
        named = [x for x in srcs if not x.startswith("--")]
        unresolved = [
            x
            for x in named
            if run_git(cmd.cwd, cmd.repo_args, "rev-parse", "-q", "--verify", f"{x}^{{commit}}")
            is None
        ]
        if unresolved and not self.git_before:
            return  # git refuses the whole push, so it sends nothing
        widened = top in self.moved_in or bool(unresolved)
        if widened:
            # Run in one line after a checkout, commit or merge, the push sends refs that do not
            # exist or point elsewhere at hook time: scan HEAD, what resolves, and every local
            # branch and tag. Commits made in the same line are the commit scan's.
            srcs = [x for x in srcs if x not in unresolved] + ["HEAD", "--branches", "--tags"]
        # Commits any remote holds are already on a server (a fork's upstream included), so the
        # scan is what no remote has yet; a first push never rescans the whole history.
        # `--` ends the revisions, so a branch named like a folder is never read as a path.
        log_opts = " ".join([*dict.fromkeys(srcs), "--not", "--remotes", "--"])
        what = (
            "this push (scanned wide: every local branch and tag no remote holds, since an "
            "earlier command in this line may move them; run the push as a command of its own "
            "to scan only what it sends)"
            if widened
            else "this push"
        )
        import tempfile

        with tempfile.TemporaryDirectory(prefix="phylax-secrets-") as tmp:
            self.scan_secrets(what, "push", top, repo_env(cmd), log_opts, Path(tmp))

    def default_remote(self, cmd: Command) -> str:
        """The remote a bare `git push` uses: pushRemote, pushDefault, the branch's remote,
        else origin."""
        branch = (
            run_git(cmd.cwd, cmd.repo_args, "symbolic-ref", "--short", "-q", "HEAD") or ""
        ).strip()
        keys = [f"branch.{branch}.pushRemote", "remote.pushDefault", f"branch.{branch}.remote"]
        for key in keys if branch else keys[1:2]:
            value = (run_git(cmd.cwd, cmd.repo_args, "config", "--get", key) or "").strip()
            if value:
                return value
        return "origin"

    def scan_secrets(
        self,
        what: str,
        kind: str,
        top: Path,
        git_env: dict[str, str],
        log_opts: str | None,
        tmp: Path,
    ) -> None:
        import secret_scan

        event = {"kind": kind, "repo": str(top), "agent": self.who}
        try:
            name, findings = secret_scan.scan(kind, top, git_env, log_opts, tmp)
        except secret_scan.ScanError as exc:
            secret_scan.log_event({**event, "outcome": "no_verdict", "reason": str(exc)})
            why = (
                f"phylax: {what} was not run because the secret scan gave no verdict: {exc}. "
                "Retry it as a command of its own; if it fails again, stop and ask the user. "
                f"Switching the guard off (`git config {repo_key(SECRETS)} false`) is the user's "
                "call, not yours."
            )
            self.verdict.deny(SECRETS, why)
            return
        if not findings:
            return
        secret_scan.log_event(
            {
                **event,
                "outcome": "blocked",
                "engine": name,
                "findings": [f.as_dict() for f in findings],
            }
        )
        shown = "; ".join(f.where() for f in findings[:5])
        more = f" and {len(findings) - 5} more" if len(findings) > 5 else ""
        why = (
            f"phylax: {what} would add a secret ({name}): {shown}{more}. Remove it and use a "
            "placeholder the scanner accepts or a value made at runtime (a test fixture included); "
            "unstage with `git restore --staged <file>`, and for a pushed-to-be commit rewrite it "
            "before pushing. Do not silence the scanner: GitHub's own scan would still flag it. "
            "If you believe it is a false positive, stop and ask the user."
        )
        self.verdict.deny(SECRETS, why)

    def check_main_checkout(self, cmd: Command) -> None:
        if not self.enabled(MAIN_CHECKOUT, cmd):
            return
        dirs = run_git(
            cmd.cwd,
            cmd.repo_args,
            "rev-parse",
            "--path-format=absolute",
            "--git-dir",
            "--git-common-dir",
        )
        if not dirs or len(set(dirs.splitlines())) != 1:
            return
        listing = run_git(cmd.cwd, cmd.repo_args, "worktree", "list", "--porcelain") or ""
        entries = [e for e in listing.split("\n\n") if e.startswith("worktree ")]
        paths = [e.split("\n", 1)[0][len("worktree ") :] for e in entries]
        linked = [paths[k] for k in range(1, len(entries)) if "\nprunable" not in entries[k]]
        if linked:
            self.verdict.warnings.append(
                f"phylax: committing in the main checkout of {paths[0]} "
                f"while {len(linked)} linked worktree(s) exist, e.g. {linked[0]}. Sessions sharing "
                "this checkout share one index, so another session's staged work can land in this "
                "commit. Prefer a worktree per session."
            )

    def run(self, groups: list[list[str]], cwd: Path) -> None:
        """Check each subcommand; `groups` keep their redirections for the side text."""
        self.line_groups = groups
        self.start_cwd = cwd
        groups = splice_evals(groups)
        # An element of a variable a repo decision reads, set anywhere on the line (`read
        # 'GH_REPO[1]'`, `((GH_REPO[1]=2))`, `${GH_REPO[1]:=x}`), makes it an array, which
        # bash never exports: it is unknown for the whole line, whatever sets it later.
        self.arrays = {
            m.group(1)
            for g in groups
            for t in g
            if "[" in t
            for m in DECIDING_ELEMENT_RE.finditer(t)
        }
        # `${GIT_DIR:=x}` and `${GIT_DIR=x}` assign where they expand, anywhere on the line.
        self.arrays |= {
            m.group(1)
            for g in groups
            for t in g
            if "${" in t
            for m in DECIDING_DEFAULT_RE.finditer(t)
        }
        unwrapped = [unwrap_wrappers(drop_redirections(g)) for g in groups]
        if option_on(IMPLICIT_REPO):
            self.remote_changes = {
                k: c for k, (argv, _, _) in enumerate(unwrapped) if (c := remote_change(argv))
            }
        # gh by name, or a command word reads_as_gh may read as gh (`$G pr create`).
        runs_gh = any(Path(t).name == "gh" for g in groups for t in g) or any(
            argv[:1] and ("$" in argv[0] or "`" in argv[0]) for argv, _, _ in unwrapped
        )
        self.shape = (
            self.read_shape(groups, unwrapped, cwd)
            if option_on(IMPLICIT_REPO) and runs_gh
            else None
        )
        for k, (argv, _, _) in enumerate(unwrapped):
            name = Path(argv[0]).name if argv else ""
            if name not in {"git", "gh"}:
                self.side_words.update(groups[k])
            for j, tok in enumerate(groups[k]):
                if Path(tok).name in WRITERS:  # also inside `<(printf ...)`
                    self.writer_text += "\n" + "\n".join(groups[k][j + 1 :])
                    break
        env = {**os.environ, "PWD": str(cwd)}
        # Each variable as written before its heredocs are filled in and its files read,
        # for the body check alone (`raw_value`); `env` holds what bash would.
        raw: dict[str, str] = {}
        stack: list[Frame] = []
        dirstack: list[Path] = []
        # The operator before this command in its and-or list ("" for the first), and the
        # names an export after `&&` set in it: bash ran that export only if the commands
        # after it, up to the next `||` or the list's end, run at all.
        cond, chain = "", set()
        # How many `if`, `while`, `until`, `for`, `case`, `select` or `{ }` bodies (a
        # function's too) the command being read sits in: what it sets may never be set.
        depth = 0
        # The folders, besides cwd, the shell may be in: where a cd that may not have run
        # left it. `chain_dirs` holds those of the cds after `&&` in this list, as `chain`.
        alts: set[Path] = set()
        chain_dirs: set[Path] = set()
        # One entry per open `{`: whether it opens a function's body, which may never run.
        braces: list[bool] = []
        # Whether a cd, pushd or popd bash may have skipped ran before: OLDPWD and the stack
        # may then hold a folder other than the one this model holds.
        moved_maybe = False
        # Every folder the shell has been in on this line, for reach_shape.
        self.visited = {cwd}
        for k, (argv, chdirs, wrappers) in enumerate(unwrapped):
            group = groups[k]
            self.at = k
            if group == [SOMEWHERE]:
                alts.add(UNKNOWN_DIR)
                moved_maybe = True
                continue
            if group == [PUSH]:
                stack.append(
                    Frame(
                        cwd=cwd,
                        env=dict(env),
                        raw=dict(raw),
                        child_env=dict(self.child_env),
                        doubtful=set(self.doubtful),
                        cond=cond,
                        chain=chain,
                        depth=depth,
                        alts=set(alts),
                        chain_dirs=chain_dirs,
                        dirstack=list(dirstack),
                        moved_maybe=moved_maybe,
                    )
                )
                cond, chain, chain_dirs = "", set(), set()
                continue
            if group == [POP]:
                if stack:
                    f = stack.pop()
                    cwd, env, raw, cond, chain, depth = (
                        f.cwd,
                        f.env,
                        f.raw,
                        f.cond,
                        f.chain,
                        f.depth,
                    )
                    self.child_env, self.doubtful, alts = f.child_env, f.doubtful, f.alts
                    chain_dirs, dirstack, moved_maybe = f.chain_dirs, f.dirstack, f.moved_maybe
                continue
            if group in ([AND], [OR], [SEP]):
                if group != [AND]:
                    self.doubt(chain)
                    alts |= chain_dirs
                    chain, chain_dirs = set(), set()
                cond = "" if group == [SEP] else group[0]
                continue
            back = groups[k - 3 : k - 1] if groups[k - 1 : k] == [[SEP]] else groups[k - 2 : k]
            fn = (
                group[:1] == ["function"]
                or (k > 1 and back == [[PUSH], [POP]])
                or (k > 1 and groups[k - 1] == [SEP] and groups[k - 2][:1] == ["function"])
            )
            for tok in group[2:] if group[:1] == ["function"] else group:
                if tok == "{":
                    braces.append(fn)
                    depth += fn
                    fn = False
                elif tok == "}":
                    depth -= braces.pop() if braces else 0
                elif not is_lead(tok):
                    break
            depth = compound_depth(group, depth)
            if any(t.startswith("DIRSTACK") for t in group):
                moved_maybe = True  # the stack popd and pushd read is set by hand
            body = group[next((j for j, t in enumerate(group) if t not in RESERVED), len(group)) :]
            words = body[body[0] in DECLARERS :] if body else []
            if words and all(ASSIGNMENT_RE.match(t) for t in words):
                for tok in words:
                    name, _, value = tok.partition("=")
                    # `NAME+=value` appends to what NAME held.
                    held = ""
                    if name.endswith("+"):
                        name = name[:-1]
                        held = raw.get(name, env.get(name, ""))
                    if value == "$" and groups[k + 1 : k + 2] == [[PUSH]]:
                        written = self.substitution(groups, k, cwd, env)
                    else:
                        written = self.resolve(expand(value, {**env, **raw}), cwd, env, k)
                    written = held + written
                    raw[name] = written
                    # bash keeps a name exported when it is assigned again.
                    held_export = (
                        self.child_env[name] is not None
                        if name in self.child_env
                        else name in os.environ
                    )
                    if body[0] != "export" and self.child_env.get(name) is MAYBE_MARKED:
                        self.child_env[name] = UNKNOWN  # exported only if the mark ran
                    elif body[0] == "export" or held_export:
                        self.child_env[name] = written
                    refs = {m.group(1) or m.group(2) for m in VAR_RE.finditer(value)}
                    self.settle(name, cond, chain, bool(refs & self.doubtful) or depth > 0)
                    env[name] = self.fill(written)
                continue
            if not argv:
                continue
            name = Path(argv[0]).name
            if name not in {"git", "gh"}:
                self.note_created(group, argv, cwd)
            run_cwd = cwd
            self.alt_cwds = set(alts)
            for target in chdirs:
                if not cd_target_known(target, env):
                    self.alt_cwds.add(UNKNOWN_DIR)
                run_cwd = resolve_dir(run_cwd, target, env)
                self.alt_cwds = move_alts(self.alt_cwds, target, env)
            dests = clone_dests(argv) if name in ("git", "gh") else []
            if dests is None or any(not cd_target_known(d, env) for d in dests):
                self.clone_dirs.add(UNKNOWN_DIR)
            elif dests:
                for where in {run_cwd, *self.alt_cwds}:
                    git = parse_git(argv, where, env) if name == "git" else None
                    base = git.cwd if git else where  # `git -C DIR clone` from each folder
                    for dest in dests:
                        unknown = where == UNKNOWN_DIR or base == UNKNOWN_DIR
                        self.clone_dirs.add(
                            UNKNOWN_DIR if unknown else resolve_dir(base, dest, env)
                        )
            if name == "unset" or name in DECLARERS:
                # `export NAME` exports a variable set earlier; `export -n NAME` and `unset
                # NAME` take NAME from what this command runs, and unset from the shell too.
                # Any other form (`export A B=x`, `declare -x B=x`) sets a value not followed.
                # An option word (`-n`, `+x`) passes as a name no repo decision reads.
                if any("$" in a or "`" in a for a in argv[1:]):
                    self.doubt({"GH_REPO", ANY_NAME})  # `export $(cat .env)`: names unknown
                opts = [a[1:] for a in argv[1:] if a[:1] == "-" and a != "--"]
                if any("f" in o for o in opts):
                    continue  # `-f`: shell functions, not variables
                if name != "export" and any("n" in o for o in opts):
                    # `declare -n R=GH_REPO`: R names GH_REPO from here, so both are unknown.
                    self.doubt(
                        {w for a in argv[1:] for w in a.split("=", 1) if NAME_WORD_RE.match(w)}
                    )
                    continue
                drop = name == "unset" or any("n" in o for o in opts)
                for a in argv[1:]:
                    if ARRAY_WORD_RE.match(a):  # `unset 'GH_REPO[0]'`: an array from here
                        self.doubt({ARRAY_WORD_RE.match(a).group(1)})
                        continue
                    var, eq, _ = a.partition("=")
                    if eq or name not in ("export", "unset"):
                        self.doubt({var.rstrip("+")})
                        if not eq and any("x" in o for o in opts) and var not in raw:
                            if name in ("declare", "typeset"):  # bash rejects `readonly -x`
                                self.mark(var, cond, depth)  # `declare -x NAME`
                        continue
                    if not drop and var not in raw and name == "export":
                        # `export NAME` on an unset name marks it: a later value reaches gh
                        if var not in os.environ:
                            self.mark(var, cond, depth)
                        continue
                    if not (drop or var in raw):
                        continue
                    self.child_env[var] = None if drop else raw[var]
                    if name == "unset":
                        raw.pop(var, None)
                        env.pop(var, None)
                    self.settle(var, cond, chain, var in self.doubtful or depth > 0)
                continue
            if (
                ("$" in argv[0] or "`" in argv[0]) and "/" not in EXPANSION_RE.sub("", argv[0])
            ) or BRACE_RE.search(argv[0]):
                # A command word a variable or substitution gives (`$C fork`) may be cd,
                # source or export, whatever value it seems to hold here (a loop, a function or
                # a split may change it): the folder and GH_REPO are unknown from here. One
                # with a `/` (`"$VENV/bin/python"`) runs a file, which changes neither.
                alts.add(UNKNOWN_DIR)
                self.doubt({"GH_REPO"})
                self.unnamed = self.unnamed or argv[0]
            if name == "set" and ("allexport" in argv or any(SET_A_RE.match(a) for a in argv[1:])):
                self.doubt({"GH_REPO", ANY_NAME})  # `set -a`: every later value is exported
            unset = set() if plain_activate(argv, cwd, env) else set_names(argv)
            self.doubt(unset)
            if ANY_NAME in unset:
                alts.add(UNKNOWN_DIR)  # a sourced file may cd anywhere
            if name in {"cd", "pushd", "popd"}:
                args = [a for a in argv[1:] if a not in CD_FLAGS]
                args = args[1:] if args[:1] == ["--"] else args
                if len(args) > 1 or (name == "popd" and args):
                    # cd refuses extra words; `pushd -n X`, `popd +N` change the stack: unknown.
                    if name != "cd":
                        alts.add(UNKNOWN_DIR)
                    continue
                old = cwd
                before = {old, *alts}
                # The cd's own `HOME=`, `OLDPWD=` or `CDPATH=` prefix, which it reads.
                cenv = dict(env)
                for w, took in wrappers:
                    if w == "=":
                        var, _, value = took[0].partition("=")
                        cenv[var.rstrip("+")] = expand(value, env, unknown=None)
                if name == "popd" or args[:1] == ["-"] or (name == "pushd" and not args):
                    # OLDPWD and the stack hold where the shell was, which a cd bash may have
                    # skipped leaves unknown.
                    if alts or moved_maybe:
                        alts.add(UNKNOWN_DIR)
                    if name == "popd":
                        cwd = dirstack.pop() if dirstack else cwd
                    elif name == "pushd" and not args:
                        if not dirstack:
                            continue
                        cwd, dirstack[-1] = dirstack[-1], cwd
                    else:
                        cwd = Path(cenv.get("OLDPWD", str(cwd)))
                        if not cd_target_known(str(cwd), cenv) or (
                            "OLDPWD" in self.doubtful or "OLDPWD" in self.arrays
                        ):
                            alts.add(UNKNOWN_DIR)  # `read OLDPWD`, `OLDPWD[0]=X`
                elif name == "pushd" and args[0][:1] in "+-":
                    alts.add(UNKNOWN_DIR)  # `pushd +N` rotates the stack, `-n` keeps the folder
                    continue
                else:
                    target = args[0] if args else "~"
                    _, unknown = shape_cd_target(name, argv, cenv)
                    if unknown:
                        alts.add(UNKNOWN_DIR)
                    moved = resolve_dir(cwd, target, cenv)
                    # A folder not here (CDPATH may find it elsewhere) leaves cwd as a guess
                    # where an unknown cd would name a folder that is not there.
                    cwd = moved if not unknown or moved.is_dir() else cwd
                    alts = move_alts(alts, target, cenv)
                if name == "pushd" and args:
                    dirstack.append(old)
                env["OLDPWD"], env["PWD"] = str(old), str(cwd)
                self.visited.add(cwd)
                # A cd bash may skip leaves the shell where it was, as an export does.
                moved_maybe = moved_maybe or bool(cond) or depth > 0
                if cond == OR or depth > 0:
                    alts |= before
                elif cond == AND:
                    chain_dirs |= before
                alts.discard(cwd)
                continue
            self.stdin_heredoc = stdin_heredoc(group)
            self.stdin_other = stdin_redirect(group)
            self.stdin_redirects = sum(t in {"<", "<<", "<<-", "<<<"} for t in group)
            # Bash reads the last stdin redirect: a heredoc or a `<`/`<<<`, not both.
            if self.stdin_heredoc is not None and self.stdin_other is not None:
                if last_redirect(group, {"<<", "<<-"}) > last_redirect(group, {"<", "<<<"}):
                    self.stdin_other = None
                else:
                    self.stdin_heredoc = None
            # A stdin redirect `stdin_body` cannot follow: `<&3`, `< <(...)`. Only a bare
            # punctuation token counts: a quoted `<draft>` title is a word.
            self.stdin_odd = any(
                t[:1] == "<" and set(t) <= set("<>&|();") and t not in {"<", "<<", "<<-", "<<<"}
                for t in group
            ) or (
                self.stdin_other is not None
                and self.stdin_other[0] == "<"
                and self.stdin_other[1][:1] in {"<", "&", "("}
            )
            self.raw = raw
            # What the words before the command do to its environment, not this shell's.
            self.prefix, self.kept = prefix_env(wrappers)
            if name not in ("git", "gh"):
                self.reread(group, env, chdirs)
                if self.reread_argv:
                    argv, name = self.reread_argv, Path(self.reread_argv[0]).name
            try:
                if name == "git":
                    self.check_git(argv, run_cwd, env)
                elif name == "gh" or (option_on(IMPLICIT_REPO) and self.reads_as_gh(argv, env)):
                    if self.shape is not None:
                        self.reach_shape(self.shape, k, run_cwd, env)
                    self.check_gh(["gh", *argv[1:]], run_cwd, env)
            except Exception as exc:  # one broken check must not skip the next subcommand
                self.errors.append(f"{' '.join(argv)[:80]}: {exc}")
            self.note_written(group, argv, run_cwd, env)
            if name not in {"git", "gh"}:
                self.note_touched(argv, run_cwd, env)
        # A gh word some form on the line may run, never checked as a command (`npx gh pr
        # create`, `$(echo gh) pr create`): its repo cannot be told.
        if option_on(IMPLICIT_REPO) and IMPLICIT_REPO not in self.verdict.guards:
            form = self.unread_gh(groups)
            if form and not self.opted_out_everywhere(self.visited | alts | self.alt_cwds, env):
                self.verdict.deny(
                    IMPLICIT_REPO,
                    f"phylax: this line names gh where this check cannot read the command it "
                    f"runs (with {form}), so it cannot tell which repo gh acts on: write the gh "
                    "command out, naming the repo with `-R OWNER/REPO`.",
                )

    def unread_gh(self, groups: list[list[str]]) -> str:
        """The form that may run a gh word of the line this check never read as a command, ""
        when none: a gh word in the words of a command that runs its own words unread
        ("own"), or, beside a form that may turn any word into a command ("line"), one in
        GROUPS (spliced) or a heredoc body. A gh word whose following words are a command
        check_gh read counts as read; substitutions are read as their own commands."""
        if not GH_WORD_RE.search(self.raw_text):
            return ""
        if self.rough:  # every word may be other than this split reads it
            unread = any(not is_marker(g) and self.unchecked_gh(g) for g in groups)
            return "quoting this check cannot read" if unread else ""
        forms = list(
            unresolved_forms(
                self.line_groups, self.text, self.bodies, self.raw_text, self.start_cwd
            )
        )
        for what, scope, _, words in forms:
            if scope == "own" and self.unchecked_gh(words):
                return what
        line = next((what for what, scope, _, _ in forms if scope == "line"), "")
        if not line:
            return ""
        if any(not is_marker(g) and self.unchecked_gh(drop_redirections(g)) for g in groups):
            return line
        if any(GH_WORD_RE.search(body) for _, body, _ in self.bodies):
            return line
        return ""

    def unchecked_gh(self, words: list[str]) -> bool:
        """Whether WORDS hold a gh word whose following words (within its own word when that
        holds several, else the rest of WORDS) are no gh command check_gh read."""
        read = {argv[1:-1] if argv[-1:] == ("$INPUT",) else argv[1:] for argv in self.gh_checked}
        read |= {argv[1:] for argv in self.gh_checked}
        words = [strip_substitutions(w) for w in words]
        for k, word in enumerate(words):
            if not GH_WORD_RE.search(word):
                continue
            parts = word.split()
            if len(parts) > 1:
                runs = [(parts, j) for j, w in enumerate(parts) if GH_WORD_RE.search(w)]
            else:
                runs = [(words, k)]
            for seq, j in runs:
                if tuple(seq[j + 1 :]) not in read:
                    return True
        return False

    def note_written(
        self, group: list[str], argv: list[str], cwd: Path, env: dict[str, str]
    ) -> None:
        """Record the files this subcommand writes, and the heredoc each holds after it:
        the stdin heredoc of a `cat` or `tee` that writes it whole, else unknown (an
        append, `tee -a`, a `cat` of other files, any other writer)."""
        redirects = [
            (group[j], group[j + 1]) for j in range(len(group) - 1) if group[j] in CREATE_REDIRECTS
        ]
        prog = Path(argv[0]).name if argv else ""
        args = [a for a in argv[1:] if not a.startswith("-") or a == "-"]
        flags = [a for a in argv[1:] if a.startswith("-") and a != "-"]
        writes = [(op, t) for op, t in redirects]
        if prog in {"touch", "tee"}:
            writes += [(">", a) for a in args if a != "-"]
        elif prog in CREATORS and args:
            writes.append((">", args[-1]))  # cp, mv, install: the last name is the target
        whole_cat = prog == "cat" and all(a == "-" for a in args)
        whole_tee = prog == "tee" and not any(
            f in {"-a", "--append"} or (f[1:2] != "-" and "a" in f) for f in flags
        )
        for op, target in writes:
            appends = op in {">>", "&>>"}
            source = self.stdin_heredoc if (whole_cat or whole_tee) and not appends else None
            path = os.path.expanduser(expand(target, env, unknown=None))
            self.written[os.path.normpath(cwd / path)] = source

    def note_touched(self, argv: list[str], cwd: Path, env: dict[str, str]) -> None:
        """A command that may change the files it names (`sed -i`, `ln`, `dd of=`), other
        than a plain reader or a writer `note_written` follows: each of those files'
        text is unknown from here on."""
        prog = Path(argv[0]).name if argv else ""
        short, long = IN_PLACE.get(prog, ("", ""))
        in_place = bool(short) and any(
            a.startswith(long) or (a[:1] == "-" and a[1:2] != "-" and short in a[1:])
            for a in argv[1:]
        )
        if (prog in READERS or prog in IN_PLACE) and not in_place:
            return
        if prog in CREATORS or prog in {"cd", "pushd", "popd"}:
            return
        for arg in argv[1:]:
            if arg.startswith("-") and "=" not in arg:
                continue
            value = (
                arg.partition("=")[2] if "=" in arg and "/" not in arg.partition("=")[0] else arg
            )
            path = os.path.expanduser(expand(value, env, unknown=None))
            self.written[os.path.normpath(cwd / path)] = None

    def note_created(self, group: list[str], argv: list[str], cwd: Path) -> None:
        """Record a COMMITS.md this subcommand creates; a dry run cannot see it yet."""
        targets = [group[j + 1] for j in range(len(group) - 1) if group[j] in CREATE_REDIRECTS]
        if Path(argv[0]).name in CREATORS:
            targets += [a for a in argv[1:] if not a.startswith("-")]
        for target in targets:
            if is_scratch_name(target) and not (cwd / os.path.expanduser(target)).exists():
                self.created_scratch.append(target)

    def check_git(self, argv: list[str], cwd: Path, env: dict[str, str]) -> None:
        cmd = parse_git(argv, cwd, env)
        if cmd is None:
            return
        resolve_alias(cmd)
        if cmd.sub in ADD_SUBCOMMANDS:
            self.pending_adds.append(cmd)
            self.check_add(cmd)
        elif cmd.sub == "push":
            self.check_push_secrets(cmd)
        elif cmd.sub == "commit":
            commit = parse_commit(cmd.args)
            if self.enabled(ATTRIBUTION, cmd):
                self.check_attribution(
                    "this commit message",
                    commit.texts,
                    commit.files,
                    cmd.cwd,
                    "commit",
                    argv,
                    env,
                )
            self.check_commit_scratch(cmd, commit)
            self.check_commit_secrets(cmd, commit)
            self.check_main_checkout(cmd)
        if cmd.sub in REF_MOVERS and option_on(SECRETS):
            top = self.toplevel(cmd)
            if top is not None:
                self.moved_in.add(top)
        self.git_before = True

    def check_gh(self, argv: list[str], cwd: Path, env: dict[str, str]) -> None:
        self.gh_checked.add(tuple(argv))
        self._check_gh(argv, cwd, env)

    def _check_gh(self, argv: list[str], cwd: Path, env: dict[str, str]) -> None:
        words: list[str] = []
        at: list[int] = []  # where each subcommand word sits in argv
        i = 1
        unknown = None  # a word before the subcommand this check cannot know
        while i < len(argv) and len(words) < 2:
            tok = argv[i]
            # Only where the next word decides the subcommand; `--name=$V` stays one option.
            option = tok.startswith("-") and (
                "=" in tok or (len(tok) > 2 and tok[1].isalpha())  # `-R$R` is one option
            )
            if ("$" in tok or "`" in tok) and not option and words in ([], ["pr"], ["issue"]):
                unknown = tok
                break
            # Before the subcommand gh (cobra) takes an option it does not know there as
            # one with a value, `gh pr -b TEXT comment 3`; pflag_options then reads every
            # option in the command as gh does.
            width = cobra_width(tok)
            if width == 0:
                words.append(tok)
                at.append(i)
            i += width or 1
        # gh (cobra) drops the subcommand words and parses the rest, so an option just
        # before one takes the word after it: `gh pr -b review TEXT 1`.
        rest = [a for j, a in enumerate(argv) if j and j not in at]
        if unknown is not None:
            on = [g for g in (BODIES, ATTRIBUTION) if self.enabled(g, Command(cwd), local=False)]
            if on:
                why = (
                    f"phylax: `gh` is given {TAG_RE.sub(')', unknown)} before its subcommand, a "
                    "value this check cannot know, so it cannot tell which subcommand runs or "
                    "what it sends. Write the gh command out in full."
                )
                self.verdict.deny(on[0], why)
            elif option_on(IMPLICIT_REPO) and not (words and words[0] in GH_NO_REPO):
                # Which subcommand runs is unknown, so it is checked as a write.
                # The unknown word sits where the subcommand does, never as an option.
                self.check_gh_target([*words, unknown], argv, [*at, i], cwd, env)
            return
        if option_on(IMPLICIT_REPO) and self.acts_on_resolved_repo(words, argv, at, env):
            self.check_gh_target(words, argv, at, cwd, env)
        writer = len(words) == 2 and words[0] == "pr" and words[1] in GH_PR_WRITERS
        if writer and self.enabled(ATTRIBUTION, Command(cwd), local=False):
            texts, files = parse_gh_pr(rest, tuple(words))
            self.check_attribution(f"`gh pr {words[1]}`", texts, files, cwd, "pr", argv, env)
        kind = GH_BODY_KINDS.get(tuple(words)) if len(words) == 2 else None
        api = bool(words) and words[0] == "api"
        if (kind or api) and self.enabled(BODIES, Command(cwd), local=False):
            if api:
                after = [a for j, a in enumerate(argv) if j and j != at[0]]  # keeps the endpoint
                kind, body = self.api_body(after, cwd, env)
            else:
                body = self.gh_body(rest, cwd, env, tuple(words))
            if kind and body is not None:
                import body_gate

                denies, warnings = body_gate.check(kind, body)
                for why in denies:
                    self.verdict.deny(BODIES, why)
                self.verdict.warnings.extend(warnings)

    def acts_on_resolved_repo(
        self, words: list[str], argv: list[str], at: list[int], env: dict[str, str]
    ) -> bool:
        """Whether this gh command may change something on the repo gh resolves when none is
        named: any subcommand of a group outside GH_NO_REPO except the reads GH_REPO_READS
        lists, and a `gh api` write whose endpoint has an {owner} or {repo} placeholder. Help
        (`--help`, a `-h` that means help there, `gh pr help`, a group alone) only reads."""
        if not words or words[0] in GH_NO_REPO:
            return False
        if len(words) == 2 and words[1] in GH_REPO_READS.get(words[0], ()):
            return False  # a read whatever its options say (a nested one holds only reads)
        key, spec, at = gh_command(words, argv, at)
        if key in gh_table()["groups"]:
            return False  # a group alone prints its help
        path = key.split()
        if path[0] == "api":
            # gh reads its options before the subcommand too (`gh -X DELETE api ...`).
            if not self.api_writes_resolved(
                [w for j, w in enumerate(argv) if j and j not in at], env
            ):
                return False
        elif len(path) < 2:
            return True  # an alias or an extension: any subcommand
        elif path[1] == "help":
            return False
        if spec is not None:  # a command gh lists: its options may make it a read
            options = list(pflag_options(self.gh_args(argv, at, env), gh_values(spec)))
            for flag, value in options:
                if (flag == "--help" or (flag == "-h" and spec["h"])) and pflag_true(value):
                    return False
            if path[0] == "api":
                return True
            if path[0] in ("secret", "variable"):
                # pflag keeps each option's last value.
                org = next((v for f, v in reversed(options) if f in GH_ORG_FLAGS), "")
                user = next((v for f, v in reversed(options) if f in GH_USER_FLAGS), "false")
                if (org and org != "\0") or pflag_true(user):
                    return False
            if path[:2] == ["skill", "publish"] and any(
                f in ("--dry-run", "--fix") and pflag_true(v) for f, v in options
            ):
                return False  # validates, or fixes local files, without publishing
            if path[:2] == ["issue", "develop"] and any(
                f in ("-l", "--list") and pflag_true(v) for f, v in options
            ):
                return False
        # Else a read only when its words name one.
        if len(path) == 3:
            return path[2] not in GH_NESTED_READS
        return path[1] not in GH_REPO_READS.get(path[0], set())

    def api_writes_resolved(self, args: list[str], env: dict[str, str]) -> bool:
        """Whether `gh api ARGS` may write with a value gh fills from the resolved repo: a
        method other than GET (or fields, which make it a POST) and an {owner} or {repo}
        placeholder in the endpoint or in a `-F` value (gh fills those, not `-f` ones). A
        method or endpoint this check cannot know counts as one; a GraphQL call writes unless
        its query is spelled out as a query."""
        known_env = self.known_vars(env)
        words = []
        for a in args:
            word = expand(a, known_env, unknown=None)
            # A word that is an unknown expansion, with no space in it to say it was quoted,
            # may split into any options (`$OPTS` holding `-X POST`).
            unknown = "$" in word or "`" in word
            if unknown and a[:1] in ("$", "`") and not quoted_blank(a):
                return True
            words.append(word)
        endpoint, options = parse_gh_api(words)
        if not endpoint:
            return False
        methods = [v.upper() for n, v in options if n in ("-X", "--method")]
        fields = [(n, v) for n, v in options if n in GH_API_FIELDS]
        writes = methods[-1] not in GH_API_READS if methods else bool(fields)
        if writes and endpoint == "graphql":
            queries = [v.partition("=")[2] for n, v in fields if v.partition("=")[0] == "query"]
            writes = not queries or not all(GH_GRAPHQL_READ_RE.match(q) for q in queries)
        if not writes:
            return False
        # An endpoint that spells its owner and repo out names them, whatever follows.
        if UNKNOWN_PART_RE.search(endpoint) and not NAMED_ENDPOINT_RE.match(endpoint):
            return True
        filled = [v.partition("=")[2] for n, v in fields if n in ("-F", "--field")]
        texts = [endpoint, *(t for t in filled if not t.startswith("@"))]
        return any(GH_API_PLACEHOLDER_RE.search(t) for t in texts)

    def git_env(self, env: dict[str, str]) -> dict[str, str | None] | None:
        """The variables gh's git calls get unlike this hook's own: GIT_* (GIT_DIR, the
        GIT_CONFIG_* family), HOME and XDG_CONFIG_HOME (where git finds its global config) as
        gh's process gets them, None for a removed one; None when one is a value this check
        cannot know."""
        if ANY_NAME in self.doubtful:
            return None  # a sourced file may have set any of them
        known = self.known_vars(env)
        names = {*self.prefix, *self.child_env, *self.doubtful, *self.arrays, *os.environ}
        out: dict[str, str | None] = {}
        for name in names:
            if not (name.startswith("GIT_") or name in GIT_HOME_VARS):
                continue
            value = self.gh_repo_value(name)
            if value is not None:
                value = expand(value, known, unknown=None)
                if "$" in value or "`" in value or "\0" in value:
                    return None
            if value != os.environ.get(name):
                out[name] = value
        return out

    def gh_args(
        self, argv: list[str], at: list[int], env: dict[str, str], stop: bool = True
    ) -> list[str]:
        """ARGV without gh and its command words, as cobra hands the rest to pflag, each word
        as bash hands it to gh (`D=-d; ... "$D" -Rme/tool` is `-d -Rme/tool`). A word this
        check cannot know may be an option that takes the next word (`-fRme/tool` too), so the
        words end there, with "\0" in its place. A word with a space or a newline in it was
        quoted, so it stays one word whatever it holds (a `"$(cat <<'EOF' ...)"` body). With
        STOP false, each such word is a HOLE and the words after it follow."""
        known_env = self.known_vars(env)
        rest = []
        for j, a in enumerate(argv):
            if not j or j in at:
                continue
            quoted = quoted_blank(a)
            if "$" in a or "`" in a:
                a = expand(a, known_env, unknown=None)
            unknown = "$" in a or "`" in a
            if unknown and not quoted:
                if stop:
                    rest.append("\0")
                    break
                var = VAR_WORD_RE.match(argv[j])
                plain = self.shape.plain if self.shape else set()
                rest.append("\0" if var and (var.group(1) or var.group(2)) in plain else HOLE)
                continue
            # An option word with a space in it (`"-R x y"`) names no repo and takes no next
            # word, so it reads as an argument.
            if a.startswith("-") and any(c.isspace() for c in a):
                rest.append("_")
            else:
                rest.append("\0" if unknown else a)
        return rest

    def settle(self, name: str, cond: str, chain: set[str], doubtful: bool) -> None:
        """Record that the command being read set NAME. After `||`, or from a value bash may
        not have set, NAME is unknown from here on; after `&&` it holds while the commands
        after it run only if it ran (`run` keeps CHAIN); else it is known again."""
        if cond == OR or doubtful:
            self.doubt({name})
        elif cond == AND:
            chain.add(name)
        else:
            self.doubtful.discard(name)

    def reads_as_gh(self, argv: list[str], env: dict[str, str]) -> bool:
        """Whether ARGV's command word expands to gh, or is one this check cannot know followed
        by a gh command's words (`$GH pr create`): it is checked as gh."""
        if not argv or ("$" not in argv[0] and "`" not in argv[0]):
            return False
        word = Path(expand(argv[0], self.known_vars(env), unknown=None)).name
        return word == "gh" or bool(
            ("$" in word or "`" in word) and argv[1:2] and argv[1] in gh_table()["groups"]
        )

    def read_shape(self, groups: list[list[str]], unwrapped: list, cwd: Path) -> Shape | None:
        """The line's bodies bash may run any number of times, later or never (a loop, a
        function, a case, an if, a `{ }`), for the gh commands they reach: whether each
        command sits in one, and each change a command makes (the variables it sets, the
        folder its cd names, or an unknown folder: a target with a variable, CDPATH, -P with
        `..`); None for a line with no such body."""
        if not any(
            g[:1] == ["function"]
            or (g == [PUSH] and groups[k + 1 : k + 2] == [[POP]])
            or not SHAPE_WORDS.isdisjoint(g)
            for k, g in enumerate(groups)
        ):
            return None  # no body: what `shaped` below would find
        inside: list[bool] = []
        changes: list[tuple[int, bool, set[str], list[str], bool]] = []
        loops: set[str] = set()
        made: set[str] = set()  # the names of the folders the line creates
        depth = 0
        shaped = False
        env0: dict[str, str] | None = None
        for k, (argv, chdirs, wrappers) in enumerate(unwrapped):
            group = groups[k]
            if group == [PUSH] and groups[k + 1 : k + 2] == [[POP]]:
                shaped = True  # `f()`
            for tok in group[2:] if group[:1] == ["function"] else group:
                if tok in SHAPE_WORDS:
                    shaped = True
                    depth += tok in BODY_OPEN
                    depth -= tok in BODY_CLOSE and depth > 0
                elif not is_lead(tok):
                    break
            shaped = shaped or group[:1] == ["function"]
            inside.append(depth > 0)
            head = group[: group.index("in")] if "in" in group else []
            if head[-2:-1] == ["for"] and all(
                PLAIN_WORD_RE.match(w) for w in group[len(head) + 1 :]
            ):
                loops.add(head[-1])
            name = Path(argv[0]).name if argv else ""
            if name == "mkdir" or argv[:2] in (["git", "clone"], ["gh", "repo"]):
                made |= {Path(a).name for a in argv[1:] if not a.startswith("-")}
            names = set_names(argv)
            if name == "for" and argv[1:2] and argv[1] in loops:
                names.discard(argv[1])  # a plain loop's words: read as one word each in gh
            if names or name in STATE_CHANGERS or any(w == "=" for w, _ in wrappers):
                words = [t for w, took in wrappers if w == "=" for t in took]
                if name in DECLARERS or name == "unset":
                    words += argv[1:]
                names |= {m.group(1) for w in words if (m := NAME_WORD_RE.match(w))}
            targets = list(chdirs)
            unknown = False
            if name in ("cd", "pushd"):
                env0 = env0 or {**os.environ, "PWD": str(cwd)}
                target, unknown = shape_cd_target(name, argv, env0)
                targets += [target] if target else []
            if names or targets or unknown:
                changes.append((k, depth > 0, names, targets, unknown))
        changed = set().union(*(c[2] for c in changes)) if changes else set()
        return Shape(inside, changes, loops - changed, made) if shaped else None

    def reach_shape(self, shape: Shape, k: int, cwd: Path, env: dict[str, str]) -> None:
        """For gh command K: what the bodies may have changed before it ran. In a body, any
        change in the line counts (a loop repeats, a function runs when it is called); else
        those made in a body before it. It doubts those names and adds every folder those cds
        reach from where the shell may be to alt_cwds."""
        counted = [c for c in shape.changes if shape.inside[k] or (c[1] and c[0] < k)]
        if not counted:
            return
        names = set().union(*(c[2] for c in counted))
        targets = list(dict.fromkeys(t for c in counted for t in c[3]))
        unknown = (
            any(c[4] for c in counted)
            or ("-" in targets and "OLDPWD" in names)
            or "DIRSTACK" in names
            or ("HOME" in names and any(t.startswith("~") for t in targets))
            or ("CDPATH" in names and any(not t.startswith(("/", "~", ".")) for t in targets))
        )
        self.doubt(names)
        # A body may have run before any cd the line took, so where the shell was counts too.
        seen = {cwd, *self.alt_cwds, *self.visited}
        todo = [d for d in seen if d != UNKNOWN_DIR]
        while todo and len(seen) <= MAX_SHAPE_DIRS:
            here = todo.pop()
            for target in targets:
                there = resolve_dir(here, target, env) if target != "-" else here
                # A folder the line creates (`mkdir nd; cd nd`) counts before it is there.
                if there not in seen and (there.is_dir() or there.name in shape.made):
                    seen.add(there)
                    todo.append(there)
        if unknown or len(seen) > MAX_SHAPE_DIRS:
            seen.add(UNKNOWN_DIR)
        self.alt_cwds |= seen

    def doubt(self, names: set[str]) -> None:
        """NAMES were set by a command bash may have skipped: every repo decision from here
        reads them as values it cannot know."""
        self.doubtful |= names
        self.child_env.update({n: UNKNOWN for n in names if n in self.child_env})

    def known_vars(self, env: dict[str, str]) -> dict[str, str]:
        """The variables a repo decision may expand: the shell's, less those doubt marks."""
        known = {**env, **self.raw}
        for name in self.doubtful:
            known.pop(name, None)
        return known

    def gh_repo_value(self, name: str) -> str | None:
        """NAME as gh's process would get it: what the words before it set or remove (a
        `NAME=value` prefix, `env -u`), else None when they clear the environment (`env -i`,
        `sudo`) and keep no NAME, else what this command exported, assigned to an exported
        name or unset, else this hook's environment."""
        if name in self.prefix:
            return self.prefix[name]
        if self.kept is not None and name not in self.kept:
            return None
        if name in self.doubtful or name in self.arrays:
            return UNKNOWN
        if name in self.child_env:
            value = self.child_env[name]
            return None if value in (MARKED, MAYBE_MARKED) else value
        return os.environ.get(name)

    def names_repo(
        self, key: str, spec: dict | None, argv: list[str], at: list[int], env: dict[str, str]
    ) -> bool:
        """Whether the gh command KEY names its repo as gh reads one: for a command that takes
        -R, the last -R/--repo value shaped [HOST/]OWNER/NAME or a repo URL, else GH_REPO as
        gh's process gets it (`gh api` reads GH_REPO too); or, as its first argument, an issue
        or PR URL (pr, issue) or the repo of a `gh repo` command that takes no -R. An empty -R
        defers to GH_REPO, as in gh. A command the table lacks names none: whether it reads -R
        or GH_REPO is unknown."""
        if spec is None:
            return False
        words = self.gh_args(argv, at, env, stop=False)
        values = gh_values(spec) | {DANGLING}
        # An unknown word in an option's value place (`-t "$TITLE"`) reads as that value: the
        # tokenizer drops quotes, and quoted is how such a value is written.
        for j in range(1, len(words)):
            if words[j] == HOLE and words[j - 1] in values:
                words[j] = "\0"
        holes = [j for j, w in enumerate(words) if w == HOLE]
        if len(holes) > MAX_HOLES:
            return False
        # Each other unknown word as gh may get it: gone (empty, unquoted) or a word, or ending
        # in an option that takes the next word as its value. The repo must be named either way.
        for fill in itertools.product(([], [DANGLING]), repeat=len(holes)):
            filled = list(words)
            for i in reversed(range(len(holes))):  # from the end, so each index still holds
                filled[holes[i] : holes[i] + 1] = fill[i]
            if not self.names_repo_in(key, spec, list(pflag_options(filled, values)), env):
                return False
        return True

    def names_repo_in(
        self,
        key: str,
        spec: dict,
        options: list[tuple[str | None, str | None]],
        env: dict[str, str],
    ) -> bool:
        """names_repo for one reading of the command's OPTIONS."""
        if key in ("project link", "project unlink"):
            # Its -R also takes a bare NAME under --owner, and -T links a team instead.
            team = next((v for f, v in reversed(options) if f in ("-T", "--team")), None)
            repo = next((v for f, v in reversed(options) if f in GH_GLOBAL_VALUE_FLAGS), None)
            if (team and team != "\0") or (repo and REPO_NAME_RE.match(repo)):
                return True
        if key == "issue develop":
            # --issue-repo is its -R under another name; the last of either counts.
            options = [("-R" if f == "--issue-repo" else f, v) for f, v in options]
        if spec["R"]:
            repo = None
            for flag, value in options:
                if flag in GH_GLOBAL_VALUE_FLAGS:
                    repo = value
            if repo:  # its words are expanded already; gh reads GH_REPO for an empty one
                return bool(GH_REPO_RE.match(repo))
        if (spec["R"] or key == "api") and not (option_on(IMPLICIT_REPO) and self.unresolved):
            value = self.gh_repo_value("GH_REPO")
            if value and GH_REPO_RE.match(expand(value, self.known_vars(env))):
                return True
        path = key.split()
        first = next((v for f, v in options if f is None), "") or ""
        if path[0] in ("pr", "issue") and len(path) == 2 and GH_ITEM_URL_RE.match(first):
            return True
        # gh reads a bare NAME as the signed-in user's repo, not the resolved one.
        repo_arg = path[0] == "repo" and len(path) == 2 and not spec["R"]
        named = GH_REPO_RE.match(first) or GH_ITEM_URL_RE.match(first) or REPO_NAME_RE.match(first)
        return repo_arg and bool(named)

    def r_after_unknown(self, argv: list[str], at: list[int]) -> bool:
        """Whether ARGV gives -R or --repo after a word this check cannot read (`"$PR" -R X`),
        which ends the option read there."""
        words = [w for j, w in enumerate(argv) if j and j not in at]
        k = next((j for j, w in enumerate(words) if "$" in w or "`" in w), None)
        return k is not None and any(
            w in GH_GLOBAL_VALUE_FLAGS or w.startswith("--repo=") for w in words[k + 1 :]
        )

    def reread(self, group: list[str], env: dict[str, str], chdirs: list[str]) -> None:
        """Whether a git or gh after words this check could not read first may be the command
        bash runs: the words before it read once more, each `$` word by its known value split
        as bash splits it or as gone when it may be empty, each brace word expanded, all
        wrappers kept. Sets reread_argv (and prefix and folders) when it is; these readings
        only add checks, never move the shell."""
        self.reread_argv = None
        whole = drop_redirections(group)
        known = self.known_vars(env)

        def read(w: str) -> list[str]:
            """W as bash may make it: a `$` word by its known value split on blanks (gone when
            empty or unknown), an unquoted brace word expanded (a quoted one is a Word)."""
            if "$" in w or "`" in w:
                value = expand(w, known, unknown=None)
                return [] if "$" in value or "`" in value else value.split()
            if BRACE_RE.search(w) and not isinstance(w, Word):
                return brace_expand(w)
            return [w]

        head = 0  # where the words read as written start: at git or gh, or past a word naming it
        for k, w in enumerate(whole):
            if Path(w).name in ("git", "gh"):
                head = k
                break
            if ("$" in w or "`" in w or "{" in w) and any(
                Path(x).name in ("git", "gh") for x in read(w)
            ):
                head = k + 1  # `S='gh pr'; $S create`, `{env,gh} pr create`
                break
        if not head or not any("$" in w or "`" in w or "{" in w for w in whole[:head]):
            return
        words = [x for w in whole[:head] for x in read(w)]
        again, more_dirs, more = unwrap_wrappers(words + whole[head:])
        if not again or Path(again[0]).name not in ("git", "gh"):
            return
        self.reread_argv = again
        self.prefix, self.kept = prefix_env(more)
        if more_dirs != chdirs:
            self.alt_cwds.add(UNKNOWN_DIR)  # a folder the first reading did not see

    @property
    def unresolved(self) -> str:
        """unresolved_form of this line, read once, only when a check needs it."""
        if self._unresolved is None:
            self._unresolved = unresolved_form(
                self.line_groups, self.text, self.bodies, self.raw_text, self.start_cwd
            )
        return self._unresolved

    def unresolved_refusal(self, cmd: str, key: str) -> str:
        """The refusal of a gh write naming no repo on a line holding an unresolved form."""
        if key == "api":
            fix = "spell the repo out in its endpoint (`repos/OWNER/REPO/...`)"
        elif key.split()[0] == "repo":
            fix = "name the repo, as its argument or with `-R OWNER/REPO`"
        else:
            fix = "name the repo with `-R OWNER/REPO`"
        return (
            f"phylax: `{cmd}` names no repo, on a line with {self.unresolved}, which this check "
            f"does not read whole, so it cannot tell which repo gh acts on: {fix}. "
            f"To allow this in this repo, run `git config {repo_key(IMPLICIT_REPO)} false`."
        )

    def opted_out(self, where: Path, env: dict[str, str]) -> bool:
        """Whether the repo whose remotes gh reads in WHERE turned this guard off, read in that
        repo (the GIT_DIR gh's git calls get) with the hook's own git config."""
        git_env = self.git_env(env)
        if not where.is_dir() or git_env is None:
            return False  # a GIT_* value this check cannot know may name any repo
        # Only the repo gh reads: a GIT_CONFIG_* or HOME on the line is no repo's choice.
        repo_env = {k: v for k, v in git_env.items() if k in ("GIT_DIR", "GIT_COMMON_DIR")}
        return not self.enabled(IMPLICIT_REPO, Command(where, repo_env))

    def opted_out_everywhere(self, folders: set[Path], env: dict[str, str]) -> bool:
        """Whether the repo of every folder in FOLDERS turned this guard off; a folder that is
        not there, one this check cannot know among them, never did."""
        return all(self.opted_out(f, env) for f in folders)

    def mark(self, name: str, cond: str, depth: int) -> None:
        """`export NAME` or `declare -x NAME` on an unset NAME: a later value reaches gh, or,
        when bash may have skipped the mark (after `&&` or `||`, in a body), may."""
        self.child_env[name] = MAYBE_MARKED if cond or depth > 0 else MARKED

    def check_gh_target(
        self, words: list[str], argv: list[str], at: list[int], cwd: Path, env: dict[str, str]
    ) -> None:
        """Refuse a gh write that names no repo unless every remote of the clone names one repo
        (implicit_repo): in a fork clone with an `upstream` remote, or with a default set on
        the parent, gh acts on the parent."""
        key, spec, at = gh_command(words, argv, at)
        if self.names_repo(key, spec, argv, at, env):
            return
        # The repo's own opt-out is read in each folder gh may read below.
        if not option_on(IMPLICIT_REPO):
            return
        if self.unresolved:
            if not self.opted_out_everywhere({cwd, *self.alt_cwds}, env):
                self.verdict.deny(
                    IMPLICIT_REPO, self.unresolved_refusal(f"gh {' '.join(words)}", key)
                )
            return
        folder = ""
        cmd = " ".join(words)
        if key == "skill publish":
            # It reads the remotes of the folder it is given, not the current one.
            args = self.gh_args(argv, at, env)
            folders = [v for f, v in pflag_options(args, gh_values(spec)) if f is None]
            folder = folders[0] if folders else ("\0" if args[-1:] == ["\0"] else "")
            if folder == "\0":
                self.verdict.deny(
                    IMPLICIT_REPO,
                    f"phylax: `gh {cmd}` publishes from a folder this check cannot know, so it "
                    "cannot tell which repo it publishes to. Write the folder out.",
                )
                return
        # Each folder the shell may be in: a cd bash may have skipped leaves it where it was.
        rel = os.path.expanduser(folder)
        runs = [cwd, *sorted(self.alt_cwds - {cwd})]
        lost = any(r == UNKNOWN_DIR for r in runs) and not os.path.isabs(rel)
        wheres = [Path(os.path.normpath(r / rel)) for r in runs if r != UNKNOWN_DIR or not lost]
        cloned = UNKNOWN_DIR in self.clone_dirs or any(
            w == d or d in w.parents for w in wheres for d in self.clone_dirs
        )
        if cloned:
            self.verdict.deny(
                IMPLICIT_REPO,
                f"phylax: `gh {cmd}` names no repo and may run in a folder a clone earlier in "
                "the same command makes, whose remotes are not there yet (a clone of a fork "
                "also gets an `upstream` remote). Name the repo with `-R HOST/OWNER/NAME`, or "
                "clone in its own command first.",
            )
            return
        if not lost and all(self.opted_out(w, env) for w in wheres):
            return  # every repo whose remotes gh may read turned the guard off
        # Before or after gh in the text (a loop or function may run gh after it), and not
        # this command's own change (`gh repo fork` alone).
        changed = next((c for k, c in self.remote_changes.items() if k != self.at), "")
        if changed:
            self.verdict.deny(
                IMPLICIT_REPO,
                f"phylax: `gh {cmd}` names no repo, and `{changed}` in the same "
                "command changes the remotes or default repo gh reads, so this check cannot "
                "tell which repo gh acts on. Name the repo with `-R HOST/OWNER/NAME`, or run "
                f"`{changed}` in its own command first.",
            )
            return
        if not cwd.is_dir() and not self.enabled(IMPLICIT_REPO, Command(cwd)):
            return  # a folder that is not there refuses, as every blocking guard does
        git_env = self.git_env(env)
        if git_env is None and ANY_NAME in self.doubtful:
            self.verdict.deny(
                IMPLICIT_REPO,
                f"phylax: `gh {cmd}` names no repo, and a source, eval, alias or trap before it "
                "may set any variable or folder, so this check cannot tell which remotes gh "
                "reads. Name the repo with `-R HOST/OWNER/NAME`.",
            )
            return
        if git_env is None:
            self.verdict.deny(
                IMPLICIT_REPO,
                f"phylax: `gh {cmd}` names no repo, and it runs git with a GIT_*, HOME or "
                "XDG_CONFIG_HOME value this check cannot know, so it cannot tell which remotes "
                f"gh reads. Name the repo with `-R HOST/OWNER/NAME`, or write the value out.",
            )
            return
        # gh's git calls read the repo GIT_DIR names: one not there yet, or one a clone on the
        # line makes, holds remotes this check cannot read now.
        for var in ("GIT_DIR", "GIT_COMMON_DIR"):
            value = git_env.get(var)
            if not value or "$" in value or "`" in value:
                continue
            for w in wheres:
                repo = Path(os.path.normpath(w / os.path.expanduser(value)))
                if not repo.exists() or any(
                    repo == d or d in repo.parents for d in self.clone_dirs
                ):
                    self.verdict.deny(
                        IMPLICIT_REPO,
                        f"phylax: `gh {cmd}` names no repo, and its {var} names {repo}, which "
                        "is not there yet (a clone on the same command may make it), so this "
                        "check cannot read its remotes. Name the repo with `-R HOST/OWNER/NAME`.",
                    )
                    return
        for run_cwd in runs:
            if run_cwd == UNKNOWN_DIR and not os.path.isabs(rel):
                self.verdict.deny(
                    IMPLICIT_REPO,
                    f"phylax: `gh {cmd}` names no repo, and "
                    + (
                        f"`{self.unnamed}`, a command word this check cannot name, or "
                        if self.unnamed
                        else ""
                    )
                    + "a cd, popd or source before it "
                    "may have left the shell in a folder this check cannot know, so it cannot "
                    "tell which remotes gh reads. Name the repo with `-R HOST/OWNER/NAME`, or "
                    "write the cd out to a folder.",
                )
                return
            where = Path(os.path.normpath(run_cwd / rel))
            key_env = (str(where), tuple(sorted(git_env.items())))
            if key_env not in self._implicit:
                self._implicit[key_env] = implicit_repo(where, git_env)
            repo, why, home = self._implicit[key_env]
            if repo is None and self.opted_out(where, env):
                continue  # that repo turned the guard off
            if repo is None:
                if run_cwd != cwd:
                    why = f"a cd before it may not have run, leaving the shell in {where}: {why}"
                break
        else:
            return
        meant = repo_flag(home) if home else "HOST/OWNER/NAME"

        def named(form: str) -> str:
            """FORM naming origin's repo as one choice, or the placeholder with no origin."""
            return f"(origin's: `{form}`)" if home else f"(`{form}`)"

        if spec is None:
            fix = (
                "phylax cannot tell which command this runs (a variable, an alias, an extension "
                "or a gh newer than its table), so it cannot tell whether -R or GH_REPO counts: "
                f"write the gh command out in full, with `-R` and the repo it is for "
                f"{named(f'-R {meant}')}."
            )
        elif key == "skill publish":
            fix = "It reads its repo from that folder's remotes: publish from a clone of one repo."
        elif key == "api":
            prefix = named(f"GH_REPO={meant}")
            fix = f"gh api takes no -R: prefix it with the repo it is for {prefix}."
        elif key.split()[0] == "repo" and not spec["R"]:
            fix = (
                "It takes no -R: name the repo it is for as its argument "
                f"{named(f'gh {cmd} {meant}')}."
            )
        elif not spec["R"]:
            fix = "It takes no -R: run it in a clone whose remotes name that one repo."
        elif self.r_after_unknown(argv, at):
            fix = (
                "Its -R comes after a word this check cannot read, which may be an option "
                f"that takes the next word: put the -R right after `gh {cmd}`."
            )
        else:
            fix = f"Name the repo it is for with -R {named(f'-R {meant}')}."
        self.verdict.deny(
            IMPLICIT_REPO,
            f"phylax: `gh {cmd}` names no repo, and {why}, so which one gh acts on depends on "
            "its remote order, `gh repo set-default` (which some commands ignore) and the "
            f"hosts it is signed in to. {fix} "
            f"To allow this in this repo, run `git config {repo_key(IMPLICIT_REPO)} false`.",
        )

    def substitution(self, groups: list[list[str]], k: int, cwd: Path, env: dict[str, str]) -> str:
        """What an unquoted `NAME=$(...)` assigns, as `resolve` leaves it: the tokenizer
        splits it into the assignment `NAME=$`, then a subshell of one command."""
        inner = groups[k + 2] if len(groups) > k + 2 else []
        if groups[k + 3 : k + 4] != [[POP]]:
            return f"$(command #{k})"  # a pipe or a list: its output cannot be known here
        return self.resolve(f"$({shlex.join(inner)})", cwd, env, k)

    def resolve(self, text: str, cwd: Path, env: dict[str, str], tag: int | None) -> str:
        """TEXT with each `$(cat FILE)` or `$(< FILE)` in it read now, as bash runs it,
        into a sentinel `fill` replaces; a heredoc's `$(cat <<EOF)` stays for `fill`.
        Any other command stays as written: its output cannot be known here (with TAG,
        the assignment's place, so two of them name two files)."""

        def one(m: re.Match[str]) -> str:
            inner = m.group(1)
            try:
                argv = shlex.split(inner)
            except ValueError:
                argv = []
            if SENTINEL_RE.search(inner):
                # Only a bare `cat <<EOF` is its heredoc; anything more in it is unknown.
                rest = [a for a in argv[1:] if not HEREDOC_WORD_RE.fullmatch(a)]
                if argv[:1] == ["cat"] and not rest:
                    return m.group(0)
                inner = SENTINEL_RE.sub("", inner)
                return f"$({inner})" if tag is None else f"$({inner} #{tag})"
            # Only in a body: an assignment keeps such output unknown, as a folder.
            words = next(
                (n for short, n in SHORT_OUTPUT.items() if tuple(argv[: len(short)]) == short), 0
            )
            if words and tag is None:
                self.captured.append(" ".join(["x"] * words))
                return f"\x00R{len(self.captured) - 1}\x00"
            path = None
            if argv[:1] == ["cat"]:
                files = [a for a in argv[1:] if a != "--"]
                if len(files) == 1 and not files[0].startswith("-"):
                    path = files[0]
            elif len(argv) == 2 and argv[0] == "<":
                path = argv[1]
            elif len(argv) == 1 and argv[0].startswith("<") and len(argv[0]) > 1:
                path = argv[0][1:]
            read = self.capture(path, cwd, env) if path else None
            if read is not None:
                return read
            return m.group(0) if tag is None else f"$({inner} #{tag})"

        return SUBST_RE.sub(one, text)

    def capture(self, path: str, cwd: Path, env: dict[str, str]) -> str | None:
        """A sentinel for PATH's text as `cat` reads it now: a heredoc an earlier
        subcommand wrote it from, else the file on disk; None when it cannot be known."""
        path = expand(path, env, unknown=None)
        if "$" in path or "`" in path or "\x00" in path:
            return None
        key = os.path.normpath(cwd / os.path.expanduser(path))
        if key in self.written:
            text = self.written_text(self.written[key])
            if text is None:
                return None
        else:
            text = read_message_file(path, cwd) or ""
        # As bash's `$(...)`, which drops the trailing newlines.
        self.captured.append(text.rstrip("\n"))
        return f"\x00R{len(self.captured) - 1}\x00"

    def fill(self, text: str) -> str:
        """TEXT with each `$(cat <<EOF ...)` and each bare heredoc in it replaced by
        that heredoc's body, as bash substitutes it; no sentinel is left."""
        # Of several heredocs on one command, bash feeds the last.
        last = lambda m: self.heredoc(int(SENTINEL_RE.findall(m.group(1))[-1])) or ""  # noqa: E731
        text = HEREDOC_SUBST_RE.sub(last, text)
        text = SENTINEL_RE.sub(lambda m: self.heredoc(int(m.group(1))) or "", text)
        return READ_RE.sub(lambda m: self.captured[int(m.group(1))], text)

    def written_text(self, index: int | None) -> str | None:
        """The text of a file an earlier subcommand wrote from heredoc INDEX: as written
        when its delimiter was quoted or it holds no `$` or backtick, else unknown, since
        bash expanded it there, with that place's folder and variables."""
        if index is None or index >= len(self.bodies):
            return None
        _, text, quoted = self.bodies[index]
        if quoted:
            return text
        marked = unescape(text, keep=True)
        if "$" in marked or "`" in marked:
            return None
        return marked.replace("\x00D\x00", "$").replace("\x00B\x00", "`")

    def heredoc_text(self, index: int | None, cwd: Path, env: dict[str, str]) -> str | None:
        """Heredoc INDEX as a body gets it: a quoted one's text as written, an unquoted
        one's as bash expands it, under the same rule as a body value."""
        if index is None or index >= len(self.bodies):
            return None
        _, text, quoted = self.bodies[index]
        if quoted:
            return text
        # `\$` and `\`` are literal in an unquoted heredoc, as in double quotes.
        held = self.body_value(unescape(text, keep=True), cwd, env)
        return None if held is None else held.replace("\x00D\x00", "$").replace("\x00B\x00", "`")

    def fill_body(self, text: str, cwd: Path, env: dict[str, str]) -> str:
        """`fill` for a body: an unquoted heredoc's text expanded as bash expands it."""

        def last(m: re.Match[str]) -> str:
            return self.heredoc_text(int(SENTINEL_RE.findall(m.group(1))[-1]), cwd, env) or ""

        text = HEREDOC_SUBST_RE.sub(last, text)
        text = SENTINEL_RE.sub(lambda m: self.heredoc_text(int(m.group(1)), cwd, env) or "", text)
        return READ_RE.sub(lambda m: self.captured[int(m.group(1))], text)

    def heredoc(self, index: int | None) -> str | None:
        if index is not None and index < len(self.bodies):
            return self.bodies[index][1]
        return None

    def own_heredoc(self) -> str | None:
        """The heredoc on the stdin of the gh subcommand being checked."""
        return self.heredoc(self.stdin_heredoc)

    def stdin_body(self, cwd: Path, env: dict[str, str]) -> str | None:
        """What the gh subcommand being checked reads on stdin: its heredoc, a `< FILE`
        or a `<<< WORD` here-string (with its newline gone, as gh trims it); None for
        a pipe, which is not seen."""
        if self.stdin_heredoc is not None:
            return self.heredoc_text(self.stdin_heredoc, cwd, env)
        if self.stdin_odd:
            why = (
                "phylax: this body comes on stdin through a redirect this check cannot follow, "
                "so its length cannot be checked first. Write the body to a file in its own "
                "call, then send it with --body-file."
            )
            self.verdict.deny(BODIES, why)
            return None
        if self.stdin_other is None:
            return None
        kind, word = self.stdin_other
        if kind == "<" and word in STDIN_PATHS:
            if self.stdin_redirects > 1:
                # It reopens the redirect before it, which this check does not track.
                why = (
                    f"phylax: `< {word}` after another stdin redirect reopens it, so the body's "
                    "length cannot be checked first. Give the body one redirect, or a file."
                )
                self.verdict.deny(BODIES, why)
            return None  # the shell's own stdin, passed through: not seen
        if kind == "<":
            return self.body_file(word, cwd, env)
        return self.body_value(word, cwd, env)

    def body_file(self, path: str, cwd: Path, env: dict[str, str]) -> str | None:
        """A body file's text as gh will read it: from the heredoc an earlier subcommand
        wrote it from, refused when it was written here some other way or its name is
        not known here, else from disk."""
        path = expand(path, env, unknown=None)
        if path in STDIN_PATHS:
            return self.stdin_body(cwd, env)
        key = os.path.normpath(cwd / os.path.expanduser(path))
        target = cwd / os.path.expanduser(path)
        if path == "/dev/null":
            return ""
        if not path:
            why = (
                "phylax: the body file has an empty name, or is a process substitution "
                "(`<(...)`), whose text this check cannot read first. Write the body to a file "
                "in its own call."
            )
            self.verdict.deny(BODIES, why)
            return None
        if key not in self.written and ("$" in path or "`" in path):
            why = (
                f"phylax: the body file {TAG_RE.sub(')', path).replace(chr(0), '')} is named "
                "through a value this "
                "check cannot know, so its length cannot be checked first. Name the file directly."
            )
            self.verdict.deny(BODIES, why)
            return None
        if key not in self.written and os.path.exists(target) and not os.path.isfile(target):
            why = (
                f"phylax: the body file {path} is no regular file (a folder, pipe or device), so "
                "its length cannot be checked first. Write the body to a file in its own call."
            )
            self.verdict.deny(BODIES, why)
            return None
        if key in self.written:
            index = self.written[key]
            if index is None:
                why = (
                    f"phylax: this command writes or may change {TAG_RE.sub(')', path)} before it "
                    "sends it as a "
                    "body, so its length cannot be checked first. Write the body file in its "
                    "own call."
                )
                self.verdict.deny(BODIES, why)
                return None
            text = self.written_text(index)
            if text is None:
                why = (
                    f"phylax: {path} was written from an unquoted heredoc holding `$` or a "
                    "backtick, which bash expanded where it was written, so its length cannot "
                    "be checked first. Quote the delimiter (<<'EOF') or write it in its own call."
                )
                self.verdict.deny(BODIES, why)
            return text
        return read_message_file(path, cwd)

    def body_value(self, value: str, cwd: Path, env: dict[str, str]) -> str | None:
        """A body flag's value as GitHub gets it: the heredoc it opened (also through a
        variable set earlier), a `$(cat FILE)`, or the text with the variables known
        here."""
        # Files are read before heredocs are filled in: a heredoc's `$(cat FILE)` is text.
        value = expand(value, {**env, **self.raw}, unknown=None)
        while (resolved := self.resolve(value, cwd, env, None)) != value:
            value = resolved
        unset = UNSET_VAR_RE.search(value)
        if unset:
            why = (
                f"phylax: this body names {unset.group(0)}, which this command does not set "
                "with a plain NAME=value, so its length cannot be checked first. Write the "
                "body to a file in its own call, then send it with --body-file."
            )
            self.verdict.deny(BODIES, why)
            return None
        if "$(" in HEREDOC_SUBST_RE.sub("", value):
            why = (
                "phylax: this body holds the output of a command this check cannot run, so "
                "its length cannot be checked first. Write the body to a file in its own "
                "call, then send it with --body-file."
            )
            self.verdict.deny(BODIES, why)
            return None
        return self.fill_body(value, cwd, env)

    def gh_body(
        self, args: list[str], cwd: Path, env: dict[str, str], words: tuple[str, ...] = ()
    ) -> str | None:
        """The body `gh pr|issue create|edit|comment|review` writes, or None without one,
        its options read as gh's flag parser (pflag) reads them: a long option's value
        after `=` or in the next word; short options grouped in one word (`-rb TEXT`), the
        first that takes a value taking the rest of the word or the next word."""
        body_flags = GH_BODY_TEXT | GH_BODY_FILE
        spec = gh_table()["commands"].get(" ".join(words))
        values = gh_values(spec) | GH_GLOBAL_VALUE_FLAGS | body_flags
        body: str | None = None
        from_file: str | None = None  # `create` sends the file whatever the order
        given = file_given = fill = False
        for flag, value in pflag_options(args, values):
            if flag in body_flags:
                body, given = self.read_body(flag, value, cwd, env), True
                if flag in GH_BODY_FILE and value:
                    from_file, file_given = body, True
            elif flag in GH_FILL:
                fill = True
        if fill and not given and words in {("pr", "create"), ("pr", "new")}:
            why = (
                "phylax: --fill builds this PR body from the commit messages, whose length "
                "this check cannot see first. Pass the body with --body-file instead."
            )
            self.verdict.deny(BODIES, why)
        if file_given and words in {
            ("pr", "create"),
            ("pr", "new"),
            ("issue", "create"),
            ("issue", "new"),
        }:
            return from_file
        return body

    def read_body(self, flag: str, value: str, cwd: Path, env: dict[str, str]) -> str | None:
        """The body a body flag with VALUE gives: text, stdin (`-`) or a file."""
        if flag in GH_BODY_TEXT:
            return self.body_value(value, cwd, env)
        if value == "-":
            return self.stdin_body(cwd, env)
        return self.body_file(value, cwd, env)

    def api_body(
        self, args: list[str], cwd: Path, env: dict[str, str]
    ) -> tuple[str | None, str | None]:
        """The kind and `body` field of a `gh api` write to an issue, PR or comment."""
        endpoint, options = parse_gh_api(args)
        body: str | None = None
        for name, value in options:
            if name in {"-f", "--raw-field", "-F", "--field"}:
                key, _, field = value.partition("=")
                if key == "body":
                    if name in {"-F", "--field"} and field == "@-":
                        body = self.stdin_body(cwd, env)
                    elif name in {"-F", "--field"} and field.startswith("@"):
                        body = self.body_file(field[1:], cwd, env)
                    else:
                        body = self.body_value(field, cwd, env)
            elif name == "--input":
                raw = self.stdin_body(cwd, env) if value == "-" else self.body_file(value, cwd, env)
                try:
                    loaded = json.loads(raw or "null")
                except ValueError:
                    loaded = None
                if isinstance(loaded, dict) and isinstance(loaded.get("body"), str):
                    body = loaded["body"]
        if endpoint is None or body is None:
            return None, None
        path = expand(endpoint, env, unknown=None).split("?")[0]
        for pattern, kind in GH_API_KINDS:
            if pattern.search(path):
                return kind, body
        # A part this check cannot know (`repos/$R/issues/$N/comments`) may be any
        # segments: the body is held to the strictest budget, not skipped.
        if UNKNOWN_PART_RE.search(path) and re.search(r"(?:^|/)(?:issues|pulls)(?:/|$)", path):
            return "comment", body
        return None, None


def check(data: dict, raw: str) -> int:
    """Run the enabled guards on RAW, the command of hook input DATA; print the verdict and
    return the hook's exit code."""
    if not data.get("cwd"):
        # python3 starts in the plugin's folder, so its own cwd says nothing about the repo.
        why = "the hook input names no folder"
        print(f"phylax git guard error: {why}", file=sys.stderr)
        if not blocking_on():
            json.dump(hook_output.warn(unchecked(why), hook_output.from_agy(data)), sys.stdout)
        return failed()
    cwd = Path(data["cwd"])
    stripped, bodies = strip_heredocs(raw)
    tokens = tokenize(stripped)
    rough = None
    guards = Guards(bodies, str(data.get("agent_type") or data.get("agent_id") or ""))
    guards.verdict.agy = hook_output.from_agy(data)
    guards.text, guards.raw_text = stripped, raw
    errored = False
    try:
        if tokens is None:
            # shlex rejected it: scan the whole command for attribution lines, and run
            # the other checks on a rough split.
            if guards.enabled(ATTRIBUTION, Command(cwd)):
                guards.check_attribution("this command", [raw], [], cwd, "", [], {})
            tokens = rough = rough_tokenize(stripped)
            guards._unresolved = "quoting this check cannot read"
            guards.rough = True
        lex = tokenize if rough is None else rough_tokenize
        guards.run(splice_substitutions(stripped, split_subcommands(tokens), lex), cwd)
    except Exception as exc:
        guards.errors.append(str(exc))
    for error in guards.errors:
        print(f"phylax git guard error: {error}", file=sys.stderr)
        errored = True
    if errored and not guards.verdict.denies and not blocking_on():
        # exit 0 drops stderr, so the reason reaches Claude and the mod as a warning.
        guards.verdict.warnings.append(unchecked(guards.errors[0]))
    if guards.verdict.denies:
        try:
            import denial_log

            verdict = guards.verdict
            denial_log.record_denial(data, verdict.guards[0], verdict.reason())
        except Exception:
            pass
    guards.verdict.emit()
    if not errored or guards.verdict.denies:
        return 0
    # A check that failed fails closed while a blocking guard is on: exit 2 is a command hook's
    # blocking error (stderr reaches Claude), and register.ts refuses on any non-zero exit.
    return failed()
