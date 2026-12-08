"""The skip list: course items the user has decided not to do. The sweep, the ledger and the
reminders all ask `reason()`, so a skipped item never prints as due and never gets a reminder.

schole.toml holds the list as arrays of tables:

    [[skip]]
    course = "CISC.896*"        # glob on the course name the sweep prints, or the course code
    title = "Weekly Report*"    # glob on the item's title
    reason = "colloquium reports are not done"

    [[skip]]
    id = "123456:dropbox:7890"  # one item, by the key in its reminder line's marker
    reason = "optional bonus"

    [[keep]]                    # an item tagged optional that the user does want
    course = "CSCI.739*"
    title = "Optional: Paper review"
    reason = "doing this one"

Globs take `*` (any text) and `?` (one character), matched against the whole text, ignoring case
and runs of spaces; every other character is literal. An item whose title is tagged optional as
a whole (it starts with bonus, extra credit or optional, carries one of them alone in brackets,
such as "(bonus)", or ends with one after a colon or a spaced dash) is skipped with no entry,
unless a [[keep]] entry matches it. A title that only mentions a bonus part ("Homework 3 + bonus
problem", "Final (non-optional)") is never skipped by that rule.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache

from schole import d2l

KEYS = {"id", "course", "title", "reason"}
ITEM_KEY = re.compile(r"\d+:(dropbox|quiz|discussion|event):\d+")
# Only the item's own title decides this, and only a title tagged optional as a whole: a graded
# item that merely mentions a bonus part must never be hidden.
_WORD = r"(?:bonus|extra[- ]?credit|optional)"
_SEP = r"(?::|\s[\-\u2013\u2014])"  # a colon, or a dash with a space before it
OPTIONAL = re.compile(
    rf"^\W*{_WORD}\b"  # leads the title: "Bonus reading", "Optional: paper review"
    rf"|[(\[]\s*{_WORD}\s*[)\]]"  # alone in brackets: "Assignment 4 (bonus)"
    rf"|{_SEP}\s*{_WORD}\W*$",  # ends it after a separator: "Quiz 5 - Extra Credit"
    re.I,
)
OPTIONAL_REASON = "optional by its title"
SHAPE = (
    'each [[{0}]] entry takes reason = "...", and either id = "<course>:<kind>:<item>" '
    'or both course = "<glob>" and title = "<glob>"'
)


def _fold(text: str) -> str:
    return d2l._squash(text).casefold()


@lru_cache(maxsize=256)
def _glob(pattern: str) -> re.Pattern[str]:
    """`*` and `?` only; `[` and every other character match themselves."""
    parts = (".*" if ch == "*" else "." if ch == "?" else re.escape(ch) for ch in _fold(pattern))
    return re.compile("".join(parts), re.S)


@dataclass(frozen=True)
class Rule:
    reason: str
    id: str | None = None
    course: str | None = None
    title: str | None = None

    def matches(self, course: d2l.Course, key: str, name: str) -> bool:
        if self.id is not None:
            return key == self.id
        assert self.course is not None and self.title is not None
        pattern = _glob(self.course)
        return bool(_glob(self.title).fullmatch(_fold(name))) and any(
            pattern.fullmatch(_fold(c)) for c in (course.name, course.code)
        )


def parse(value: object, table: str = "skip") -> tuple[Rule, ...]:
    """The rules from schole.toml's `skip` (or `keep`) value; ValueError naming the entry and
    the fix."""
    shape = SHAPE.format(table)
    if not isinstance(value, list):
        raise ValueError(f"{table} must be a list of [[{table}]] tables; {shape}.")
    rules = []
    for n, entry in enumerate(value, 1):
        where = f"{table} entry {n}"
        if not isinstance(entry, dict):
            raise ValueError(f"{where} is {type(entry).__name__}, not a table; {shape}.")
        unknown = sorted(set(entry) - KEYS)
        if unknown:
            raise ValueError(f"{where} has an unknown key {unknown[0]!r}; {shape}.")
        bad = [k for k, v in entry.items() if not isinstance(v, str) or not v.strip()]
        if bad:
            raise ValueError(f"{where}: {bad[0]} must be a non-empty string; {shape}.")
        if "reason" not in entry:
            raise ValueError(f"{where} has no reason; {shape}.")
        has_id, globs = "id" in entry, {"course", "title"} & set(entry)
        if has_id and globs:
            raise ValueError(f"{where} gives both id and {sorted(globs)[0]}; {shape}.")
        if not has_id and len(globs) < 2:
            missing = "an id" if not globs else f"a {({'course', 'title'} - globs).pop()}"
            raise ValueError(f"{where} needs {missing}; {shape}.")
        if has_id and not ITEM_KEY.fullmatch(entry["id"].strip()):
            raise ValueError(
                f"{where}: id {entry['id']!r} is not an item key like 123456:dropbox:7890 "
                "(the key in a reminder line's <!-- schole:... --> marker)."
            )
        rules.append(
            Rule(
                entry["reason"].strip(),
                entry["id"].strip() if has_id else None,
                entry.get("course"),
                entry.get("title"),
            )
        )
    return tuple(rules)


@dataclass(frozen=True)
class Lists:
    skip: tuple[Rule, ...] = ()
    keep: tuple[Rule, ...] = ()


EMPTY = Lists()


def reason(lists: Lists, course: d2l.Course, key: str, name: str) -> str | None:
    """Why the item is skipped (the first matching [[skip]] entry's reason, else the optional
    tag in its title unless a [[keep]] entry matches), or None to keep it."""
    for rule in lists.skip:
        if rule.matches(course, key, name):
            return rule.reason
    if not OPTIONAL.search(name) or any(r.matches(course, key, name) for r in lists.keep):
        return None
    return OPTIONAL_REASON
