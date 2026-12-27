#!/usr/bin/env python3
"""What foldback.sh may show a curation session, and what it may publish.

    publication.py session-plan OPTIONS --out DIR     the plan a session gets, and the word list
    publication.py edit OPTIONS                       checks the catalog as edited on disk
    publication.py keep OPTIONS --tests COMMAND...    puts back each entry a check refuses
    publication.py missed OPTIONS --put-back KEYS --again F --next F
                                                      what the finished catalog leaves out
    publication.py commit OPTIONS --commit SHA --branch B --title T --body X

`edit` and `commit` say what a text MAY hold and refuse the rest (Rule): printable ASCII, and only
words that techne's own files at the base commit already hold, or are the name of one. `commit`
reads the bytes git will send, never a diff made for reading, and has phylax's secret scan read
them too. Exit 0: nothing is wrong. Exit 1 with a line for each fault. Anything else: no verdict,
so nothing is published.
Pure standard library; runs on python3 3.9 or newer.
"""

from __future__ import annotations

import argparse
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
from collections import defaultdict
from pathlib import Path

CATALOG = "plugins/techne/skills/elenchus/references/bug-classes.md"
MAX_INCIDENTS = 3  # what one catalog entry holds, by the catalog's own header
MAX_FOLDS = 3  # how often the same findings are offered again after a check refused their entry
GIT_SECONDS = 60
TEST_SECONDS = 60
GROUPS = ("incidents", "new_classes", "new_seen_once", "unknown_slugs")

PRINTABLE = {chr(n) for n in range(32, 127)} | {"\n"}
EDGE = ".,;:!?\"'`()[]{}<>|=*"
PIECE = re.compile(r"[^\s\"'`,;()\[\]{}<>|=*!?]+")
WORDS = re.compile(r"[a-z]+(?:-[a-z]+)*")
# A count, a share, a date, a time as the job writes it, a round, a PR by its number alone.
NUMBER = re.compile(
    r"[+-]?\d{1,6}(?:\.\d{1,3})?%?|20\d\d-\d\d(?:-\d\d)?|r\d{1,3}|#\d{1,6}"
    r"|20\d\d-\d\d-\d\dt\d\d:\d\d:\d\d(?:\.\d+)?(?:z|[+-]\d\d:\d\d)"
)
CITED = re.compile(r"([a-z0-9-]+)#\d{1,6}")  # name#123
BRANCH = re.compile(r"chore/catalog-fold-20\d\d-\d\d-\d\d")
ALLOW = "gitleaks:allow"  # the secret scan does not report a line with this mark
BUDGET = re.compile(r"<!--\s*budget:.*?-->", re.I | re.S)
# A path of a machine rather than of a repo.
LOCAL = re.compile(
    r"(?<![\w.~/$}:-])(?:/[\w.-]+/|/(?:home|srv|mnt|root|etc|opt|var|tmp|usr|users)\b|~[/\w]"
    r"|\$\{?\w+\}?/|[a-z]:\\|\\\\\w)|\bfile:",
    re.I,
)
HEADING = re.compile(r"### (?:\d+\. )?([a-z0-9]+(?:-[a-z0-9]+)*): ")
PAIR = re.compile(r"([\w.-]+)/([\w.-]+)")
APART = "\n|\n"  # between two texts, so that no name is read across them


def git(repo: Path, *args: str, data: bytes | None = None) -> bytes:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        input=data,
        capture_output=True,
        check=True,
        timeout=GIT_SECONDS,
    ).stdout


def pieces(text: str) -> set[str]:
    """The words of TEXT, lowercased, as a reader splits it: `dict["k"]` is `dict` and `k`."""
    return {p for p in (p.rstrip(".:") for p in PIECE.findall(text.lower())) if p}


def paths(text: str) -> set[str]:
    found = (w.strip(EDGE) for w in text.lower().split())
    return {w for w in found if "/" in w or "\\" in w}


