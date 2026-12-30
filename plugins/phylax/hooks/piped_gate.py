"""block_piped_gate: which git and gh commands of a line run although a check before them failed,
because a pipe took the check's exit status (`make test | tail -3 && git commit`).

bash gives a pipeline the status of its last command unless `pipefail` is on
(https://www.gnu.org/software/bash/manual/bash.html#Pipelines). hidden() reads the line with
command_shapes.py's lexer, groups it into lists and pipelines, and for each command that may be a
check asks: with this one failing and the rest succeeding, which git and gh commands run that would
not run if the pipe kept its status? git_checks.py refuses a commit, a push or a merge among them.
tests/test_piped_gate.py holds the answers equal to what bash does. hook_skips.py walks the same
parsed line.

Runs on the system python3, so it stays compatible with 3.9 (macOS's).
"""

from __future__ import annotations

import copy
import time
from collections.abc import Callable, Collection, Iterator, Sequence
from pathlib import Path

from command_shapes import Lexer, Op, Word, command_start, peel
from git_checks import (
    ASSIGNMENT_RE,
    DECLARERS,
    READERS,
    SEPARATOR_RE,
    VAR_RE,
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
            "merge-base", "ls-files", "ls-tree", "ls-remote", "cat-file", "for-each-ref",
            "show-ref", "show-branch", "whatchanged", "range-diff", "cherry", "count-objects",
            "check-ignore", "check-attr", "var", "version", "help",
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
    "reflog": {"", "show", "list", "exists", "HEAD"},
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
    "reflog": {"-n", "--max-count", "--date", "--all", "--oneline", "--format", "--pretty"},
    "clean": {"-d", "-f", "-x", "-X", "-e"},
    "add": {"-A", "-u", "-v", "-f", "--all", "--update"},
}  # fmt: skip
# Of all these, the ones whose value may be the next word.
GIT_VALUE = {
    "branch": {"--sort", "--format"},
    "tag": {"--sort", "--format"},
    "config": {"-f", "--file", "--blob", "--type", "--default"},
    "clean": {"-e"},
    "reflog": {"-n", "--max-count", "--date", "--format"},
}
# With one word (`git config user.name`) these read it, with two they write.
GIT_ONE_WORD = {"config", "symbolic-ref"}
# With one of these `git diff` and its kin are a check; --check makes one of log and show too.
GIT_DIFF_CHECKS = {"--check", "--exit-code", "--quiet", "--no-index"}
# The gh commands that only read, by their first or their second word; `gh api` reads unless one
# of the options after it sends something.
GH_READS = {
    "", "search", "status", "help", "version", "completion", "list", "ls", "view", "diff", "get",
    "token", "item-list", "field-list",
}  # fmt: skip
GH_API_SENDS = ("-X", "--method", "-f", "--raw-field", "-F", "--field", "--input")
STOPS = {"exit", "return"}
TESTS = {"[", "[[", "test", "(("} | STOPS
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
        return True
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
        if "graphql" in words:
            return not any("mutation" in a for a in argv)
        gets = {"GET", "-XGET", "--method=GET"} & set(argv)
        return bool(gets) or not any(a.startswith(GH_API_SENDS) for a in argv)
    return bool(HELP & set(argv) or (GH_READS & {*(words or [""])} and "--exit-status" not in argv))


class Node:
    """What a pipeline is made of: a Simple or a Block."""


class Simple(Node):
    """One simple command: its words, and the code of the substitutions in them."""

    piped = False  # left of a pipe, at any depth
    called = False  # in a function, so it runs where that is called
    gate: tuple[str, str] | None = None  # the git or gh subcommand, as written

    def __init__(self, words: list[str], subs: list[Block]) -> None:
        self.subs = subs
        self.words = words[command_start(words) :]
        self.argv, _, code, _ = peel(list(self.words))
        self.assigns = bool(self.words) and not self.argv and code is None
        first = self.argv[0] if self.argv else ""
        self.name = wrapper_name(first) or first
        self.may_check = code is not None or (
            bool(first) and (self.name not in SHOWS or in_place(self.name, self.argv[1:]))
        )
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

    def reads(self, saved: dict[str, bool], pipe: bool, last: bool) -> bool | None:
        """The verdict of a test of `PIPESTATUS` (PIPE: whether a member failed), of `$?` (LAST:
        whether the pipeline did) or of a variable that SAVED one; None for any other command,
        one that only prints it included."""
        bare = self.name.strip("${}")  # the first word in `(( rc == 0 ))`
        if self.name not in TESTS and not (
            bare == "?" or bare in saved or bare.startswith("PIPESTATUS")
        ):
            return None
        text = " ".join(self.words)
        failed = [
            saved[n] for m in VAR_RE.findall(f"${bare} {text}") if (n := m[0] or m[1]) in saved
        ]
        failed += [pipe] if "PIPESTATUS" in text else [last] if "$?" in text else []
        if not failed:
            return None
        return failed[0] == any(w in {"-ne", "!=", "-gt"} for w in self.words)

    def pipefail(self) -> bool | None:
        """Whether this command turns pipefail on or off, None when it does neither."""
        if self.name not in {"set", "shopt"} or "pipefail" not in self.argv:
            return None
        flag = self.argv[self.argv.index("pipefail") - 1]
        return "u" not in flag if self.name == "shopt" else flag[:1] == "-"


