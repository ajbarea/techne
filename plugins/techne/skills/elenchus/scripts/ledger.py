#!/usr/bin/env python3
"""The machine-wide elenchus findings ledger: every reader's findings, for every author.

    ledger.py append --repo R --pr N --round K --severity Should-fix --class SLUG --line "..."
    ledger.py checklist [--days 7]
    ledger.py fold --catalog <bug-classes.md> [--since ISO] [--days 7]

`append` adds one finding to $XDG_STATE_HOME/elenchus/findings.jsonl (default
~/.local/state/elenchus/), append-only and locked, so concurrent readers never interleave.
`checklist` is the escalation ladder: each class seen in at least two PRs in the last DAYS
becomes an item the author walks before asking for review, and one seen in three or more is
marked as needing a mechanical check. `fold` turns the ledger since SINCE into the daily
catalog plan (JSON on stdout): incidents for classes the catalog holds, `new:` classes seen
in two or more PRs, and the ladder, deduplicated against the catalog's slugs. Pure standard
library; runs on python3 3.9 or newer.
"""

from __future__ import annotations

import argparse
import datetime as dt
import fcntl
import functools
import importlib.util
import json
import os
import pathlib
import re
import sys
import unicodedata
from collections import defaultdict

SLUG = re.compile(r"^(?:[a-z0-9]+(?:-[a-z0-9]+)*|new: [a-z0-9]+(?:-[a-z0-9]+)*)$")
SEVERITIES = ("Blocking", "Should-fix")
CATALOG_SLUG = re.compile(r"^### (?:\d+\. )?([a-z0-9]+(?:-[a-z0-9]+)*): ", re.M)
RETIRED = re.compile(r"^- \*\*Retired:\*\*", re.M)
CHECKLIST_AT, MECHANICAL_AT = 2, 3
MAX_INCIDENTS = 3  # what one catalog entry holds, by the catalog's own header
ITEM = ("owner", "repo", "pr", "round", "ts", "line")  # a finding in a plan
UTC = dt.timezone.utc  # noqa: UP017  # dt.UTC needs 3.11; this runs on 3.9


def ledger_path() -> pathlib.Path:
    state = os.environ.get("XDG_STATE_HOME") or str(pathlib.Path.home() / ".local" / "state")
    return pathlib.Path(state) / "elenchus" / "findings.jsonl"


def normalize_class(raw: str) -> str:
    raw = raw.strip().strip("`")
    if raw.lower().startswith("new:"):
        name = re.sub(r"[^a-z0-9]+", "-", raw[4:].strip().lower()).strip("-")
        return f"new: {name}"
    return raw.lower()


def append(args: argparse.Namespace) -> int:
    cls = normalize_class(args.cls)
    if not SLUG.match(cls):
        print(f"ledger: class {args.cls!r} is not a catalog slug or `new: <name>`", file=sys.stderr)
        return 2
    rec = {
        "ts": dt.datetime.now(UTC).isoformat(timespec="seconds"),
        "repo": args.repo.strip(),
        "pr": str(args.pr).lstrip("#"),
        "round": args.round,
        "severity": args.severity,
        "class": cls,
        "line": " ".join(args.line.split())[:300],
    }
    path = ledger_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    print(f"ledger: recorded {cls} for {rec['repo']}#{rec['pr']} r{rec['round']}")
    return 0


def aware(when: dt.datetime) -> dt.datetime:
    """A time with no zone is UTC, so every comparison is between aware times."""
    return when if when.tzinfo else when.replace(tzinfo=UTC)