class Rule:
    """What a published text may hold, by what is public at the base commit already."""

    def __init__(self, args: argparse.Namespace) -> None:
        self.public = {p.strip().lower() for p in args.public.split(",") if p.strip()}
        self.owner = args.owner.lower()
        self.before = git(args.repo, "show", f"{args.base}:{CATALOG}").decode("utf-8")
        self.paths = paths(self.before)
        self.words: set[str] = set()
        with tarfile.open(fileobj=io.BytesIO(git(args.repo, "archive", args.base))) as tar:
            for member in tar:
                self.words |= pieces(member.name.rstrip("/").rsplit("/", 1)[-1])
                file = tar.extractfile(member) if member.isfile() else None
                data = file.read() if file else b""
                if b"\0" not in data:
                    self.words |= pieces(data.decode("utf-8", "ignore"))
        # Paths and `name#1` have rules of their own; a compound's parts are words too.
        self.words = {w for w in self.words if not re.search(r"[/\\#]", w)}
        self.words |= {part for w in self.words if WORDS.fullmatch(w) for part in w.split("-")}
        self.words |= pieces(self.before)  # and all the catalog says already
        self.held: set[str] = set()  # the pieces of findings no session gets

    def names(self, args: argparse.Namespace, plan: dict, owners: set[str]) -> None:
        """Every repo and owner that is not on the list, matched by the repo's own scanner."""
        private = {p.strip() for p in args.private.split(",") if p.strip()}
        if not private:
            raise ValueError("no private repo is listed, so none can be recognized")
        checker = args.repo / "scripts" / "check_private_names.py"
        spec = importlib.util.spec_from_file_location("check_private_names", checker)
        if spec is None or spec.loader is None:
            raise ValueError(f"cannot load {checker}")
        cpn = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cpn)
        others = plan_repos(plan) | private | owners
        self.others = sorted(n for n in others if n.lower() not in {"", self.owner, *self.public})
        words = cpn.read_words(args.private_words) if args.private_words else set()
        self.regex = cpn.build_regex(args.owner, self.others, words)
        self.said_before = self.named(self.before)

    def named(self, text: str) -> set[str]:
        return {
            self.others[int(group[1:])]
            for match in self.regex.finditer(text)
            for group, value in match.groupdict().items()
            if value
        }

    def is_public(self, piece: str) -> bool:
        """Whether PIECE is a number, or a word that techne's files hold."""
        return bool(piece in self.words or NUMBER.fullmatch(piece) or not re.search(r"\w", piece))

    def compound(self, piece: str) -> bool:
        return bool(WORDS.fullmatch(piece)) and all(w in self.words for w in piece.split("-"))

    def may_say(self, piece: str) -> bool:
        if self.is_public(piece):
            return True
        cited = CITED.fullmatch(piece)
        if cited:
            return cited.group(1) in self.public
        # A new compound of public words, unless a finding held back is where it comes from.
        return self.compound(piece) and piece not in self.held

    def faults(self, data: bytes) -> list[str]:
        """What DATA holds that the rule does not allow, each with its line."""
        found = []
        text = decoded(data)
        if ALLOW in text.lower():
            found.append(f"a `{ALLOW}` mark, which hides its line from the secret scan")
        found += [f"the name {name}" for name in sorted(self.named(text) - self.said_before)]
        for number, line in enumerate(text.split("\n"), 1):
            odd = {c for c in line if c not in PRINTABLE}
            found += [f"line {number}: the character U+{ord(c):04X}" for c in sorted(odd)]
            found += [f"line {number}: the path {p!a}" for p in sorted(paths(line) - self.paths)]
            found += [f"line {number}: {p!a}" for p in self.unsayable(line)]
        return found

    def unsayable(self, line: str) -> list[str]:
        """The words of LINE the rule refuses; its paths have a rule of their own."""
        return sorted(p for p in pieces(line) if not (re.search(r"[/\\]", p) or self.may_say(p)))


def decoded(data: bytes) -> str:
    return data.decode("utf-8", "backslashreplace")


def plan_repos(node: object) -> set[str]:
    """Every `repo` string anywhere in a plan: incidents, new classes, unknown slugs, ladder."""
    found: set[str] = set()
    if isinstance(node, dict):
        for k, v in node.items():
            if k == "repo" and isinstance(v, str):
                found.add(v)
            found |= plan_repos(v)
        # the ladder lists `repo#N` strings
        found |= {str(p).split("#", 1)[0] for p in node.get("prs", [])}
    elif isinstance(node, list):
        for v in node:
            found |= plan_repos(v)
    return found


