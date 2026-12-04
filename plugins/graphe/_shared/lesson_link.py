#!/usr/bin/env python3
"""Require a lesson for every review, decision or grade harvested beside a document.

Run with ``python lesson_link.py <dir>``. The latex gate imports it.

A paper keeps its venue's decisions in ``VENUE.md`` and an assignment keeps its grader's
comments in ``FEEDBACK.md``, beside the root source. Each heading there that names a
decision, feedback, a grade or a review must hold a line ``Lesson: <slug>`` naming a lesson in
``_shared/lessons/`` (several joined by commas), ``Lesson: pending <slug> (<owner/repo>#N)``
while that lesson is in review (a REVIEW line until it ships, a BLOCK once it has), or
``Lesson: none (<why no new class>)``. A FEEDBACK.md with no such heading is one judgment by
its name. Without a lesson the next document repeats what the last one was marked down for.
"""

from __future__ import annotations

import argparse
import pathlib
import re
import sys
from typing import NamedTuple

HARVEST_FILES = ("VENUE.md", "FEEDBACK.md")
LESSONS = pathlib.Path(__file__).resolve().parent / "lessons"
# A heading that records what someone outside decided about the work.
HARVESTED = re.compile(
    r"\b(?:decisions?|feedback|grade[ds]?|grader|grading|(?:meta-?)?reviews?|reviewer comments?"
    r"|rejection)\b",
    re.I,
)
# A heading about how judging works, not a judgment of this work: "Review process", "Decision
# dates", "Grading rubric", "Design decisions", "How reviews are scored".
META = re.compile(
    r"\b(?:process|criteria|criterion|polic(?:y|ies)|rubrics?|dates?|deadlines?|guidelines?"
    r"|instructions|templates?|forms?|design|how|scor(?:e|ed|es|ing)|timeline|schedule)\b",
    re.I,
)
_HEADING = re.compile(r"^(?P<hashes>#{2,6})\s+(?P<title>.+?)\s*#*\s*$")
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
_FENCE = re.compile(r"^\s*(```|~~~)")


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
    lines = text.splitlines()
    heads: list[tuple[int, int, str]] = []
    fences = 0  # 1 inside a fenced block
    prose: list[str] = []  # each line, or "" when it is fenced
    for i, line in enumerate(lines):
        if _FENCE.match(line):
            fences ^= 1
            prose.append("")
            continue
        prose.append("" if fences else line)
        if not fences and (m := _HEADING.match(line)):
            heads.append((i, len(m["hashes"]), m["title"]))
    found = []
    for k, (i, level, title) in enumerate(heads):
        if not HARVESTED.search(title) or META.search(title):
            continue
        end = next((j for j, lv, _ in heads[k + 1 :] if lv <= level), None)
        found.append((title, i + 1, prose[i + 1 : end]))
    if whole and not found:
        found.append((whole, 1, prose))
    return found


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
        found.append(Finding("INFO", f"{count} harvested judgment(s), each with its lesson", ""))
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