def clean(rec: object) -> dict | None:
    """A record with every field present and of its type, normalized; None when it is not."""
    if not isinstance(rec, dict):
        return None
    try:
        when = aware(dt.datetime.fromisoformat(str(rec["ts"])))
        cls, repo = rec["class"], rec["repo"]
        if not (isinstance(cls, str) and SLUG.match(cls) and isinstance(repo, str) and repo):
            return None
        rnd = int(rec.get("round", 0))
    except (ValueError, KeyError, TypeError):
        return None
    return {
        "ts": when.isoformat(),
        "when": when,
        # owner/name and name are one repo, and GitHub compares names without case: counting
        # uses the lowercased key, while the plan keeps the name as written, whose case
        # changes the private-name scan needs to find `Data Lab` for `DataLab`.
        "repo": repo.strip().rsplit("/", 1)[-1],
        "rkey": repo.strip().rsplit("/", 1)[-1].lower(),
        "owner": repo.strip().rpartition("/")[0].rsplit("/", 1)[-1],
        "pr": str(rec.get("pr", "")).lstrip("#"),
        "round": rnd,
        "class": cls,
        "line": str(rec.get("line", ""))[:300],
    }


def read(since: dt.datetime | None = None, until: dt.datetime | None = None) -> list[dict]:
    """Every well-formed record in [SINCE, UNTIL); a malformed line is skipped and named."""
    path = ledger_path()
    if not path.exists():
        return []
    out: list[dict] = []
    bad: list[str] = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        try:
            rec = clean(json.loads(line))
        except ValueError:
            rec = None
        if rec is None:
            bad.append(str(number))
            continue
        if (since is None or rec["when"] >= aware(since)) and (
            until is None or rec["when"] < aware(until)
        ):
            out.append(rec)
    if bad:
        where = f"line{'s' if len(bad) > 1 else ''} {', '.join(bad)}"
        print(f"ledger: skipped {len(bad)} malformed line(s) in {path} ({where})", file=sys.stderr)
    return out