class Judge:
    """Which findings of a plan a session gets: those of a repo on the public list that name no
    other repo, no path of a machine and no `a/b` that could be a repo, and share nothing that is
    not public with a finding of another repo. Everything else is held back and counted."""

    def __init__(self, args: argparse.Namespace) -> None:
        self.plan = json.loads(args.plan.read_text(encoding="utf-8"))
        rows = [
            (group, cls, item, self.text(group, cls, item))
            for group in GROUPS
            for cls, items in self.plan.get(group, {}).items()
            for item in items
        ]
        self.rule = rule = Rule(args)
        rule.names(args, self.plan, {item["owner"] for _, _, item, _ in rows})
        other = {
            p for *_, item, text in rows if not self.listed(item) for p in pieces(text)
            if not (rule.is_public(p) or rule.compound(p) or CITED.fullmatch(p))
        }  # fmt: skip
        self.usable = []
        for group, cls, item, text in rows:
            if (
                self.listed(item)
                and not rule.named(text)
                and not LOCAL.search(text)
                and not pieces(text) & other
                and not any(map(self.unclear, pieces(item["line"])))
            ):
                self.usable.append((group, cls, item))
            else:
                said = pieces(text)  # and each part of a path or a reference
                rule.held |= said | {part for p in said for part in re.split(r"[/\\#:.@]+", p)}

    @staticmethod
    def text(group: str, cls: str, item: dict) -> str:
        words = [item["line"]]
        if group != "incidents":  # a free tag, not a catalog slug
            words.append(cls)
        if not item["pr"].isdigit():
            words.append(item["pr"])
        return APART.join(words)

    def listed(self, item: dict) -> bool:
        ours = item["owner"].lower() in ("", self.rule.owner)
        return ours and item["repo"].lower() in self.rule.public

    def unclear(self, piece: str) -> bool:
        """Whether PIECE is an `a/b` that may be a repo: not one of the list's, and not two words
        that are both public."""
        pair = PAIR.fullmatch(piece)
        if not pair:
            return False
        a, b = pair.groups()
        ours = a == self.rule.owner and b in self.rule.public
        return not (ours or (self.rule.is_public(a) and self.rule.is_public(b)))


def pr_of(item: dict) -> str:
    return f"{item['repo'].lower()}#{item['pr']}"


def newest(judge: Judge) -> dict[str, list[str]]:
    """Per catalogued class, the `repo#PR` of its usable findings, the last found first. A finding
    made under a branch name has no PR to cite."""
    last: dict[str, dict[str, str]] = defaultdict(dict)
    for group, cls, item in judge.usable:
        if group == "incidents" and item["pr"].isdigit():
            last[cls][pr_of(item)] = max(item["ts"], last[cls].get(pr_of(item), ""))
    return {cls: sorted(prs, key=lambda pr: prs[pr], reverse=True) for cls, prs in last.items()}


def session_plan(args: argparse.Namespace) -> int:
    """Write what the curation session gets to the folder OUT: plan.json, from usable findings
    alone, and words.txt, the words it may use. Print how many things the plan holds. A class gets
    the findings of as many PRs as its entry can hold."""
    judge = Judge(args)
    rule = judge.rule
    offered = {cls: set(prs[:MAX_INCIDENTS]) for cls, prs in newest(judge).items()}
    most, now = budget(rule.before), len(rule.before.split())
    out: dict = {"words": {"budget": most, "now": now, "free": most - now}}
    out |= {"incidents": {}, "new_classes": {}, "unknown_slugs": {}}
    count = 0
    for group, cls, item in judge.usable:
        if group in out and (group != "incidents" or pr_of(item) in offered.get(cls, ())):
            row = {k: v for k, v in item.items() if k != "owner"}
            row["not_allowed"] = rule.unsayable(item["line"])
            row["not_allowed"] += sorted(paths(item["line"]) - rule.paths)
            out[group].setdefault(cls, []).append(row)
            count += 1
    for key in ("retired", "retired_but_found"):
        out[key] = judge.plan.get(key, [])
        count += len(out[key])
    text = json.dumps(out, indent=1, ensure_ascii=False)
    (args.out / "plan.json").write_text(text + "\n", encoding="utf-8")
    words = sorted(w for w in rule.words if re.search(r"[a-z]", w) and set(w) <= PRINTABLE)
    (args.out / "words.txt").write_text("\n".join(words) + "\n", encoding="utf-8")
    print(count)
    return 0


