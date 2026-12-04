#!/usr/bin/env python3
"""Require a lesson for every review, decision or grade harvested beside a document.

Run with ``python lesson_link.py <dir>``. The latex gate imports it.

A paper keeps its venue's decisions in ``VENUE.md`` and an assignment keeps its grader's
comments in ``FEEDBACK.md``, beside the root source. Each heading there that names a
decision, feedback, a grade or a review must hold a line ``Lesson: <slug>`` naming a lesson in
``_shared/lessons/`` (several joined by commas), ``Lesson: pending <slug> (<owner/repo>#N)``
while that lesson is in review (a REVIEW line until it ships, a BLOCK once it has), or
``Lesson: none (<why no new class>)``. A FEEDBACK.md with no such heading is one judgment by
its name; a heading that only names how judging works ("Review process") is not one.
Without a lesson the next document repeats what the last one was marked down for.
"""

from __future__ import annotations

import argparse
import pathlib
import re
import sys
from typing import NamedTuple

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import prose_check

HARVEST_FILES = ("VENUE.md", "FEEDBACK.md")
LESSONS = pathlib.Path(__file__).resolve().parent / "lessons"
# A heading that records what someone outside decided about the work.
HARVESTED = re.compile(
    r"\b(?:decisions?|feedback|grade[ds]?|grader|grading|(?:meta-?)?reviews?"
    r"|reviewer (?:\d+|comments?)|reviewers' comments|rejection|rejected|desk[- ]reject(?:ion)?"
    r"|(?:major|minor) revisions?"
    r"|notification|accepted|verdict)\b",
    re.I,
)
# The only headings skipped: a whole heading that names how judging works and nothing else,
# such as "Review process", "Decision dates" or "Grading rubric" (a parenthetical aside
# allowed). Anything more ("Desk rejection: anonymity policy", "Review process: two rounds")
# is read as a judgment: a wrong block costs one `Lesson: none (why)` line, a wrong skip lets
# a judgment through unread.
PROCESS_HEADING = re.compile(
    r"^(?:the\s+)?(?:peer[- ])?(?:review(?:ing|er)?s?|grading|grader|decisions?|notifications?"
    r"|feedback|meta-?reviews?)\s+(?:process|procedures?|criteria|criterion|polic(?:y|ies)"
    r"|rubrics?|dates?|deadlines?|guidelines?|instructions|templates?|forms?|timeline|schedule"
    r"|scheme|phases?|committee|period)$",
    re.I,
)
_PARENTHETICAL = re.compile(r"\([^()]*\)")
_HEADING = re.compile(r"^(?P<hashes>#{1,6})\s+(?P<title>.+?)\s*#*\s*$")
# `Lesson: x`, `- **Lesson:** x`, `**Lesson**: x`, `*Lesson:* x`, any case.
_LESSON_LINE = re.compile(
    r"^\s*(?:[-*+]\s+)?[*_]{0,2}lesson[*_]{0,2}\s*:[*_]{0,2}\s*(?P<value>.*?)\s*$", re.I
)
_NONE = re.compile(r"^none\s*\((?P<why>.{10,})\)\.?$", re.I)
_PENDING = re.compile(
    r"^pending\s+`?(?P<slug>[a-z0-9]+(?:-[a-z0-9]+)*)`?\s*\((?P<ref>[\w.-]+/[\w.-]+#\d+)\)\.?$"
)
# A slug as written in markdown: `slug`, [slug](link), a trailing period.
_SLUG_MARKUP = re.compile(r"^\[([^\]]*)\]\([^)]*\)$|^`([^`]*)`$")
_SEPARATOR = re.compile(r"\s*,\s*|\s+and\s+")
_LESSON_HEADING = re.compile(r"^### (?P<slug>[a-z0-9]+(?:-[a-z0-9]+)*): ", re.M)


class Finding(NamedTuple):
    severity: str  # "BLOCK", "REVIEW" (a pending lesson) or "INFO"
    message: str
    where: str


def known_slugs(lessons: pathlib.Path = LESSONS) -> set[str]:
    return {
        m["slug"]
        for path in sorted(lessons.glob("*.md"))
        for m in _LESSON_HEADING.finditer(path.read_text(encoding="utf-8"))
    }


