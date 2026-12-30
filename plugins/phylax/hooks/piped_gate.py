"""block_piped_gate: which git and gh commands of a line run although a check before them failed,
because a pipe took the check's exit status (`make test | tail -3 && git commit`).

bash gives a pipeline the status of its last command unless `pipefail` is on
(https://www.gnu.org/software/bash/manual/bash.html#Pipelines). hidden() reads the line with
command_shapes.py's lexer, groups it into lists and pipelines, and for each command that may be a
check asks: with this one failing and the rest succeeding, which git and gh commands run that would
not run if the pipe kept its status? git_checks.py refuses a commit, a push or a merge among them.
tests/test_piped_gate.py holds the answers equal to what bash does.

Runs on the system python3, so it stays compatible with 3.9 (macOS's).
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

from command_shapes import Lexer, Op, Sub, command_start, peel, split_redirects
from git_checks import (
    READERS,
    SEPARATOR_RE,
    VAR_RE,
    gh_words,
    parse_git,
    rough_tokenize,
    wrapper_name,
)

# Commands that only show or reshape text, besides git_checks.READERS: one that fails left of a
# pipe is no failed check.
SHOWS = READERS | {
    "sort", "uniq", "sed", "find", "fd", "tree", "nl", "tac", "rev", "column", "comm", "paste",
    "fold", "seq", "yes", "date", "pwd", "env", "printenv", "ps", "df", "du", "id", "whoami",
    "uname", "hostname", "which", "type", "history", "tee", "xxd", "od", "strings", "base64", "yq",
    ":", "cd", "set", "sleep", "export", "bat",
}  # fmt: skip
# git commands that write or check; any other only shows (`git log | head`).
GIT_ACTS = {
    "commit", "push", "pull", "merge", "rebase", "am", "cherry-pick", "revert", "apply", "fsck",
    "verify-commit", "verify-tag", "bisect",
}  # fmt: skip
GIT_DIFF_CHECKS = {"--check", "--exit-code", "--quiet"}
# gh commands whose exit status is a verdict; any other only shows.
GH_CHECKS = {("pr", "checks"), ("run", "watch"), ("pr", "merge")}
TESTS = {"[", "[[", "test", "((", "exit", "return"}
NO_WRITE = {"--dry-run", "--help", "-h"}
PIPES = {"|", "|&"}
ENDS = {";", "\n", "&"}
CLOSERS = {"then", "do", "done", "fi", "else", "elif", "esac", "}"}


class Node:
    """What a pipeline is made of: a Simple or a Block."""


class Simple(Node):
    """One simple command: its words, and the code of the substitutions in them."""

    def __init__(self, words: list[str], subs: list[Block]) -> None:
        self.subs = subs
        self.piped = False  # left of a pipe, at any depth
        self.words = words[command_start(words) :]
        self.argv, _, code, _ = peel(list(self.words))
        self.assigns = bool(self.words) and not self.argv and code is None
        name = wrapper_name(self.argv[0]) if self.argv else ""
        self.name = name or (self.argv[0] if self.argv else "")
        self.gate: tuple[str, str] | None = None  # the git or gh subcommand, as written
        self.may_check = code is not None or (bool(self.argv) and name not in SHOWS)
        if Path(self.name).name == "git":
            cmd = parse_git(self.argv, Path("/"), {})
            args = set(cmd.args) if cmd else set()
            sub = cmd.sub if cmd else ""
            writes = not args & NO_WRITE and not (sub == "push" and "-n" in args)
            self.gate = ("git", sub) if writes else None
            self.may_check = sub in GIT_ACTS or (sub == "diff" and bool(args & GIT_DIFF_CHECKS))
        elif Path(self.name).name == "gh":
            words = gh_words(self.argv)[0]
            self.gate = None if NO_WRITE & set(self.argv) else ("gh", " ".join(words))
            self.may_check = tuple(words) in GH_CHECKS or "--exit-status" in self.argv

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


class Parser:
    """Group lexed tokens into lists, pipelines and commands."""

    def __init__(self, tokens: list[str], subs: list[Sub]) -> None:
        self.tokens = tokens
        self.subs = subs
        self.next_sub = 0
        self.i = 0
        self.simples: list[Simple] = []

    def op(self) -> str:
        tok = self.tokens[self.i] if self.i < len(self.tokens) else ""
        return str(tok) if isinstance(tok, Op) else ""

    def word(self) -> str:
        """The unquoted word here, which may be a keyword."""
        tok = self.tokens[self.i] if self.i < len(self.tokens) else ""
        return "" if isinstance(tok, Op) or getattr(tok, "quoted", False) else str(tok)

    def lines(self) -> None:
        while self.op() == "\n":
            self.i += 1

    def read_list(self) -> List:
        """The list up to what closes it: a `)`, a `;;` or a closing keyword."""
        out: List = []
        while self.i < len(self.tokens):
            if self.op() in ENDS:
                self.i += 1
                continue
            if self.op() in {")", ";;", ";&"} or self.word() in CLOSERS:
                break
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
        while self.word() in {"!", "time"}:
            negated ^= self.word() == "!"
            self.i += 1
            if self.word() == "-p":
                self.i += 1
        first = len(self.simples)
        members = [self.command()]
        while self.op() in PIPES:
            for simple in self.simples[first:]:
                simple.piped = True
            self.i += 1
            self.lines()
            members.append(self.command())
        return Pipeline(members, negated)

    def command(self) -> Node:
        word = self.word()
        if self.op() == "(":
            self.i += 1
            return self.close(Block([self.read_list()], subshell=True))
        if word == "{":
            self.i += 1
            return self.close(Block([self.read_list()]))
        if word in {"if", "while", "until", "for", "select"}:
            if word in {"for", "select"}:  # its header runs nothing
                while self.i < len(self.tokens) and self.word() != "do":
                    self.i += 1
            lists = []
            while self.i < len(self.tokens) and self.word() not in {"fi", "done"}:
                before = self.i
                self.i += 1  # `if`, `then`, `do` and the like
                lists.append(self.read_list())
                if self.op() in {")", ";;", ";&"}:  # closes something outside: broken syntax
                    self.i = max(self.i, before + 1)
                    return Block(lists)
            return self.close(Block(lists))
        if word == "case":
            return self.case()
        if word == "function":
            self.i += 1
            return self.function()
        return self.simple()

    def close(self, block: Block) -> Block:
        """Step over the closing word or `)` and the redirections after it."""
        self.i += 1
        while "<" in self.op() or ">" in self.op():
            self.i += 2
        return block

    def case(self) -> Block:
        while self.i < len(self.tokens) and self.word() != "in":
            self.i += 1
        self.i += 1
        lists = []
        while self.i < len(self.tokens):
            if self.op() in {"\n", ";;", ";&", "("}:
                self.i += 1
            elif self.word() == "esac":
                break
            else:
                while self.i < len(self.tokens) and self.op() != ")":  # the pattern
                    self.i += 1
                self.i += 1
                lists.append(self.read_list())
        return self.close(Block(lists))

    def function(self) -> Block:
        """`NAME () BODY`, from its name."""
        name = self.word()
        self.i += 1
        while self.op() in {"(", ")", "\n"}:
            self.i += 1
        body = self.command()
        return Block([[[("", Pipeline([body], False))]]], name=name)

    def simple(self) -> Node:
        start = self.i
        if self.word() == "[[":  # `&&` and `(` in it are the test's own
            while self.i < len(self.tokens) and self.word() != "]]":
                self.i += 1
        while self.i < len(self.tokens):
            op = self.op()
            if op == "(":
                if self.i == start + 1 and self.tokens[self.i + 1 : self.i + 2] == [")"]:
                    self.i = start
                    return self.function()
                while self.i < len(self.tokens) and self.op() != ")":  # an array, `x=(a b)`
                    self.i += 1
            elif op and "<" not in op and ">" not in op:
                break
            self.i += 1
        self.i = max(self.i, start + 1)  # a stray operator is stepped over
        found = self.tokens[start : self.i]
        words = [w for w in split_redirects(found)[0] if not isinstance(w, Op)]
        simple = Simple(words, [b for w in found for b in self.substitutions(w)])
        self.simples.append(simple)
        return simple

    def substitutions(self, word: str) -> Iterator[Block]:
        """The code of each `$(...)` in WORD. The lexer lists them in the order of the text."""
        while self.next_sub < len(self.subs):
            sub = self.subs[self.next_sub]
            if sub.tokens is not None and f"({sub.code})" not in word:
                return
            self.next_sub += 1
            if sub.tokens is not None:
                inner = Parser(sub.tokens, sub.subs)
                yield Block([inner.read_list()], subshell=True)
                self.simples.extend(inner.simples)


class World:
    """One run of the line in which FAILS exits 1 and any other command 0. KEPT: each pipe keeps
    the status of a failed member, as under pipefail."""

    def __init__(self, fails: Simple, kept: bool) -> None:
        self.fails = fails
        self.kept = kept
        self.pipefail = False
        self.failed = False  # whether FAILS ran
        self.member_failed = False  # in the pipeline before, what PIPESTATUS tells
        self.last_failed = False  # and what `$?` tells
        self.functions: dict[str, Block] = {}
        self.calls: list[str] = []
        self.saved: dict[str, bool] = {}  # variables that hold such a status
        self.ran: list[Simple] = []  # the git and gh commands run after it

    def run_list(self, items: List) -> bool:
        """Run a list; whether its last command succeeded."""
        ok = True
        for and_or in items:
            ok = True
            for join, pipeline in and_or:
                if not join or ok == (join == "&&"):
                    ok = self.pipeline(pipeline)
        return ok

    def pipeline(self, pipeline: Pipeline) -> bool:
        on = self.pipefail
        oks = []
        for member in pipeline.members:
            oks.append(self.node(member))
            if len(pipeline.members) > 1:
                self.pipefail = on  # each member runs in a subshell
        self.member_failed = not all(oks)
        ok = all(oks) if on or self.kept else oks[-1]
        self.last_failed = ok == pipeline.negated
        return not self.last_failed

    def node(self, node: Node) -> bool:
        if isinstance(node, Simple):
            return self.simple(node)
        assert isinstance(node, Block)
        if node.name:
            self.functions[node.name] = Block(node.lists)
            return True
        on = self.pipefail
        oks = [self.run_list(items) for items in node.lists]
        if node.subshell:
            self.pipefail = on
        return all(oks)

    def simple(self, simple: Simple) -> bool:
        inner = [self.node(block) for block in simple.subs]
        if simple is self.fails:
            self.failed = True
            return False
        if simple.assigns:
            for word in simple.words:
                name, _, value = word.partition("=")
                self.saved.pop(name, None)
                if "PIPESTATUS" in value:
                    self.saved[name] = self.member_failed
                elif "$?" in value:
                    self.saved[name] = self.last_failed
            # `x=$(...)` has the status of its last substitution
            return inner[-1] if inner else True
        turns = simple.pipefail()
        if turns is not None:
            self.pipefail = turns
        verdict = simple.reads(self.saved, self.member_failed, self.last_failed)
        if verdict is not None:
            return verdict
        if simple.name in self.functions and simple.name not in self.calls:
            self.calls.append(simple.name)
            ok = self.node(self.functions[simple.name])
            self.calls.pop()
            return ok
        if simple.gate and self.failed:
            self.ran.append(simple)
        return simple.name != "false"


def hidden(text: str) -> dict[tuple[str, str], str]:
    """Each git and gh command of TEXT (strip_heredocs's output) that runs although a check left
    of a pipe failed, as ("git", its subcommand) or ("gh", its words), and that check."""
    lexer = Lexer(text)
    tokens = lexer.tokens()
    if lexer.unclosed:  # read on a rough split, as the other git guards do
        lexer.subs = []
        tokens = [Op(t) if SEPARATOR_RE.match(t) else t for t in rough_tokenize(text)]
    parser = Parser(tokens, lexer.subs)
    whole: List = []
    while parser.i < len(tokens):
        whole += parser.read_list()
        parser.i += 1  # past a closer that closes nothing
    found: dict[tuple[str, str], str] = {}
    if not any(s.gate for s in parser.simples):
        return found
    for simple in parser.simples:
        if not (simple.piped and simple.may_check):
            continue
        lost, kept = World(simple, kept=False), World(simple, kept=True)
        lost.run_list(whole)
        kept.run_list(whole)
        for gate in lost.ran:
            if gate.gate and gate not in kept.ran:
                found.setdefault(gate.gate, " ".join(simple.words))
    return found
