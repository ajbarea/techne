#!/usr/bin/env python3
"""Require a lesson for every review, decision or grade harvested beside a document.

Run with ``python lesson_link.py <dir>``. The latex gate imports it.

A paper keeps its venue's decisions in ``VENUE.md`` and an assignment keeps its grader's
comments in ``FEEDBACK.md``, beside the root source. Each heading there that names a
decision, feedback, a grade or reviews must hold a line ``Lesson: <slug>`` naming a lesson in
``_shared/lessons/`` (several joined by commas), or ``Lesson: none (<why no new class>)``.
Without it the next document repeats what the last one was marked down for.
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
HARVESTED = re.compile(r"\b(?:decision|feedback|grade[ds]?|grader|grading|reviews)\b", re.I)
_HEADING = re.compile(r"^(?P<hashes>#{2,6})\s+(?P<title>.+?)\s*#*\s*$")
_LESSON_LINE = re.compile(r"^\s*(?:[-*]\s+)?(?:\*\*)?Lesson:(?:\*\*)?\s*(?P<value>.*?)\s*$")
_NONE = re.compile(r"^none\s*\((?P<why>[^)]{10,})\)\.?$", re.I)
_SLUG = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_LESSON_HEADING = re.compile(r"^### (?P<slug>[a-z0-9]+(?:-[a-z0-9]+)*): ", re.M)
_FENCE = re.compile(r"^\s*(```|~~~)")


class Finding(NamedTuple):
    severity: str  # "BLOCK" or "INFO"
    message: str
    where: str


def known_slugs(lessons: pathlib.Path = LESSONS) -> set[str]:
    return {
        m["slug"]
        for path in sorted(lessons.glob("*.md"))
        for m in _LESSON_HEADING.finditer(path.read_text(encoding="utf-8"))
    }


def harvested_sections(text: str) -> list[tuple[str, int, list[str]]]:
    """(title, line number, body lines) for each heading that records an outside judgment.
    A section runs to the next heading of its level or above; fenced code is not a heading."""
    lines = text.splitlines()
    heads: list[tuple[int, int, str]] = []
    fenced = False
    for i, line in enumerate(lines):
        if _FENCE.match(line):
            fenced = not fenced
            continue
        if not fenced and (m := _HEADING.match(line)):
            heads.append((i, len(m["hashes"]), m["title"]))
    found = []
    for k, (i, level, title) in enumerate(heads):
        if not HARVESTED.search(title):
            continue
        end = next((j for j, lv, _ in heads[k + 1 :] if lv <= level), len(lines))
        found.append((title, i + 1, lines[i + 1 : end]))
    return found


def check_text(text: str, name: str, slugs: set[str]) -> list[Finding]:
    found = []
    for title, line, body in harvested_sections(text):
        where = f"{name}:{line}"
        values = [m["value"] for raw in body if (m := _LESSON_LINE.match(raw))]
        if not values:
            found.append(
                Finding(
                    "BLOCK",
                    f"'{title}' records an outside judgment with no `Lesson:` line; name the "
                    "lesson it taught (`/techne:lessons`) or write `Lesson: none (why)`",
                    where,
                )
            )
            continue
        for value in values:
            if _NONE.match(value):
                continue
            names = [v.strip() for v in value.split(",")]
            bad = [v for v in names if not _SLUG.match(v) or v not in slugs]
            if bad or not names:
                found.append(
                    Finding(
                        "BLOCK",
                        f"'{title}': `Lesson: {value}` names no lesson in _shared/lessons/ "
                        f"({', '.join(bad) or 'empty'}); a `none` needs a reason of 10 or more "
                        "characters in parentheses",
                        where,
                    )
                )
    return found


def check_dir(directory: pathlib.Path, lessons: pathlib.Path = LESSONS) -> list[Finding]:
    files = [directory / name for name in HARVEST_FILES if (directory / name).is_file()]
    if not files:
        return []
    slugs = known_slugs(lessons)
    found = []
    for path in files:
        found += check_text(path.read_text(encoding="utf-8", errors="replace"), path.name, slugs)
    if not found:
        count = sum(
            len(harvested_sections(p.read_text(encoding="utf-8", errors="replace"))) for p in files
        )
        found.append(Finding("INFO", f"{count} harvested judgment(s), each with its lesson", ""))
    return found


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("directory", type=pathlib.Path, help="the folder holding the root source")
    args = ap.parse_args()
    found = check_dir(args.directory)
    for f in found:
        print(f"{f.severity:<6} lessons  {f.message}  [{f.where}]")
    return 1 if any(f.severity == "BLOCK" for f in found) else 0


if __name__ == "__main__":
    sys.exit(main())