def harvested_sections(text: str, whole: str = "") -> list[tuple[str, int, list[str]]]:
    """(title, line number, body lines) for each heading that records an outside judgment.
    A section runs to the next heading of its level or above; fenced code is neither a heading
    nor a body line. With `whole` (a file that is a judgment by its name), a file with no such
    heading is one judgment titled `whole`."""
    # Fenced code blanked line for line (prose_check's fence rule), so line numbers hold.
    prose = text.splitlines()
    for fence in prose_check.MD_FENCE.finditer(text):
        first = text.count("\n", 0, fence.start())
        for i in range(first, first + fence[0].count("\n") + 1):
            prose[i] = ""
    heads = [
        (i, len(m["hashes"]), m["title"])
        for i, line in enumerate(prose)
        if (m := _HEADING.match(line))
    ]
    found = []
    covered = 0  # lines before this belong to a judgment already found; its lesson covers them
    for k, (i, level, title) in enumerate(heads):
        # A document title (H1) ends sections but is not one.
        if i < covered or level == 1 or not HARVESTED.search(title) or is_process(title):
            continue
        end = next((j for j, lv, _ in heads[k + 1 :] if lv <= level), len(prose))
        found.append((title, i + 1, prose[i + 1 : end]))
        covered = end
    if whole and not found:
        found.append((whole, 1, prose))
    return found


def is_process(title: str) -> bool:
    """A heading that is only about how judging works (PROCESS_HEADING), asides dropped."""
    return bool(PROCESS_HEADING.match(" ".join(_PARENTHETICAL.sub(" ", title).split())))


def check_text(text: str, name: str, slugs: set[str]) -> list[Finding]:
    found = []
    whole = name if name == "FEEDBACK.md" else ""
    for title, line, body in harvested_sections(text, whole):
        where = f"{name}:{line}"
        values = [m["value"] for raw in body if (m := _LESSON_LINE.match(raw))]
        if not values:
            found.append(
                Finding(
                    "BLOCK",
                    f"'{title}' records an outside judgment with no `Lesson:` line; name the "
                    "lesson it taught (`/techne:lessons`), `Lesson: pending <slug> (owner/repo#N)` "
                    "while it is in review, or `Lesson: none (why)`",
                    where,
                )
            )
            continue
        for value in values:
            if _NONE.match(value):
                continue
            if pending := _PENDING.match(value):
                shipped = pending["slug"] in slugs
                found.append(
                    Finding(
                        "BLOCK" if shipped else "REVIEW",
                        f"'{title}': lesson {pending['slug']} has shipped; replace `pending` with "
                        "the slug"
                        if shipped
                        else f"'{title}': lesson {pending['slug']} is pending in {pending['ref']}",
                        where,
                    )
                )
                continue
            bad = [v for v in map(_slug, _SEPARATOR.split(value)) if v not in slugs]
            if bad:
                found.append(
                    Finding(
                        "BLOCK",
                        f"'{title}': `Lesson: {value}` names no lesson in _shared/lessons/ "
                        f"({', '.join(bad) or 'empty'}); a `pending` names its slug and "
                        "owner/repo#N, and a `none` a reason of 10 or more characters",
                        where,
                    )
                )
    return found


def _slug(written: str) -> str:
    """The slug inside its markdown: `slug`, [slug](link), slug. all read as slug."""
    text = written.strip().rstrip(".")
    m = _SLUG_MARKUP.match(text)
    return (m[1] or m[2] or "").strip() if m else text


def check_dir(directory: pathlib.Path, lessons: pathlib.Path = LESSONS) -> list[Finding]:
    texts = {
        name: (directory / name).read_text(encoding="utf-8", errors="replace")
        for name in HARVEST_FILES
        if (directory / name).is_file()
    }
    if not texts:
        return []
    slugs = known_slugs(lessons)
    found = [f for name, text in texts.items() for f in check_text(text, name, slugs)]
    if not found:
        count = sum(
            len(harvested_sections(text, name if name == "FEEDBACK.md" else ""))
            for name, text in texts.items()
        )
        message = f"{count} harvested judgment(s), each with its lesson"
        found.append(Finding("INFO", message if count else "no judgment headings found", ""))
    return found


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("directory", type=pathlib.Path, help="the folder holding the root source")
    args = ap.parse_args()
    if not args.directory.is_dir():
        print(f"lesson_link: not a folder: {args.directory}", file=sys.stderr)
        return 2
    found = check_dir(args.directory)
    for f in found:
        print(f"{f.severity:<6} lessons  {f.message}  [{f.where}]")
    return 1 if any(f.severity == "BLOCK" for f in found) else 0


if __name__ == "__main__":
    sys.exit(main())