def ladder(records: list[dict], only: set[str] | None = None) -> dict[str, dict]:
    """Per class: the numbered PRs it was found in, and its rung (checklist, mechanical).

    A record made before its PR existed (a branch name) is left out, so one change is never
    counted twice. With ONLY, classes outside it are left out too.
    """
    prs: dict[str, set[str]] = defaultdict(set)
    for r in records:
        if r["pr"].isdigit() and (only is None or r["class"] in only):
            prs[r["class"]].add(f"{r['rkey']}#{r['pr']}")
    out = {}
    for cls, seen in sorted(prs.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        if len(seen) >= CHECKLIST_AT:
            rung = "mechanical" if len(seen) >= MECHANICAL_AT else "checklist"
            out[cls] = {"prs": sorted(seen), "rung": rung}
    return out


def ago(days: float) -> dt.datetime:
    return dt.datetime.now(UTC) - dt.timedelta(days=days)


def checklist(args: argparse.Namespace) -> int:
    retired = set()
    if args.catalog and pathlib.Path(args.catalog).is_file():
        retired = retired_slugs(pathlib.Path(args.catalog).read_text(encoding="utf-8"))
    rungs = {c: v for c, v in ladder(read(ago(args.days))).items() if c not in retired}
    if not rungs:
        print(f"ledger: no class found in two or more PRs in the last {args.days:g} days")
        return 0
    print(f"Walk these first: classes reviewers found in two or more PRs in {args.days:g} days.")
    for cls, v in rungs.items():
        note = "  [three or more: needs a mechanical check]" if v["rung"] == "mechanical" else ""
        print(f"- {cls}: {len(v['prs'])} PRs ({', '.join(v['prs'])}){note}")
    return 0


def retired_slugs(text: str) -> set[str]:
    return {
        slug
        for slug, body in re.findall(
            r"^### (?:\d+\. )?([a-z0-9-]+): .*?\n(.*?)(?=^### |\Z)", text, re.M | re.S
        )
        if RETIRED.search(body)
    }


def fold(args: argparse.Namespace) -> int:
    text = pathlib.Path(args.catalog).read_text(encoding="utf-8")
    known = set(CATALOG_SLUG.findall(text))
    retired = retired_slugs(text)
    since = aware(dt.datetime.fromisoformat(args.since)) if args.since else ago(1)
    until = aware(dt.datetime.fromisoformat(args.until)) if args.until else None
    recent = read(since, until)
    incidents: dict[str, list[dict]] = defaultdict(list)
    new: dict[str, list[dict]] = defaultdict(list)
    unknown: dict[str, list[dict]] = defaultdict(list)
    for r in recent:
        item = {k: r[k] for k in ITEM}
        if r["class"].startswith("new: "):
            new[r["class"][5:]].append(item)
        elif r["class"] in known:
            incidents[r["class"]].append(item)
        else:
            unknown[r["class"]].append(item)
    # A `new:` name already in the catalog is an incident of that class, not a new one.
    for name in [n for n in new if n in known]:
        incidents[name] += new.pop(name)
    week = read(ago(args.days), until)
    # A `new:` name counts PRs over the week and the window, as the ladder does: two hits on
    # different days are still two PRs. A name seen in this window is listed with every record
    # of it, so the curator sees each PR that found it.
    span = read(min(since, ago(args.days)), until)
    new_prs: dict[str, set[tuple[str, str]]] = defaultdict(set)
    new_all: dict[str, list[dict]] = defaultdict(list)
    for r in span:
        if r["class"].startswith("new: "):
            name = r["class"][5:]
            new_all[name].append({k: r[k] for k in ITEM})
            if r["pr"].isdigit():
                new_prs[name].add((r["rkey"], r["pr"]))
    plan = {
        "since": since.isoformat(),
        "records": len(recent),
        "incidents": dict(sorted(incidents.items())),
        "new_classes": {n: new_all[n] for n in sorted(new) if len(new_prs[n]) >= 2},
        "new_seen_once": {n: new[n] for n in sorted(new) if len(new_prs[n]) < 2},
        "unknown_slugs": dict(sorted(unknown.items())),
        # Only a catalogued, unretired slug escalates: a free-text `new:` name could carry a
        # private repo's name into a public issue title.
        "ladder": ladder(week, known - retired),
        "retired_but_found": sorted(set(incidents) & retired),
    }
    json.dump(plan, sys.stdout, indent=1, ensure_ascii=False)
    print()
    return 0


def plan_repos(node: object) -> set[str]:
    """Every `repo` string anywhere in a plan: incidents, new classes, unknown slugs, ladder."""
    found: set[str] = set()
    if isinstance(node, dict):
        for k, v in node.items():
            if k == "repo" and isinstance(v, str):
                found.add(v)
            found |= plan_repos(v)
    elif isinstance(node, list):
        for v in node:
            found |= plan_repos(v)
    if isinstance(node, dict) and "prs" in node:  # the ladder lists `repo#N` strings
        found |= {str(p).split("#", 1)[0] for p in node["prs"]}
    return found


# A piece of text that reads as code: a path, a dotted, snake, kebab or camel name, a letter beside
# a digit, or a flag. Whatever stands in backticks counts as code too.
CODE = re.compile(r"[^\W_][_/\\\\.:@#~-]+[^\W_]|[a-z][A-Z]|[A-Za-z]\d|\d[A-Za-z]|^[~/.$-]")
CHUNK = re.compile(r"[^\s\"'`,;()\[\]{}<>|=*]+")
# Between the parts of a name: a space, a line break, code quotes and any joining mark.
JOIN = r"[-_./\\\\:#@~`*\s]*"
# `a/b` on its own: an owner and a repo, two alternatives, or a short path.
PAIR = re.compile(r"(?<![\w./~$-])([^\W_][\w.-]*)/([^\W_](?:[\w.-]*\w)?)(?![\w/-])")
HOSTED = re.compile(r"(?:github\.com|//[\w.-]+)[/:]([\w-]+)/([\w.-]*\w)", re.I)
APART = "\n|\n"  # between two texts, so that no name is read across them
BUDGET = re.compile(r"<!--\s*budget:.*?-->", re.I | re.S)


def plain(text: str) -> str:
    """TEXT without lookalike forms and invisible characters."""
    text = unicodedata.normalize("NFKC", text)
    return "".join(c for c in text if unicodedata.category(c) != "Cf")


@functools.lru_cache(maxsize=4096)
def squash(text: str) -> str:
    return re.sub(r"[\W_]+", "", text).lower()


def holds(text: str, name: str) -> bool:
    """Whether TEXT has NAME as whole words, in any case and however its parts are joined."""
    if squash(name) not in squash(text):
        return False
    pieces = [x for x in re.split(r"[\W_]+|(?<=[a-z0-9])(?=[A-Z])", name) if x]
    inner = JOIN.join(map(re.escape, pieces))
    return bool(
        re.search(rf"(?<![^\W_]){inner}(?![^\W_])", text, re.I)
        or re.search(rf"(?<![A-Z]){inner}(?![a-z])", text)
    )


def code_names(text: str) -> set[str]:
    """Every path and identifier in TEXT: whole, each run of a path's parts, and each part that
    reads as code or ends a path, with and without what follows its dot."""
    quoted = {c for q in re.findall(r"`([^`]+)`", text) for c in CHUNK.findall(q)}
    found: set[str] = set()
    for chunk in quoted | {c for c in CHUNK.findall(text) if CODE.search(c.strip(".:!?"))}:
        parts = [x for x in re.split(r"[/\\]+", chunk.strip(".:!?-~")) if x]
        found |= {"/".join(parts[a:b]) for b in range(len(parts) + 1) for a in range(b)
                  if b - a > 1}  # fmt: skip
        for n, part in enumerate(parts, 1):
            names = re.split(r"[.:#@]+", part)
            found |= {x for x in (part, *names) if CODE.search(x)}
            if n == len(parts):
                found |= {part, *names[: max(1, len(names) - 1)]}
    return {x for x in found if len(squash(x)) > 2 and re.search(r"[^\W\d_]", x)}


class Judge:
    """Which findings of a plan the catalog may be written from: those of a repo on the public
    list, whose text names no other repo and has no `a/b` that could be one. The text of all the
    others is `held`; `known` is what the catalog and the listed findings say, less such pairs."""

    def __init__(self, args: argparse.Namespace) -> None:
        spec = importlib.util.spec_from_file_location("check_private_names", args.checker)
        if spec is None or spec.loader is None:
            raise ValueError(f"cannot load {args.checker}")
        cpn = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cpn)
        self.plan = json.loads(pathlib.Path(args.plan).read_text(encoding="utf-8"))
        self.owner = args.owner.lower()
        self.public = {p.strip().lower() for p in args.public.split(",") if p.strip()}
        private = {p.strip() for p in args.private.split(",") if p.strip()}
        if not private:
            raise ValueError("no private repo is listed, so none can be recognized")
        rows = [
            (group, cls, item, self.text(group, cls, item))
            for group in ("incidents", "new_classes", "new_seen_once", "unknown_slugs")
            for cls, items in self.plan.get(group, {}).items()
            for item in items
        ]
        others = plan_repos(self.plan) | private | {r[2]["owner"] for r in rows}
        self.names = sorted(n for n in others if n.lower() not in {"", self.owner, *self.public})
        words = cpn.read_words(args.private_words) if args.private_words else set()
        self.regex = cpn.build_regex(args.owner, self.names, words)
        self.before = plain(pathlib.Path(args.before).read_text(encoding="utf-8"))

        listed = [r for r in rows if self.listed(r[2]) and not self.regex.search(r[3])]
        said = APART.join(r[3] for r in listed)
        self.alone = re.sub(r"\S*/\S*", " ", APART.join([*self.public, self.before, said]))
        unclear = {id(r[2]): self.unclear(plain(r[2]["line"])) for r in listed}
        self.usable = [r[:3] for r in listed if not unclear[id(r[2])]]
        pairs = set().union(*unclear.values())
        for pair in pairs:
            said = said.replace(pair, "|")
        self.held = [*(r[3] for r in rows if id(r[2]) not in unclear), *pairs]
        self.known = self.before + APART + said

    @staticmethod
    def text(group: str, cls: str, item: dict) -> str:
        words = [item["line"]]
        if group != "incidents":  # a free tag, not a catalog slug
            words.append(cls)
        if not item["pr"].isdigit():
            words.append(item["pr"])
        return plain(APART.join(words))

    def listed(self, item: dict) -> bool:
        return item["repo"].lower() in self.public and item["owner"].lower() in ("", self.owner)

    def unclear(self, text: str) -> set[str]:
        """Each `a/b` in TEXT that may be a repo not on the list: not one of the list's, not
        numbers, and not two words that both stand alone in listed findings or the catalog."""
        found = set()
        for match in [*PAIR.finditer(text), *HOSTED.finditer(text)]:  # each as TEXT has it
            a, b = match.groups()
            ours = a.lower() == self.owner and b.lower().removesuffix(".git") in self.public
            words = match.re is PAIR and holds(self.alone, a) and holds(self.alone, b)
            if not (ours or words or not re.search(r"[^\W\d_]", a + b)):
                found.add(f"{a}/{b}")
        return found

    def refused(self, text: str) -> list[str]:
        """What TEXT may not say: another repo's name, a path or identifier only held findings
        have, and an `a/b` nothing here can place."""
        text = plain(text)
        names = {
            self.names[int(g[1:])]
            for m in self.regex.finditer(text)
            for g, v in m.groupdict().items()
            if v
        }
        code = {n for t in self.held for n in code_names(t) if holds(text, n)}
        code |= self.unclear(text)
        return sorted(names | {n for n in code if not holds(self.known, n)})