def missed(args: argparse.Namespace) -> int:
    """Print for the PR what the finished catalog leaves out of the plan, in numbers; only a PR of a
    listed repo that could have been cited is named. Note in NEXT what the next fold reads again."""
    judge = Judge(args)
    text = (args.repo / CATALOG).read_text(encoding="utf-8")
    old = entries(judge.rule.before)
    back = {k for k in args.put_back.split("\n") if k}
    unwritten = new_names(judge) - entries(text).keys()
    again, given_up = offered_again(args, judge.plan, back, unwritten)
    args.next.write_text(json.dumps(again, indent=1) + "\n", encoding="utf-8")
    if back:
        new = len(back - old.keys())
        said = sorted(back & old.keys()) + ([f"new classes: {new}"] if new else [])
        print(
            "Left as they were, because a check refused the new text or the word budget was full: "
            f"{', '.join(said)}. The next fold is offered their findings again.\n"
        )
    if given_up:
        new = len({cls.removeprefix("new: ") for cls in given_up} - old.keys())
        said = sorted(old.keys() & given_up) + ([f"other names: {new}"] if new else [])
        print(
            f"Without success in {MAX_FOLDS} folds, so the older findings stay in the ledger "
            f"only: {', '.join(said)}.\n"
        )
    count: dict[str, int] = defaultdict(int)
    count["all"] = sum(len(items) for g in GROUPS for items in judge.plan.get(g, {}).values())
    once = set()
    for group, cls, item in judge.usable:
        count["usable"] += 1
        if group == "new_classes":
            continue
        if group == "new_seen_once":
            count["once"] += 1
            once.add(cls)
        elif not item["pr"].isdigit():
            count["branch"] += 1
        elif group == "unknown_slugs":
            count["unknown"] += 1
    older, uncited = 0, []
    for slug, ranked in newest(judge).items():
        older += len(ranked[MAX_INCIDENTS:])
        entry = re.search(rf"^### (?:\d+\. )?{re.escape(slug)}: .*?(?=^### |\Z)", text, re.M | re.S)
        cited = set(re.findall(r"[\w.-]+#\d+", entry.group(0).lower())) if entry else set()
        uncited += [f"{slug}: {pr}" for pr in ranked[:MAX_INCIDENTS] if pr not in cited]
    print(
        f"A class keeps its {MAX_INCIDENTS} newest incidents. Kept in the ledger only:\n\n"
        f"- {older} times a PR older than the newest {MAX_INCIDENTS} of its class\n"
        f"- {len(unwritten)} new classes without an entry of their own, which the next fold is "
        "offered again\n"
        f"- {count['once']} findings of {len(once)} new names seen in one PR\n"
        f"- {count['branch']} findings made under a branch name, before there was a PR\n"
        f"- {count['unknown']} findings with a tag no class has, but for those placed in a class\n"
        f"- {count['all'] - count['usable']} findings not clearly of a repo on the public list\n\n"
        f"Of the newest, not cited: {'; '.join(uncited) or 'none'}."
    )
    return 0


def budget(text: str) -> int:
    found = re.search(r"<!--\s*budget:\s*(\d+)", text)
    if not found:
        raise ValueError("the catalog has no word budget")
    return int(found.group(1))


def parts(text: str) -> list[str]:
    """The catalog cut before each heading; joined by a blank line they are the catalog again."""
    return [part.strip("\n") for part in re.split(r"^(?=###? )", text, flags=re.M)]


def key(part: str) -> str:
    """The slug of the class PART is about, or its first line."""
    heading = HEADING.match(part)
    return heading.group(1) if heading else part.split("\n", 1)[0]


def entries(text: str) -> dict[str, str]:
    return {key(part): part for part in parts(text) if part.startswith("### ")}


def new_names(judge: Judge) -> set[str]:
    return {cls for group, cls, _ in judge.usable if group == "new_classes"}


def catalog_faults(judge: Judge, data: bytes) -> list[str]:
    """What is wrong with DATA as the next catalog: its text, and what an edit must keep, which is
    the word budget and every class heading."""
    before, after = judge.rule.before, decoded(data)
    found = judge.rule.faults(data)
    if BUDGET.findall(before) != BUDGET.findall(after):
        found.append(f"the budget line must stay {' '.join(BUDGET.findall(before))}")
    lines = set(after.split("\n"))
    found += [
        f"the class heading is gone or changed: {line}"
        for line in before.split("\n")
        if line.startswith("### ") and line not in lines
    ]
    old, new = entries(before), entries(after)
    found += [f"{k!a} is not a new class of the plan" for k in new.keys() - old - new_names(judge)]
    over = len(after.split()) - budget(before)
    if over > 0:
        grown = {k: len(part.split()) - len(old.get(k, "").split()) for k, part in new.items()}
        longer = [f"{k} by {n}" for k, n in sorted(grown.items(), key=lambda kv: -kv[1]) if n > 0]
        found.append(f"{over} words over the budget. Longer than before: {', '.join(longer)}")
    return found


