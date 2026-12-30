"""block_piped_gate: which git and gh commands of a line run although a check before them failed,
because a pipe took the check's exit status (`make test | tail -3 && git commit`).

bash gives a pipeline the status of its last command unless `pipefail` is on
(https://www.gnu.org/software/bash/manual/bash.html#Pipelines). hidden() reads the line with
command_shapes.py's lexer, groups it into lists and pipelines, and runs it twice in step, once as
bash does and once with pipes that keep the failure of a check. It follows every way the commands
of the line may end: a git or gh command that only the first run gets to is one that a pipe let
through. git_checks.py refuses a commit, a push or a merge among them.
tests/test_piped_gate.py holds the answers equal to what bash does. hook_skips.py walks the same
parsed line.

Runs on the system python3, so it stays compatible with 3.9 (macOS's).
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Collection, Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from functools import partial
from itertools import product
from pathlib import Path
from typing import NamedTuple

from command_shapes import Lexer, Op, Word, command_start, peel
from git_checks import (
    ASSIGNMENT_RE,
    DECLARERS,
    READERS,
    SEPARATOR_RE,
    gh_words,
    in_place,
    parse_git,
    rough_tokenize,
    wrapper_name,
)
from git_options import time_left

# Seconds one line may take: a real one takes milliseconds.
READ_LIMIT = 10.0
# Only the words of a git command are read here, so the folder it runs in does not matter.
ANYWHERE = Path("/")
# Commands that only show or reshape text, besides git_checks.READERS: one that fails left of a
# pipe is no failed check.
SHOWS = READERS | {
    "sort", "uniq", "sed", "find", "fd", "tree", "nl", "tac", "rev", "column", "comm", "paste",
    "fold", "seq", "yes", "date", "pwd", "env", "printenv", "ps", "df", "du", "id", "whoami",
    "uname", "hostname", "which", "type", "history", "tee", "xxd", "od", "strings", "base64", "yq",
    ":", "cd", "set", "sleep", "export", "bat",
}  # fmt: skip
# The git commands that only read, and for one that also writes, the first words after it that
# read ("" for none; of several options, all must be here). Any other changes something or is a
# check, and so its failure matters: an unknown one too.
GIT_READS: dict[str, Collection[str]] = {
    **dict.fromkeys(
        (
            "", "status", "log", "show", "diff", "diff-tree", "diff-index", "diff-files", "blame",
            "annotate", "grep", "shortlog", "describe", "rev-parse", "rev-list", "name-rev",
            "merge-base", "reflog", "ls-files", "ls-tree", "ls-remote", "cat-file", "for-each-ref",
            "show-ref", "show-branch", "whatchanged", "range-diff", "cherry", "count-objects",
            "check-ignore", "check-attr", "check-mailmap", "archive", "patch-id", "last-modified",
            "stripspace", "var", "version", "help",
        ),
        (),
    ),
    "branch": {
        "", "-a", "-r", "-v", "-vv", "-l", "--all", "--remotes", "--verbose", "--list",
        "--show-current", "--contains", "--no-contains", "--merged", "--no-merged", "--points-at",
        "--sort", "--format",
    },
    "tag": {
        "", "-l", "-n", "--list", "--contains", "--no-contains", "--merged", "--no-merged",
        "--points-at", "--sort", "--format",
    },
    "remote": {"", "-v", "--verbose", "show", "get-url"},
    "stash": {"list", "show"},
    "worktree": {"list"},
    "submodule": {"", "status", "summary"},
    "notes": {"", "list", "show"},
    "bisect": {"log", "view", "visualize"},
    "config": {"get", "list", "-l", "--list", "--get", "--get-all", "--get-regexp"},
    "symbolic-ref": {""},
    "clean": {"-n", "--dry-run"},
    "add": {"-n", "--dry-run"},
}  # fmt: skip
# The options that may stand beside those and say nothing of reading or writing.
_SHOWN = {"--color", "--no-color", "--column", "--no-column", "-i", "--ignore-case", "--omit-empty"}
GIT_BESIDE: dict[str, set[str]] = {
    "branch": _SHOWN | {"--abbrev", "--no-abbrev"},
    "tag": _SHOWN,
    "config": {
        "--global", "--local", "--system", "--worktree", "-f", "--file", "--blob", "--type",
        "--bool", "--int", "--path", "--default", "--show-origin", "--show-scope", "-z", "--null",
        "--name-only", "--includes", "--no-includes",
    },
    "symbolic-ref": {"--short", "-q", "--quiet"},
    "clean": {"-d", "-f", "-x", "-X", "-e", "-q", "--quiet"},
    "add": {"-A", "-u", "-v", "-f", "--all", "--update"},
}  # fmt: skip
# Of all these, the ones whose value may be the next word.
GIT_VALUE = {
    "branch": {"--sort", "--format"},
    "tag": {"--sort", "--format"},
    "config": {"-f", "--file", "--blob", "--type", "--default"},
    "clean": {"-e"},
}
# With one word (`git config user.name`) these read it, with two they write.
GIT_ONE_WORD = {"config", "symbolic-ref"}
REFLOG_WRITES = {"expire", "delete", "drop", "write"}
# With one of these `git diff` and its kin are a check; --check makes one of log and show too.
GIT_DIFF_CHECKS = {"--check", "--exit-code", "--quiet", "--no-index"}
# The gh commands that only read, by their first or their second word; `gh api` reads unless one
# of the options after it sends something.
GH_READS = {
    "", "search", "status", "help", "version", "completion", "list", "ls", "view", "diff", "get",
    "token", "item-list", "field-list",
}  # fmt: skip
GH_API_SENDS = ("-X", "--method", "-f", "--raw-field", "-F", "--field", "--input")
TESTS = {"[", "[[", "test"}
# Of the commands that only show something, those whose status is an answer. The rest are taken to
# succeed, and so are a bare redirection and a few more. How any other command ends is not known.
ANSWERS = {"grep", "egrep", "fgrep", "rg", "ls", "cd", "which", "type", "find", "fd", "jq", "yq"}
LEAVES = {"break", "continue"}
STOPS = {"break", "exit", "return"}
SURE = (SHOWS - ANSWERS - TESTS) | LEAVES | {"", "true", "printf", "shopt"}
FORGETS = {"read", "unset", "mapfile", "readarray"}  # what they set is not known
MAY_END = ANSWERS | TESTS | FORGETS  # a loop on one of these comes to an end
REF_RE = re.compile(r"\$\{?[#!]?(\w+|\?)")
NAME_RE = re.compile(r"[A-Za-z_]\w*")
# The names that arithmetic without spaces gives a value: `n+=1`, `n++`, `++n`, `r[0]=1`.
SETS_RE = re.compile(
    r"\b(\w+)(?:\[[^]]*\])?(?:\+\+|--|(?:[-+*/%&|^]|<<|>>)?=(?!=))|(?:\+\+|--)(\w+)"
)
ELEMENT_RE = re.compile(r"(\w+)\[[^]]*\]\+?=")  # `r[0]=1`, which here adds to `r`
COMMANDS_RE = re.compile(r"[;\n]|[\w}] [\w$/.~]")  # in `((`: what no arithmetic holds
# A test of one variable or status against 0, and the operators that hold for 0 and for a failure.
TEST_RE = re.compile(
    r"(?:(?:\[\[?|test) |\(\()(?:\$\{?)?(\?|\w+)(?:\[\d*\])?\}?"
    r" ?(-\w\w|[=!<>]=?) ?0(?: \]\]?|\)\))?"
)
IF_FINE = {"-eq", "=", "==", "-le", "<=", "-ge", ">="}
IF_FAILED = {"-ne", "!=", "-gt", ">", "-ge", ">="}
HELP = {"--help", "-h"}
PIPES = {"|", "|&"}
ENDS = {";", "\n", "&"}
ARM_ENDS = {")", ";;", ";&"}
CLOSERS = {"then", "do", "done", "fi", "else", "elif", "esac", "}"}


def git_reads(sub: str, args: list[str]) -> bool:
    """Whether `git SUB ARGS` only reads, so its failure stops nothing."""
    if HELP & set(args):
        return True
    checks = GIT_DIFF_CHECKS if sub.startswith("diff") else {"--check"}
    if sub not in GIT_READS or checks & set(args):
        return False
    reads = GIT_READS[sub]
    if not reads:
        return sub != "reflog" or not REFLOG_WRITES & set(args[:1])
    options: list[str] = []
    words = 0
    rest = iter(args)
    for arg in rest:
        if arg == "--":
            words += len([*rest])
        elif arg.startswith("--"):
            options.append(arg.partition("=")[0])
        elif arg.startswith("-"):
            options += [f"-{c}" for c in arg[1:] if c.isalpha()]
        elif arg in reads and not options:
            return True  # a subcommand: what follows is its own
        else:
            words += 1
        if arg in GIT_VALUE.get(sub, ()):
            next(rest, None)
    if not all(o in reads or o in GIT_BESIDE.get(sub, ()) for o in options):
        return False
    if any(o in reads for o in options) or (not words and "" in reads):
        return True
    return sub in GIT_ONE_WORD and words == 1


def gh_reads(words: list[str], argv: list[str]) -> bool:
    """Whether the gh command ARGV, whose subcommand is WORDS, only reads."""
    if words[:1] == ["api"]:
        if "graphql" in argv:
            return not any("mutation" in a for a in argv)
        gets = {"GET", "-XGET", "--method=GET"} & set(argv)
        return bool(gets) or not any(a.startswith(GH_API_SENDS) for a in argv)
    return bool(HELP & set(argv) or (GH_READS & {*(words or [""])} and "--exit-status" not in argv))


def refs(text: str) -> list[str]:
    """The variables that TEXT names, in arithmetic also without a `$`."""
    return [*REF_RE.findall(text), *(NAME_RE.findall(text) if "((" in text else ())]


class Node:
    """What a pipeline is made of: a Simple or a Block."""

    asks: Sequence[str] = ()  # the variables that decide how it ends
    gives: Sequence[tuple[str, str]] = ()  # those it gives a value, each with the text of it


class Simple(Node):
    """One simple command: its words, and the code of the substitutions in them."""

    gate: tuple[str, str] | None = None  # the git or gh subcommand, as written

    def __init__(self, words: list[str], subs: list[Block]) -> None:
        self.subs = subs
        element = ELEMENT_RE.match(words[0]) if words else None
        if element:
            words = [f"{element[1]}+={words[0][element.end() :]}", *words[1:]]
        self.words = words[command_start(words) :]
        self.argv, _, code, _ = peel(list(self.words))
        self.assigns = bool(self.words) and not self.argv and code is None
        first = self.argv[0] if self.argv else ""
        self.name = wrapper_name(first) or first
        text = " ".join(self.words)
        if self.name == "let" or (self.name == ":" and "((" in text):  # `: $((n += 1))`
            text = f"(({','.join(self.argv[1:])}))"
        self.math = text.startswith("((")
        if self.math:
            text = "".join(text.split())
        shows = self.name in SHOWS and not in_place(self.name, self.argv[1:])
        self.may_check = code is not None or bool(first and not self.math and not shows)
        reads = self.math or self.name in TESTS | {"exit", "return"} or first[:1] == "$"
        self.asks = refs(text) if reads else [first]
        self.gives = [(str(k), word) for k, word in enumerate(self.argv[1:], 1)]  # a function's
        if self.math:
            self.gives = [(n, f"${text}") for pair in SETS_RE.findall(text) for n in pair]
        elif self.name in FORGETS:
            self.gives = [(name, self.name) for name in NAME_RE.findall(text)]
        elif self.assigns or self.name in DECLARERS:
            given = [w.partition("=") for w in self.words if "=" in w]
            self.gives = [
                (name[:-1], f"${{{name[:-1]}}}{value}") if name[-1:] == "+" else (name, value)
                for name, _, value in given
            ]
        tool = Path(first).name
        if tool == "git":
            cmd = parse_git(self.argv, ANYWHERE, {})
            sub, args = (cmd.sub, cmd.args) if cmd else ("", [])
            self.may_check = not git_reads(sub, args)
            dry = "--dry-run" in args or (sub == "push" and "-n" in args)
            if self.may_check and not dry:
                self.gate = ("git", sub)
        elif tool == "gh":
            subs_of = gh_words(self.argv)[0]
            self.may_check = not gh_reads(subs_of, self.argv)
            if self.may_check:
                self.gate = ("gh", " ".join(subs_of))

    def pipefail(self) -> bool | None:
        """Whether this command turns pipefail on or off, None when it does neither."""
        if self.name not in {"set", "shopt"} or "pipefail" not in self.argv:
            return None
        flag = self.argv[self.argv.index("pipefail") - 1]
        return "u" not in flag if self.name == "shopt" else flag[:1] == "-"


class Block(Node):
    """The lists in a `(`, a `{`, a loop, an `if` or a `case`, as KIND says. In the last three the
    first list holds the substitutions of the head."""

    patterns: Sequence[list[str]] = ()  # of each arm of a `case`

    def __init__(self, lists: list[List], kind: str, name: str = "") -> None:
        self.lists = lists
        self.kind = kind
        self.subshell = kind == "("
        self.name = name  # of the function this defines, which runs where it is called


class Pipeline:
    def __init__(self, members: list[Node], negated: bool) -> None:
        self.members = members
        self.negated = negated


# An and-or list: each pipeline with the operator before it. A list is these, one after another.
AndOr = list[tuple[str, Pipeline]]
List = list[AndOr]


def alone(node: Node) -> AndOr:
    return [("", Pipeline([node], False))]


def nodes(items: List) -> Iterator[Node]:
    """Each command and block in ITEMS, those in substitutions included, the inner ones first."""
    for node in [n for and_or in items for _, pipeline in and_or for n in pipeline.members]:
        if isinstance(node, Simple):
            yield from nodes([alone(b) for b in node.subs])
        elif isinstance(node, Block):
            for inner in node.lists:
                yield from nodes(inner)
        yield node


def goes_on(loop: Block) -> bool:
    """Whether LOOP may run for ever, as `while true` or `until make a` does: no test or count in
    it brings it to an end."""
    if loop.kind not in {"while", "until"}:
        return False
    cond, body = ([*commands(items)] for items in (loop.lists[1], loop.lists[-1]))
    if any(c.math or c.name in MAY_END for c in cond):
        return False
    counts = any(c.math or c.name in TESTS for c in body)
    return not counts or not any(c.name in STOPS for c in body)


def commands(items: List) -> Iterator[Simple]:
    return (n for n in nodes(items) if isinstance(n, Simple))


class Parser:
    """Group lexed tokens into lists, pipelines and commands."""

    def __init__(self, tokens: Sequence[str]) -> None:
        self.tokens = tokens
        self.i = 0

    def more(self) -> bool:
        return self.i < len(self.tokens)

    def op(self) -> str:
        """The operator here, or ""."""
        if self.more() and isinstance(tok := self.tokens[self.i], Op):
            return str(tok)
        return ""

    def word(self) -> str:
        """The unquoted word here, which may be a keyword, or ""."""
        if self.more() and isinstance(tok := self.tokens[self.i], Word) and not tok.quoted:
            return str(tok)
        return ""

    def skip(self, until: str) -> None:
        """Move to the operator or keyword UNTIL, or to the end."""
        while self.more() and until not in (self.op(), self.word()):
            self.i += 1

    def lines(self) -> None:
        while self.op() == "\n":
            self.i += 1

    def line(self) -> List:
        """All of it, past a closer that closes nothing."""
        out: List = []
        while self.more():
            out += self.read_list()
            self.i += 1
        return out

    def read_list(self) -> List:
        """The list up to what closes it: a `)`, a `;;` or a closing keyword."""
        out: List = []
        while self.more() and self.op() not in ARM_ENDS and self.word() not in CLOSERS:
            if self.op() in ENDS:
                self.i += 1
            else:
                out.append(self.and_or())
        return out

    def and_or(self) -> AndOr:
        out = [("", self.pipeline())]
        while self.op() in {"&&", "||"}:
            join = self.op()
            self.i += 1
            self.lines()
            out.append((join, self.pipeline()))
        return out

    def pipeline(self) -> Pipeline:
        negated = False
        while self.word() in {"!", "time", "-p"}:  # `time -p`
            negated ^= self.word() == "!"
            self.i += 1
        members = [self.command()]
        while self.op() in PIPES:
            self.i += 1
            self.lines()
            members.append(self.command())
        return Pipeline(members, negated)

    def command(self) -> Node:
        word = self.word()
        if self.op() == "(" or word == "{":
            self.i += 1
            return self.arithmetic() or self.close([self.read_list()], word or "(")
        if word in {"if", "while", "until", "for", "select"}:
            start = self.i
            if word in {"for", "select"}:
                self.skip("do")
            lists = self.run_in(start)
            name, _, given = " ".join(self.tokens[start + 1 : self.i]).partition(" ")
            while self.more() and self.word() not in {"fi", "done"}:
                self.i += 1  # `if`, `then`, `do` and the like
                lists.append(self.read_list())
            block = self.close(lists, word)
            block.gives = [(name, given)]  # `for NAME in WORDS`
            return block
        if word == "case":
            return self.case()
        if word == "function":
            self.i += 1
            return self.function()
        return self.simple()

    def close(self, lists: list[List], kind: str) -> Block:
        """The block that the word or `)` here closes."""
        self.i += 1
        self.redirections()
        return Block(lists, kind)

    def redirections(self) -> None:
        while "<" in self.op() or ">" in self.op():
            self.i += 2

    def arithmetic(self) -> Simple | None:
        """The command `((n += 1))` from its second `(`, where that is what stands here: the lexer
        reads two subshells."""
        if self.op() != "(":
            return None
        end, depth = self.i + 1, 1
        while depth and end < len(self.tokens):
            depth += (self.tokens[end] == "(") - (self.tokens[end] == ")")
            end += 1
        inner = self.tokens[self.i + 1 : end - 1]
        if self.tokens[end : end + 1] != [")"] or COMMANDS_RE.search(" ".join(inner)):
            return None
        self.i = end + 1
        self.redirections()
        return Simple([f"(({''.join(inner)}))"], substitutions(inner))

    def run_in(self, start: int) -> list[List]:
        """The substitutions in the tokens from START to here, as lists."""
        return [[alone(b) for b in substitutions(self.tokens[start : self.i])]]

    def case(self) -> Block:
        start = self.i
        self.skip("in")
        lists = self.run_in(start)
        asks = [n for w in self.tokens[start : self.i] for n in REF_RE.findall(w)]
        patterns: list[list[str]] = []
        self.i += 1
        while True:
            while self.op():
                self.i += 1
            if not self.more() or self.word() == "esac":
                block = self.close(lists, "case")
                block.asks, block.patterns = asks, patterns
                return block
            start = self.i
            self.skip(")")
            patterns.append([w for w in self.tokens[start : self.i] if isinstance(w, Word)])
            self.i += 1
            lists.append(self.read_list())

    def function(self) -> Block:
        """`NAME () BODY`, from its name."""
        name = str(self.tokens[self.i]) if self.more() else ""
        self.i += 1
        if self.op() == "(":
            self.i += 2
        self.lines()
        return Block([[alone(self.command())]], "function", name)

    def simple(self) -> Node:
        start = self.i
        words: list[str] = []
        if self.word() == "[[":  # `&&` and `(` in it are the test's own
            self.skip("]]")
            words = [w for w in self.tokens[start : self.i] if isinstance(w, Word)]
        while self.more():
            op = self.op()
            if op == "(":
                empty = self.tokens[self.i + 1 : self.i + 2] == [")"]
                if self.i == start + 1 and empty and not ASSIGNMENT_RE.match(self.tokens[start]):
                    self.i = start
                    return self.function()
                array = self.i
                self.skip(")")  # `x=(a b)`
                words[-1:] = [
                    f"{w}({' '.join(self.tokens[array + 1 : self.i])})" for w in words[-1:]
                ]
            elif "<" in op or ">" in op:
                self.i += 1  # and its target
            elif op:
                break
            else:
                words.append(self.tokens[self.i])
            self.i += 1
        self.i = max(self.i, start + 1)  # a stray operator is stepped over
        return Simple(words, substitutions(self.tokens[start : self.i]))


def substitutions(tokens: Sequence[str]) -> list[Block]:
    """The code of each `$(...)` and backtick string in TOKENS."""
    subs = [s for w in tokens if isinstance(w, Word) for s in w.subs]
    return [
        Block([parse(s.code) if s.tokens is None else Parser(s.tokens).line()], "(") for s in subs
    ]


def parse(text: str) -> List:
    """TEXT, strip_heredocs's output or the code of a backtick string, as a list."""
    lexer = Lexer(text)
    tokens = lexer.tokens()
    if lexer.unclosed:  # read on a rough split, as the other git guards do
        tokens = [Op(t) if SEPARATOR_RE.match(t) else Word(t) for t in rough_tokenize(text)]
    return Parser(tokens).line()