def session_plan(args: argparse.Namespace) -> int:
    """Write the plan the curation session gets, from usable findings alone, to OUT; print how
    many things it holds."""
    judge = Judge(args)
    out: dict = {"incidents": {}, "new_classes": {}, "unknown_slugs": {}}
    for group, cls, item in judge.usable:
        if group in out:
            row = {k: v for k, v in item.items() if k != "owner"}
            out[group].setdefault(cls, []).append(row)
    count = sum(len(items) for group in out.values() for items in group.values())
    for key in ("retired", "retired_but_found"):
        out[key] = judge.plan.get(key, [])
        count += len(out[key])
    text = json.dumps(out, indent=1, ensure_ascii=False)
    pathlib.Path(args.out).write_text(text + "\n", encoding="utf-8")
    print(count)
    return 0


def missed(args: argparse.Namespace) -> int:
    """What the edited CATALOG leaves out of the plan, in numbers, each finding counted once; only
    a PR of a listed repo that could have been cited is named."""
    judge = Judge(args)
    text = pathlib.Path(args.catalog).read_text(encoding="utf-8")
    older, uncited = 0, []
    count: dict[str, int] = defaultdict(int)
    for group, items in judge.plan.items():
        if group in ("incidents", "new_seen_once", "unknown_slugs"):
            count["all"] += sum(map(len, items.values()))
    newest: dict[str, dict[str, str]] = defaultdict(dict)  # class: {`repo#PR`: its last finding}
    once = set()
    for group, cls, item in judge.usable:
        if group == "new_classes":
            continue
        count["usable"] += 1
        if group == "new_seen_once":
            count["once"] += 1
            once.add(cls)
        elif not item["pr"].isdigit():
            count["branch"] += 1
        elif group == "unknown_slugs":
            count["unknown"] += 1
        else:
            pr = f"{item['repo'].lower()}#{item['pr']}"
            newest[cls][pr] = max(item["ts"], newest[cls].get(pr, ""))
    for slug, prs in newest.items():
        ranked = sorted(prs, key=lambda pr: prs[pr], reverse=True)
        older += len(ranked[MAX_INCIDENTS:])
        entry = re.search(rf"^### (?:\d+\. )?{re.escape(slug)}: .*?(?=^### |\Z)", text, re.M | re.S)
        cited = set(re.findall(r"[\w.-]+#\d+", entry.group(0).lower())) if entry else set()
        uncited += [f"{slug}: {pr}" for pr in ranked[:MAX_INCIDENTS] if pr not in cited]
    print(
        f"A class keeps its {MAX_INCIDENTS} newest incidents. Kept in the ledger only:\n\n"
        f"- {older} times a PR older than the newest {MAX_INCIDENTS} of its class\n"
        f"- {count['once']} findings of {len(once)} new names seen in one PR\n"
        f"- {count['branch']} findings made under a branch name, before there was a PR\n"
        f"- {count['unknown']} findings with a tag no class has, but for those placed in a class\n"
        f"- {count['all'] - count['usable']} findings not clearly of a repo on the public list\n\n"
        f"Of the newest, not cited: {'; '.join(uncited) or 'none'}."
    )
    return 0