def edit(args: argparse.Namespace) -> list[str]:
    path = args.repo / CATALOG
    if path.is_symlink():
        return ["the catalog is a link, not a file"]
    return catalog_faults(Judge(args), path.read_bytes())


def keep(args: argparse.Namespace) -> int:
    """Rebuild the catalog from the base and each edited entry that passes every check, one at a
    time. The rest stay as they were; print the key of each. Entries that do not grow come first,
    then new classes, then the others."""
    judge = Judge(args)
    path = args.repo / CATALOG
    before = judge.rule.before
    old, now = entries(before), entries("" if path.is_symlink() else decoded(path.read_bytes()))
    path.unlink()  # never written through a link
    edited = {k: part for k, part in now.items() if old.get(k) != part}
    kept: dict[str, str] = {}

    def built(chosen: dict[str, str]) -> bytes:
        same = [chosen.get(key(part), part) for part in parts(before)]
        added = [part for k, part in chosen.items() if k not in old]
        return ("\n\n".join(same + added) + "\n").encode()

    def order(k: str) -> tuple[bool, bool, int]:
        growth = len(edited[k].split()) - len(old.get(k, "").split())
        return growth > 0, k in old, growth

    for k in sorted(edited, key=order):
        trial = built({**kept, k: edited[k]})
        if catalog_faults(judge, trial):
            continue
        path.write_bytes(trial)
        tests = subprocess.run(args.tests, cwd=args.repo, capture_output=True, check=False,
                               timeout=TEST_SECONDS).returncode  # fmt: skip
        if tests not in (0, 1):
            raise ValueError(f"the catalog tests did not run ({tests})")
        if tests == 0:
            kept[k] = edited[k]
    path.write_bytes(built(kept) if kept else before.encode())
    print("\n".join(sorted((edited.keys() - kept) | (old.keys() - now))))
    return 0


def offered_again(
    args: argparse.Namespace, plan: dict, back: set[str], unwritten: set[str]
) -> tuple[dict[str, dict], list[str]]:
    """From when on the next fold reads the findings of each ledger class whose entry was put BACK
    and of each new class left UNWRITTEN, and the classes whose older findings had their last fold.
    A tag no class has may have been folded into an entry that was put back, so it is read too."""
    earlier = json.loads(args.again.read_text("utf-8")) if args.again.exists() else {}
    classes = {name for slug in back for name in (slug, f"new: {slug}")}
    classes |= {f"new: {name}" for name in unwritten}
    classes |= set(plan.get("unknown_slugs", {}) if back else ())
    again, given_up = {}, []
    for cls in sorted(classes):
        was = earlier.get(cls, {"since": plan["since"], "folds": 0})
        if was["folds"] + 1 < MAX_FOLDS:
            again[cls] = {"since": was["since"], "folds": was["folds"] + 1}
        else:
            again[cls] = {"since": plan["since"], "folds": 1}
            given_up.append(cls)
    return again, given_up


def committed(repo: Path, base: str, commit: str) -> tuple[bytes, bytes]:
    """The message and the catalog of COMMIT as git holds them, when it is one plain commit on
    BASE that changes that file alone."""
    head, _, message = git(repo, "cat-file", "commit", commit).partition(b"\n\n")
    fields = [line.split(b" ", 1) for line in head.split(b"\n")]
    if [f[0] for f in fields] != [b"tree", b"parent", b"author", b"committer"]:
        raise ValueError("the commit has a header this job does not write")
    if fields[1][1] != base.encode():
        raise ValueError(f"the commit is not made on {base}")
    changed = git(
        repo, "diff-tree", "-r", "-z", "--raw", "--no-abbrev", "--no-renames", base, commit
    )
    one = re.fullmatch(rb":100644 100644 [0-9a-f]+ ([0-9a-f]+) M\0([^\0]+)\0", changed)
    if not one or one.group(2) != CATALOG.encode():
        raise ValueError("the commit holds more than an edit of the catalog")
    return message, git(repo, "cat-file", "blob", one.group(1).decode())