def clock() -> Callable[[], None]:
    """What raises TimeoutError once this line has had its time."""
    limit = time_left(READ_LIMIT)
    end = time.monotonic() + limit

    def tick() -> None:
        if time.monotonic() > end:
            raise TimeoutError(f"the line was not read in {limit:.0f} s; split it")

    return tick


OK, FAIL, BAD = 0, 1, 2  # a status; BAD is the failure of what may be a check


class State(NamedTuple):
    """What the commands still to come can see of those before, in one run of the line."""

    ok: int = OK  # `$?`
    pipe: int = OK  # the worst status in PIPESTATUS
    pipefail: bool = False
    stop: str | None = (
        None  # the `exit`, `return`, `break` or `continue` that ended what is at hand
    )
    # The variables that a test reads and that the two runs do not hold alike: a status, or text.
    saved: frozenset[tuple[str, int | str]] = frozenset()

    def held(self, name: str) -> int | str | None:
        """What `$name` holds, None when that is the same in both runs."""
        if name.startswith("PIPESTATUS"):
            return self.pipe
        return self.ok if name == "?" else dict(self.saved).get(name)

    def value(self, text: str) -> int | str:
        """What the word TEXT holds. When that is not known, it is one word for all that is made
        from variables that hold the same."""
        if text.isdecimal():
            return BAD if int(text) else OK
        if "$" not in text:
            return text
        held = self.held(text.strip("${}"))
        if held is not None:
            return held
        known = [str(v) for v in map(self.held, refs(text)) if v is not None]
        return max(known, key=lambda v: (v != str(OK), v), default=text)  # a failure stays one