def scan(args: argparse.Namespace) -> int:
    """What the added lines of the catalog diff on stdin may not say. Repo names are matched by
    the repo's own private-name scanner (check_private_names.py), so both read names and
    ordinary words alike. Exit 1 with what was found."""
    judge = Judge(args)
    diff = [ln for ln in sys.stdin.read().splitlines() if ln.startswith("+")]
    header = diff[:1] if diff[:1] and diff[0].startswith("+++ ") else []
    added = "\n".join(ln[1:] for ln in diff[len(header) :])
    found = judge.refused(added)
    for text in found:
        print(text)
    return 1 if found else 0


def kept(args: argparse.Namespace) -> int:
    """Whether the edited CATALOG still has the word budget and every class of BEFORE."""
    before = pathlib.Path(args.before).read_text(encoding="utf-8")
    after = pathlib.Path(args.catalog).read_text(encoding="utf-8")
    found = []
    if BUDGET.findall(before) != BUDGET.findall(after):
        found.append(f"the budget line must stay {' '.join(BUDGET.findall(before))}")
    lines = set(after.splitlines())
    found += [
        f"the class heading is gone or changed: {line}"
        for line in before.splitlines()
        if line.startswith("### ") and line not in lines
    ]
    print("\n".join(found))
    return 1 if found else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("append", help="record one Blocking or Should-fix finding")
    a.add_argument("--repo", required=True, help="owner/name or name; a private repo is fine here")
    a.add_argument("--pr", required=True, help="PR number, or a branch name before a PR exists")
    a.add_argument("--round", type=int, required=True)
    a.add_argument("--severity", choices=SEVERITIES, required=True)
    a.add_argument("--class", dest="cls", required=True, help="catalog slug or `new: <name>`")
    a.add_argument("--line", required=True, help="the finding in one line")
    c = sub.add_parser("checklist", help="classes found in two or more PRs lately")
    c.add_argument("--days", type=float, default=7)
    c.add_argument("--catalog", help="bug-classes.md, so retired classes are left out")
    f = sub.add_parser("fold", help="the daily catalog plan, as JSON")
    f.add_argument("--catalog", required=True)
    f.add_argument("--since", help="ISO time; default 24 hours ago; no zone means UTC")
    f.add_argument("--until", help="ISO time the window ends (exclusive); default now")
    f.add_argument("--days", type=float, default=7)
    m = sub.add_parser("missed", help="what an edited catalog leaves out of a plan")
    m.add_argument("--catalog", required=True)
    sc = sub.add_parser("scan", help="what a catalog diff on stdin may not say")
    se = sub.add_parser("session-plan", help="the plan for the curation session")
    se.add_argument("--out", required=True)
    for p in (m, sc, se):
        p.add_argument("--plan", required=True)
        p.add_argument("--public", required=True, help="comma-separated public repo names")
        p.add_argument("--private", required=True, help="comma-separated names of private repos")
        p.add_argument("--private-words", help="names that are also ordinary words, one a line")
        p.add_argument("--checker", required=True, help="the repo's scripts/check_private_names.py")
        p.add_argument("--owner", required=True, help="the GitHub owner, for owner/name slugs")
        p.add_argument("--before", required=True, help="the catalog before the edit")
    k = sub.add_parser("kept", help="whether an edited catalog kept its budget and classes")
    k.add_argument("--catalog", required=True)
    k.add_argument("--before", required=True)
    args = ap.parse_args(argv)
    run = {"append": append, "checklist": checklist, "fold": fold, "session-plan": session_plan,
           "missed": missed, "scan": scan, "kept": kept}  # fmt: skip
    return run[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