def secrets(repo: Path, texts: dict[str, bytes]) -> list[str]:
    """What phylax's scan finds in TEXTS, committed whole to an empty repo of their own, so that
    no setting of another repo or of this machine decides what is read."""
    sys.path.insert(0, str(repo / "plugins" / "phylax" / "hooks"))
    secret_scan = importlib.import_module("secret_scan")
    who = ("-c", "user.name=elenchus", "-c", "user.email=elenchus@localhost")
    with tempfile.TemporaryDirectory(prefix="elenchus-publication-") as folder:
        tmp = Path(folder)
        git(tmp, "init", "-q", "--template=")
        git(tmp, "config", "core.attributesFile", os.devnull)
        rows = b""
        for name, data in texts.items():
            blob = git(tmp, "hash-object", "-w", "--stdin", data=data).strip()
            rows += b"100644 blob " + blob + b"\t" + name.encode() + b"\n"
        made = []
        for tree in (b"", rows):  # the scan reads what the second commit adds to the first
            sha = git(tmp, "mktree", data=tree).decode().strip()
            on = ["-p", made[0]] if made else []
            made.append(git(tmp, *who, "commit-tree", sha, *on, "-m", "x").decode().strip())
        return [
            f.where() for f in secret_scan.scan("push", tmp, {}, f"{made[0]}..{made[1]} --", tmp)[1]
        ]


def commit(args: argparse.Namespace) -> list[str]:
    message, catalog = committed(args.repo, args.base, args.commit)
    judge = Judge(args)
    found = [f"the catalog: {fault}" for fault in catalog_faults(judge, catalog)]
    if not BRANCH.fullmatch(args.branch):
        found.append(f"the branch: {args.branch!a}")
    texts = {"message": message, "title": args.title.encode(), "body": args.body.encode()}
    for name, data in texts.items():
        if not data.strip():
            raise ValueError(f"the {name} is empty")
        found += [f"the {name}: {fault}" for fault in judge.rule.faults(data)]
    return found + [f"a secret in {at}" for at in secrets(args.repo, {"catalog": catalog, **texts})]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    for name in ("session-plan", "missed", "edit", "keep", "commit"):
        p = sub.add_parser(name)
        p.add_argument("--repo", required=True, type=Path, help="the worktree of the edit")
        p.add_argument("--base", required=True, help="the full id of the commit it was made on")
        p.add_argument("--plan", required=True, type=Path)
        p.add_argument("--public", required=True, help="comma-separated public repo names")
        p.add_argument("--private", required=True, help="comma-separated names of private repos")
        p.add_argument("--private-words", help="names that are also ordinary words, one a line")
        p.add_argument("--owner", required=True, help="the GitHub owner, for owner/name slugs")
        if name == "session-plan":
            p.add_argument("--out", required=True, type=Path)
        if name == "keep":
            p.add_argument("--tests", required=True, nargs=argparse.REMAINDER)
        if name == "missed":
            p.add_argument("--put-back", required=True, help="what `keep` printed")
            p.add_argument("--again", required=True, type=Path, help="what the last fold noted")
            p.add_argument("--next", required=True, type=Path, help="what this fold notes")
        if name == "commit":
            for text in ("--commit", "--branch", "--title", "--body"):
                p.add_argument(text, required=True)
    args = parser.parse_args()
    tell = {"session-plan": session_plan, "missed": missed, "keep": keep}
    if args.cmd in tell:
        return tell[args.cmd](args)
    found = {"edit": edit, "commit": commit}[args.cmd](args)
    print("\n".join(found))
    return 1 if found else 0


if __name__ == "__main__":
    # Only this job's own git settings count, and gitleaks's own rules.
    for setting in [k for k in os.environ if k.startswith(("GIT_", "GITLEAKS_"))]:
        del os.environ[setting]
    os.environ.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_ATTR_NOSYSTEM="1",
                      GIT_NO_REPLACE_OBJECTS="1")  # fmt: skip
    try:
        sys.exit(main())
    except Exception as exc:  # 1 is a refusal, so a crash must not end with it
        print(f"no verdict: {type(exc).__name__}: {exc}", file=sys.stderr)
        sys.exit(2)