@dataclass(frozen=True)
class Pair:
    """The line run twice, in step: LOST as bash runs it, KEPT with pipes that keep the failure of
    a check. None for a run that is not at the command at hand."""

    lost: State | None
    kept: State | None
    check: str = field(default="", compare=False)  # the one whose failure set the two apart

    @property
    def both(self) -> tuple[State | None, State | None]:
        return self.lost, self.kept

    def now(self, lost: State | None, kept: State | None) -> Pair:
        return Pair(lost, kept, self.check)

    def each(self, change: Callable[[State], State]) -> Pair:
        """This pair with CHANGE made to each run that is not over."""
        return self.now(*(change(s) if s and not s.stop else s for s in self.both))

    def resumed(self, stop: str) -> Pair:
        """This pair past the end of what a STOP ends."""
        return self.now(*(s._replace(stop=None) if s and s.stop == stop else s for s in self.both))


Run = Callable[[Pair], "set[Pair]"]


def flat(sets: Iterable[set[Pair]]) -> set[Pair]:
    return set().union(*sets)


def fine(pair: Pair) -> set[Pair]:
    return {pair.each(lambda s: s._replace(ok=OK))}


def step(pair: Pair, a: Run | None, b: Run | None) -> set[Pair]:
    """Let the lost run of PAIR do A and the kept one B: in step when that is the same."""
    lost, kept = pair.both
    a = a if lost and not lost.stop else None
    b = b if kept and not kept.stop else None
    if a is b:
        return a(pair) if a else {pair}
    left = {p.lost for p in a(pair.now(lost, None))} if a else {lost}
    right = {p.kept for p in b(pair.now(None, kept))} if b else {kept}
    return {pair.now(x, y) for x in left for y in right}


