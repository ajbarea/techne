"""The skip list: course items the user has decided not to do. The sweep, the ledger and the
reminders all ask `reason()`, so a skipped item never prints as due and never gets a reminder.

schole.toml holds the list as an array of tables:

    [[skip]]
    course = "CISC.896*"        # glob on the course name the sweep prints, or the course code
    title = "Weekly Report*"    # glob on the item's title
    reason = "colloquium reports are not done"

    [[skip]]
    id = "123456:dropbox:7890"  # one item, by the key in its reminder line's marker
    reason = "optional bonus"

Globs are fnmatch patterns matched whole, ignoring case and runs of spaces. An item whose own
title says bonus, extra credit or optional is skipped with no entry.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from fnmatch import fnmatchcase

from schole import d2l

KEYS = {"id", "course", "title", "reason"}
ITEM_KEY = re.compile(r"\d+:(dropbox|quiz|discussion|event):\d+")
# Only the item's own name decides this: a passing "optional" in its instructions must never
# hide a graded item.
OPTIONAL = re.compile(r"\b(bonus|extra[- ]credit|optional)\b", re.I)
OPTIONAL_REASON = "optional by its title"
SHAPE = (
    'each [[skip]] entry takes reason = "...", and either id = "<course>:<kind>:<item>" '
    'or both course = "<glob>" and title = "<glob>"'
)


def _fold(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().casefold()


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
        pattern = _fold(self.course)
        return fnmatchcase(_fold(name), _fold(self.title)) and any(
            fnmatchcase(_fold(c), pattern) for c in (course.name, course.code)
        )


def parse(value: object) -> tuple[Rule, ...]:
    """The rules from schole.toml's `skip` value; ValueError naming the entry and the fix."""
    if not isinstance(value, list):
        raise ValueError(f"skip must be a list of [[skip]] tables; {SHAPE}.")
    rules = []
    for n, entry in enumerate(value, 1):
        where = f"skip entry {n}"
        if not isinstance(entry, dict):
            raise ValueError(f"{where} is {type(entry).__name__}, not a table; {SHAPE}.")
        unknown = sorted(set(entry) - KEYS)
        if unknown:
            raise ValueError(f"{where} has an unknown key {unknown[0]!r}; {SHAPE}.")
        bad = [k for k, v in entry.items() if not isinstance(v, str) or not v.strip()]
        if bad:
            raise ValueError(f"{where}: {bad[0]} must be a non-empty string; {SHAPE}.")
        if "reason" not in entry:
            raise ValueError(f"{where} has no reason; {SHAPE}.")
        has_id, globs = "id" in entry, {"course", "title"} & set(entry)
        if has_id and globs:
            raise ValueError(f"{where} gives both id and {sorted(globs)[0]}; {SHAPE}.")
        if not has_id and len(globs) < 2:
            missing = "an id" if not globs else f"a {({'course', 'title'} - globs).pop()}"
            raise ValueError(f"{where} needs {missing}; {SHAPE}.")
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


def reason(rules: tuple[Rule, ...], course: d2l.Course, key: str, name: str) -> str | None:
    """Why the item is skipped (the first matching entry's reason), or None to keep it."""
    for rule in rules:
        if rule.matches(course, key, name):
            return rule.reason
    return OPTIONAL_REASON if OPTIONAL.search(name) else None