class Block(Node):
    """A `( )` (SUBSHELL), a `{ }` or a loop, `if` or `case`: the lists in it, run in order."""

    def __init__(self, lists: list[List], subshell: bool = False, name: str = "") -> None:
        self.lists = lists
        self.subshell = subshell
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


def commands(items: List) -> Iterator[Simple]:
    """Each simple command in ITEMS, those in substitutions included."""
    nodes = [n for and_or in items for _, pipeline in and_or for n in pipeline.members]
    for node in nodes:
        if isinstance(node, Simple):
            yield from commands([alone(b) for b in node.subs])
            yield node
        elif isinstance(node, Block):
            for inner in node.lists:
                yield from commands(inner)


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
            for simple in commands([alone(members[-1])]):
                simple.piped = True
            self.i += 1
            self.lines()
            members.append(self.command())
        return Pipeline(members, negated)

    def command(self) -> Node:
        word = self.word()
        if self.op() == "(" or word == "{":
            self.i += 1
            return self.close([self.read_list()], subshell=word != "{")
        if word in {"if", "while", "until", "for", "select"}:
            start = self.i
            if word in {"for", "select"}:
                self.skip("do")
            lists = self.run_in(start)
            while self.more() and self.word() not in {"fi", "done"}:
                self.i += 1  # `if`, `then`, `do` and the like
                lists.append(self.read_list())
            return self.close(lists)
        if word == "case":
            return self.case()
        if word == "function":
            self.i += 1
            return self.function()
        return self.simple()

    def close(self, lists: list[List], subshell: bool = False) -> Block:
        """Step over the closing word or `)` and the redirections after it."""
        self.i += 1
        while "<" in self.op() or ">" in self.op():
            self.i += 2
        return Block(lists, subshell)

    def run_in(self, start: int) -> list[List]:
        """The substitutions in the tokens from START to here, as lists."""
        return [[alone(b) for b in substitutions(self.tokens[start : self.i])]]

    def case(self) -> Block:
        start = self.i
        self.skip("in")
        lists = self.run_in(start)
        self.i += 1
        while True:
            while self.op():
                self.i += 1
            if not self.more() or self.word() == "esac":
                return self.close(lists)
            self.skip(")")  # the pattern
            self.i += 1
            lists.append(self.read_list())

    def function(self) -> Block:
        """`NAME () BODY`, from its name."""
        name = self.word()
        self.i += 1
        if self.op() == "(":
            self.i += 2
        self.lines()
        body = [alone(self.command())]
        for simple in commands(body):
            simple.called = True
        return Block([body], name=name)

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
                self.skip(")")  # an array, `x=(a b)`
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
        Block([parse(s.code) if s.tokens is None else Parser(s.tokens).line()], subshell=True)
        for s in subs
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