class Runs:
    """The line run as a Pair. How a command ends is not known, so a Pair becomes one for each of
    its outcomes, the same in both runs while they are in step."""

    def __init__(self, tick: Callable[[], None], tracked: set[str]) -> None:
        self.tick = tick
        self.tracked = tracked
        self.functions: dict[str, Block] = {}
        self.calls: list[str] = []
        # LEAVES in a loop, but not in a subshell or function there.
        self.stops: Collection[str] = ()
        self.found: dict[tuple[str, str], str] = {}  # gates that only the lost run gets to

    def items(self, items: List, pair: Pair) -> set[Pair]:
        pairs = {pair}
        for and_or in items:
            for join, pipeline in and_or:
                pairs = self.then(join, partial(self.pipeline, pipeline), pairs)
        return pairs

    def then(self, join: str, run: Run, pairs: set[Pair]) -> set[Pair]:
        """RUN after the operator JOIN."""

        def pick(s: State | None) -> Run | None:
            return run if s and (not join or (s.ok == OK) == (join == "&&")) else None

        return flat(step(p, pick(p.lost), pick(p.kept)) for p in pairs)

    def pipeline(self, pipeline: Pipeline, pair: Pair) -> set[Pair]:
        def ends(s: State, status: int) -> State:
            return s._replace(ok=status if not pipeline.negated else OK if status else FAIL)

        if len(pipeline.members) == 1:
            member = pipeline.members[0]
            done = self.node(member, pair)
            if isinstance(member, Block) and member.kind != "(":
                return {p.each(lambda s: ends(s, s.ok)) for p in done}  # PIPESTATUS stays
            return {p.each(lambda s: ends(s._replace(pipe=s.ok), s.ok)) for p in done}
        out = {pair.each(lambda s: s._replace(pipe=OK))}
        for member in pipeline.members:  # each in a subshell
            done = self.node(member, pair)
            out = {p.now(*map(self.after, p.both, end.both)) for p in out for end in done}
        pairs = set()
        for p in out:
            lost, kept = p.both
            lost = lost and ends(lost, lost.pipe if lost.pipefail else lost.ok)
            kept = kept and ends(kept, kept.pipe if kept.pipefail or kept.pipe == BAD else kept.ok)
            check = pair.check
            if pair.lost == pair.kept and lost != kept:
                inner = commands([alone(m) for m in pipeline.members])
                check = " ".join(max(inner, key=lambda c: c.may_check).words)
            pairs.add(Pair(lost, kept, check))
        return pairs

    @staticmethod
    def after(s: State | None, end: State | None) -> State | None:
        """S after a member of its pipeline came to END."""
        return s and end and s._replace(ok=end.ok, pipe=max(s.pipe, end.ok))

    def node(self, node: Node, pair: Pair) -> set[Pair]:
        if isinstance(node, Simple):
            return self.simple(node, pair)
        assert isinstance(node, Block)
        if node.kind == "function":
            self.functions[node.name] = node
            return fine(pair)
        return self.block(node, pair)

    def block(self, block: Block, pair: Pair) -> set[Pair]:
        if block.kind == "(":
            done = self.inside((), partial(self.items, block.lists[0]), pair)
            return {p.now(*map(self.left, pair.both, p.both)) for p in done}
        if block.kind == "{":
            return self.items(block.lists[0], pair)
        run = {"if": self.arms, "case": self.case}.get(block.kind, self.loop)
        return flat(run(block, p) for p in self.items(block.lists[0], pair))

    @staticmethod
    def left(s: State | None, end: State | None) -> State | None:
        """S after a subshell came to END."""
        return s and end and s._replace(ok=end.ok)

    def arms(self, block: Block, pair: Pair, k: int = 1) -> set[Pair]:
        """An `if` from its K-th list on: a condition and its arm, or the `else`."""
        if k >= len(block.lists):
            return fine(pair)
        tested = self.items(block.lists[k], pair)
        if k + 1 == len(block.lists):
            return tested
        arm, other = partial(self.items, block.lists[k + 1]), partial(self.arms, block, k=k + 2)
        return flat(step(p, *(arm if s and s.ok == OK else other for s in p.both)) for p in tested)

    def case(self, block: Block, pair: Pair) -> set[Pair]:
        """An arm of a `case`, or none. `case $rc in 0) ... ;; *)` takes the one for the status."""
        runs: list[Run] = [*(partial(self.items, arm) for arm in block.lists[1:]), fine]
        held = [[s.held(n) for n in block.asks] if s else [] for s in pair.both]

        def taken(status: int) -> list[Run]:
            """The arms that STATUS may take: a failure has another number than 0."""
            found = []
            for run, arm in zip(runs, block.patterns):  # noqa: B905 (3.9; the last run has none)
                if any(p != "0" if status else p in {"0", "*"} for p in arm):
                    found.append(run)
                    if not status or "*" in arm:
                        return found
            return [*found, fine]

        a, b = (taken(v[0]) if len(v) == 1 and isinstance(v[0], int) else runs for v in held)
        if held[0] == held[1]:
            return flat(step(pair, run, run) for run in a)
        return flat(step(pair, x, y) for x, y in product(a, b))

    def loop(self, block: Block, pair: Pair) -> set[Pair]:
        done = self.inside(LEAVES, partial(self.turns, block), self.given(block, pair))
        return {p.resumed("break") for p in done}

    def inside(self, stops: Collection[str], run: Run, pair: Pair) -> set[Pair]:
        """RUN where STOPS are what leaves a loop."""
        outer, self.stops = self.stops, stops
        done = run(pair)
        self.stops = outer
        return done

    def turns(self, block: Block, start: Pair) -> set[Pair]:
        """The ends of a loop at the top of a turn. A run that has left it holds a `break`."""
        waits = block.kind in {"while", "until"}

        def tested(s: State | None, ok: int) -> State | None:
            """S after the condition; a loop ends with the status of its body, OK."""
            if not s or s.stop or (s.ok == OK) == (block.kind == "while"):
                return s
            return s._replace(stop="break", ok=ok)

        out: set[Pair] = set()
        met: set[Pair] = set()
        todo = [(start, [OK, OK])]  # with the status that the loop ends with there
        while todo:
            pair, oks = todo.pop()
            pairs = {pair}
            if waits:
                pairs = {p.now(*map(tested, p.both, oks)) for p in self.items(block.lists[1], pair)}
            pairs = flat(self.items(block.lists[-1], p) for p in pairs)
            pairs = {p.resumed("continue") for p in pairs}
            if not waits:  # its words may have run out
                pairs |= {p.each(lambda s: s._replace(stop="break")) for p in pairs}
            for p in pairs - met:
                live = [s for s in p.both if s and not s.stop]
                if not live:
                    out.add(p)
                    continue
                if goes_on(block) and len(live) == 1:
                    out.add(p.now(*(None if s in live else s for s in p.both)))
                met.add(p)
                todo.append((p, [s.ok if s else OK for s in p.both]))
        return out

    def simple(self, simple: Simple, pair: Pair) -> set[Pair]:
        self.tick()
        pairs = {pair}
        for sub in simple.subs:
            pairs = flat(self.block(sub, p) for p in pairs)
        return flat(self.command(simple, p) for p in pairs)

    def command(self, simple: Simple, pair: Pair) -> set[Pair]:
        """Run SIMPLE, whose substitutions have run."""
        if simple.name in self.functions and simple.name not in self.calls:
            self.calls.append(simple.name)
            body = partial(self.items, self.functions[simple.name].lists[0])
            own = dict(simple.gives)
            called = self.given(simple, pair).each(
                lambda s: s._replace(
                    saved=s.saved - {a for a in self.arguments(s) if a[0] not in own}
                )
            )
            done = self.inside((), body, called)
            self.calls.pop()
            return {p.now(*map(self.back, pair.both, p.resumed("return").both)) for p in done}
        if simple.gate and pair.lost and not pair.kept:
            self.found.setdefault(simple.gate, pair.check)
        failed = BAD if simple.may_check else FAIL

        def ran(s: State | None) -> list[tuple[State | None, object]]:
            """Each end of SIMPLE in a run, with what decides which."""
            if not s:
                return [(None, None)]
            after, status = self.outcome(simple, s)
            if status is not None:
                return [(after._replace(ok=status and failed), None)]
            why = [s.held(name) for name in simple.asks]
            return [(after._replace(ok=OK), (OK, why)), (after._replace(ok=failed), (FAIL, why))]

        # An outcome that is not known is the same in both runs, unless what they ask differs.
        lost, kept = map(ran, pair.both)
        same = [(x, y) for (x, a), (y, b) in product(lost, kept) if a == b]
        ends = same or [(x, y) for (x, _), (y, _) in product(lost, kept)]
        return {pair.now(*self.apart(x, y)) for x, y in ends}

    @staticmethod
    def apart(lost: State | None, kept: State | None) -> tuple[State | None, State | None]:
        """Both runs without what they hold alike: a test of it ends alike in both."""
        if not lost or not kept:
            return lost, kept
        same = lost.saved & kept.saved
        return lost._replace(saved=lost.saved - same), kept._replace(saved=kept.saved - same)

    def outcome(self, simple: Simple, s: State) -> tuple[State, int | None]:
        """S after SIMPLE, and its status, None when that is not known."""
        name = simple.name
        if simple.assigns:
            return self.save(simple, s), s.ok if simple.subs else OK
        if name in DECLARERS:
            return self.save(simple, s), OK
        if simple.math or name in FORGETS:
            s = self.save(simple, s)
        turns = simple.pipefail()
        if turns is not None:
            return s._replace(pipefail=turns), OK
        if name in self.stops:
            return s._replace(stop=name), OK
        if name == "return" and not self.calls:
            return s, FAIL
        if name in {"exit", "return"}:
            value = s.value(simple.argv[1]) if simple.argv[1:] else s.ok
            return s._replace(stop=name), value if isinstance(value, int) else None
        if name == "false":
            return s, FAIL
        if name in SURE and not simple.may_check:  # `sed -i` and the like may fail
            return s, OK
        test = TEST_RE.fullmatch(" ".join(simple.words))
        value = s.held(test[1]) if test else None
        if not test or not isinstance(value, int):
            return s, None
        return s, OK if test[2] in (IF_FAILED if value else IF_FINE) else FAIL

    def save(self, node: Node, s: State) -> State:
        """S with what NODE gives the variables that a test reads."""
        given = {name: s.value(text) for name, text in node.gives if name in self.tracked}
        return s._replace(saved=frozenset({**dict(s.saved), **given}.items()))

    def given(self, node: Node, pair: Pair) -> Pair:
        return pair.now(*self.apart(*pair.each(lambda s: self.save(node, s)).both))

    @staticmethod
    def arguments(s: State) -> frozenset[tuple[str, int | str]]:
        """What `$1` and its kin hold."""
        return frozenset(item for item in s.saved if item[0].isdigit())

    def back(self, s: State | None, end: State | None) -> State | None:
        """END, of a function that S called, with the arguments S has."""
        return s and end and end._replace(saved=end.saved - self.arguments(end) | self.arguments(s))


def read_by_tests(items: List) -> set[str]:
    """The variables that a test, an `exit` or a `case` reads, and those their values are from."""
    sources: dict[str, list[str]] = {}
    for node in nodes(items):
        for name, text in node.gives:
            sources.setdefault(name, []).extend(refs(text))
    todo = [name for node in nodes(items) for name in node.asks]
    found: set[str] = set()
    while todo:
        name = todo.pop()
        if name not in found:
            found.add(name)
            todo += sources.get(name, ())
    return found


def hidden(text: str) -> dict[tuple[str, str], str]:
    """Each git and gh command of TEXT (strip_heredocs's output) that runs although a check left
    of a pipe failed, as ("git", its subcommand) or ("gh", its words), and that check."""
    whole = parse(text)
    if not any(c.gate for c in commands(whole)):
        return {}
    runs = Runs(clock(), read_by_tests(whole))
    runs.items(whole, Pair(State(), State()))
    return runs.found