class World:
    """One run of the line in which FAILS exits 1 and any other command 0. KEPT: each pipe keeps
    the status of a failed member, as under pipefail."""

    fails: Simple | None = None
    kept = False
    pipefail = False
    member_failed = False  # in the pipeline before, what PIPESTATUS tells
    last_failed = False  # and what `$?` tells
    failed = False  # whether FAILS ran
    stopped = ""  # the `exit` or `return` that ended the line, subshell or function at hand
    # Whether the command at hand surely runs, and whether the and-or list at hand has met FAILS or
    # a test that reads() can judge. Any other command is only taken to succeed, so an `exit` that
    # hangs on one (`[ -z "$1" ] && exit 1`), or in an arm of an `if` or `case`, ends nothing.
    sure = True
    known = False
    ran: set[tuple[tuple[str, str], Simple]]  # the gates run after it, in a world of when()'s

    def __init__(self, tick: Callable[[], None]) -> None:
        self.tick = tick
        self.functions: dict[str, Block] = {}
        self.calls: list[str] = []
        self.saved: dict[str, bool] = {}  # variables that hold such a status

    def when(self, fails: Simple, kept: bool) -> World:
        """This world so far, with FAILS failing from here on."""
        new = copy.copy(self)
        new.fails, new.kept, new.ran = fails, kept, set()
        new.functions, new.saved = dict(self.functions), dict(self.saved)
        return new

    def state(self) -> tuple[object, ...]:
        """What the commands still to come can see of those before."""
        status = (self.pipefail, self.member_failed, self.last_failed, self.stopped)
        return *status, self.functions, self.saved

    def run_list(self, items: List, arm: bool = False) -> bool:
        """Run a list; whether its last command succeeded. ARM: it may not run at all."""
        ok = True
        outer = self.sure
        sure = outer and not arm
        for and_or in items:
            before, self.known = self.known, False
            for join, pipeline in and_or:
                if not self.stopped and (not join or ok == (join == "&&")):
                    self.sure = self.known if join else sure
                    ok = self.pipeline(pipeline)
            self.known |= before
        self.sure = outer
        return ok

    def pipeline(self, pipeline: Pipeline) -> bool:
        on = self.pipefail
        oks = []
        for member in pipeline.members:
            oks.append(self.node(member))
            if len(pipeline.members) > 1:
                self.pipefail, self.stopped = on, ""  # each member runs in a subshell
        self.member_failed = not all(oks)
        ok = all(oks) if on or self.kept else oks[-1]
        self.last_failed = ok == pipeline.negated
        return not self.last_failed

    def node(self, node: Node) -> bool:
        if isinstance(node, Simple):
            return self.simple(node)
        assert isinstance(node, Block)
        if node.name:
            self.functions[node.name] = node
            return True
        return self.block(node)

    def block(self, block: Block) -> bool:
        on = self.pipefail
        arms = len(block.lists) > 1  # of an `if` or `case`, or the body of a loop
        oks, stops = [], [""]
        for items in block.lists:
            oks.append(self.run_list(items, arms))
            stops.append(self.stopped)
            self.stopped = ""
        if block.subshell:
            self.pipefail = on
        else:
            self.stopped = max(stops)
        return all(oks)

    def save(self, words: list[str]) -> None:
        """Run the assignments in WORDS."""
        for word in words:
            name, eq, value = word.partition("=")
            if eq:
                self.saved.pop(name, None)
            if "PIPESTATUS" in value:
                self.saved[name] = self.member_failed
            elif "$?" in value:
                self.saved[name] = self.last_failed

    def stop(self, simple: Simple) -> bool:
        """Run an `exit` or `return` that names no status of a pipe."""
        if not self.sure or (simple.name == "return" and not self.calls):
            return True
        self.stopped = simple.name
        return simple.argv[1:] == ["0"]

    def simple(self, simple: Simple) -> bool:
        self.tick()
        inner = [self.block(b) for b in simple.subs]
        if simple is self.fails:
            self.failed = self.known = True
            return False
        if simple.assigns:
            self.save(simple.words)
            return all(inner[-1:])  # `x=$(...)` has the status of its last substitution
        if simple.name in DECLARERS:
            self.save(simple.argv[1:])
        turns = simple.pipefail()
        if turns is not None:
            self.pipefail = turns
        verdict = simple.reads(self.saved, self.member_failed, self.last_failed)
        if simple.name in STOPS:
            stopped = self.stop(simple)
            return stopped if verdict is None else verdict
        if verdict is not None:
            self.known = True
            return verdict
        if simple.name in self.functions and simple.name not in self.calls:
            self.calls.append(simple.name)
            ok = self.block(self.functions[simple.name])
            self.calls.pop()
            self.stopped = self.stopped.replace("return", "")
            return ok
        if simple.gate and self.failed:
            self.ran.add((simple.gate, simple))
        return simple.name != "false"


def hidden(text: str) -> dict[tuple[str, str], str]:
    """Each git and gh command of TEXT (strip_heredocs's output) that runs although a check left
    of a pipe failed, as ("git", its subcommand) or ("gh", its words), and that check."""
    whole = parse(text)
    gates = {s.gate for s in commands(whole) if s.gate}
    found: dict[tuple[str, str], str] = {}
    before = World(clock())  # the line up to the item at hand, with nothing failing
    for k, item in enumerate(whole):
        for check in commands([item]):
            if len(found) == len(gates):
                return found
            if not (check.piped and check.may_check):
                continue
            lost, kept = (before.when(check, keeps) for keeps in (False, True))
            for later in whole[k:]:
                lost.run_list([later])
                kept.run_list([later])
                # Alike from here on, unless a function runs the check again.
                if lost.state() == kept.state() and not check.called:
                    break
            for gate, _ in lost.ran - kept.ran:
                found.setdefault(gate, " ".join(check.words))
        before.run_list([item])
    return found
