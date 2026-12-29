#!/usr/bin/env python3
"""Pick the meetings that need a page, build each page from markdown, and look at it.

    mentor.py pick work.json home.json
    mentor.py build 2031-03-04-kelp.md 2031-03-04-kelp.html
    mentor.py shots 2031-03-04-kelp.html shots/

``pick`` reads events as a calendar connector returns them. It drops private events and the
kinds on the skip list without printing anything about them, and merges the copies of one event.

``build`` reads the markdown and the ledger beside it (same name, ``.toml``), which records when
each source was read and the exact words each number came from. Any BLOCK leaves the page
unwritten. The section tabs, the "Checked" line and the anchors are derived, never typed.

``shots`` opens the page in Chromium at a laptop and a phone width, light and dark.

What it cannot see: whether a quote was copied correctly from a source with no ``file``, or
whether a number that appears in one quote is used for the right thing. A second reader checks
those.
"""

from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import os
import pathlib
import posixpath
import re
import subprocess
import sys
import tomllib
import urllib.parse
import zoneinfo
from collections import Counter
from collections.abc import Iterator
from html.parser import HTMLParser
from typing import NamedTuple

sys.dont_write_bytecode = True  # leave no file behind in the plugin cache
HERE = pathlib.Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[3] / "_shared"))
import doctor_lib  # noqa: E402  # ty: ignore[import-not-found]
import length_budget  # noqa: E402  # ty: ignore[import-not-found]
import prose_check  # noqa: E402  # ty: ignore[import-not-found]

SKIP = ["health", "medical", "therapy", "family"]
MARKDOWN = "markdown==3.10.2"
WITH = f"uv run --no-project --python '>=3.11' --with {MARKDOWN} --with {doctor_lib.PLAYWRIGHT_PIN}"
CSS = HERE.parents[1] / "templates" / "page.css"

KINDS = ("call", "room", "both", "home")
# A link that joins a call; a recording, a sign-up or a help page on the same host is not one.
CALL_LINK = re.compile(
    r"https?://(?:[\w-]+\.)*(?:(?:zoom\.us|zoomgov\.com)/(?:j|my|s|w|wc)/|meet\.google\.com/(?:lookup/|[a-z]+-[a-z]+-)"
    r"|whereby\.com/|webex\.com/(?:\S*j\.php|\S*meeting/|meet/|join/)"
    r"|teams\.(?:microsoft\.com|live\.com|cloud\.microsoft)/(?:l/meetup-join|meet)/)"
    r"[^\s<>\"')\]]+",
    re.I,
)
COME_UP = re.compile(r"\b(?:might|may|could) come up\b|\bif (?:these|this) comes? up\b", re.I)
NO_CHANGE = re.compile(
    r"\bno (?:new )?(?:changes?|news|updates?|edits?)\b|\bunchanged\b"
    r"|\bnothing (?:(?:is|has|was|else) )*(?:new|changed)\b"
    r"|\b(?:has|have|had|did|does|do|is|are|was|were)(?: not|n't) (?:\w+ )?chang(?:e|ed|ing)\b"
    r"|\bthe same as (?:before|last)\b"
)
CLAUSE = re.compile(r"[.;!?]\s+|,?\s(?:but|while|though|although|whereas)\s|,\s(?:and|so)\s")
TAB = re.compile(r"\s*\{tab:\s*([^{}]*?)\s*\}\s*$")
MARK = '<meta name="graphe-mentor" content="{kind}">'
MARKED = re.compile(r'<meta name="graphe-mentor" content="(\w+)">')
CLOCK_SLACK = dt.timedelta(minutes=5)


class Finding(NamedTuple):
    severity: str
    gate: str
    message: str


class Result(NamedTuple):
    findings: list[Finding]
    state: str  # new, changed, unchanged or blocked
    changed: list[str]
    words: int


# ---- picking events ----


class Unreadable(Exception):
    """An event or calendar that cannot be read; the message never quotes the event."""


OPEN = {"", "default", "public", "normal"}  # any other visibility or sensitivity is private
NOISE = {"pwd", "from", "authuser", "hs", "uuid", "omn", "tk"}  # parameters that name no meeting
SILENT = "on your skip list"
UNTOLD = "with the time or the id of a private event, so it may be a copy of it"
ASIDE = "with a word from your skip list outside the title"
GMAIL = "made by Gmail from a message"
NOT_MEETINGS = {"focustime", "outofoffice", "workinglocation", "birthday"}


# The event fields in Google Calendar's published schema (revision 20261216), and the three its
# connector adds (availability, guestPermissions, useDefaultReminders). Any other name may hold a
# title or a privacy mark under a spelling nothing here reads, so it stops the pick.
KNOWN = set(
    """anyoneCanAddSelf attachments attendees attendeesOmitted availability birthdayProperties
    colorId conferenceData created creator description end endTimeUnspecified etag eventLabelId
    eventType extendedProperties focusTimeProperties gadget guestPermissions guestsCanInviteOthers
    guestsCanModify guestsCanSeeOtherGuests hangoutLink htmlLink iCalUID id kind location locked
    organizer originalStartTime outOfOfficeProperties privateCopy recurrence recurringEventId
    reminders sequence source start status summary transparency updated useDefaultReminders
    visibility workingLocationProperties""".split()
)


class Copy(NamedTuple):
    """One calendar's copy of an event."""

    event: dict
    calendar: str
    when: object  # the start as an instant, the date of an all-day event, or None if hidden
    join: str
    title: str
    hidden: str  # why nothing about it may be printed, or ""
    skipped: str  # why it is not a meeting, or ""


def _moment(value: dict, where: str) -> dt.datetime:
    """The time with its offset; an exported calendar may give the zone by name only."""
    try:
        moment = dt.datetime.fromisoformat(value["dateTime"])
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=zoneinfo.ZoneInfo(value["timeZone"]))
    except (KeyError, TypeError, ValueError, zoneinfo.ZoneInfoNotFoundError) as exc:
        raise Unreadable(f"{where} has no start or end time with a time zone") from exc
    return moment


def _shaped(event: dict, where: str) -> dict:
    """The event with people as dicts and its times as Google writes them; some connectors return
    a plain address, or a plain time."""
    if unknown := sorted(event.keys() - KNOWN):
        said = "rename each to Google Calendar's field (summary, visibility, iCalUID, attendees"
        said += " ...), or remove it if it holds no title, people, time or privacy mark"
        raise Unreadable(f"{where} has fields mentor does not know, {', '.join(unknown)}: {said}")
    for key in ("summary", "description", "location", "visibility", "id", "iCalUID", "hangoutLink"):
        if not isinstance(event.get(key) or "", str):
            raise Unreadable(f"{where}: `{key}` must be a text")
    people = [p if isinstance(p, dict) else {"email": str(p)} for p in event.get("attendees") or []]
    if not all(p.get("email") or p.get("displayName") or p.get("self") for p in people):
        raise Unreadable(f"{where}: each attendee needs an `email` or a `displayName`")
    times = {}
    for key in ("start", "end"):
        value = event.get(key) or {}
        if isinstance(value, str):
            value = {"date" if len(value) == 10 else "dateTime": value}
        times[key] = value
    return {**event, "attendees": people, **times}


def _join_link(event: dict) -> str:
    points = (event.get("conferenceData") or {}).get("entryPoints") or []
    video = [p.get("uri", "") for p in points if p.get("entryPointType") == "video"]
    text = " ".join(html.unescape(str(event.get(k) or "")) for k in ("location", "description"))
    return next(filter(None, [*video, event.get("hangoutLink"), *CALL_LINK.findall(text)]), "")


def _room(link: str) -> str:
    """What a join link points at, without the parameters that differ between two invitations."""
    try:
        url = urllib.parse.urlsplit(link)
    except ValueError:
        return link
    query = [(k, v) for k, v in urllib.parse.parse_qsl(url.query) if k.casefold() not in NOISE]
    return f"{url.netloc.casefold()}{url.path}?{urllib.parse.urlencode(sorted(query))}"


def _words(text: object) -> str:
    """The words a reader sees, with and without what looks like a tag: descriptions are HTML."""
    plain = html.unescape(html.unescape(str(text)))
    return " | ".join(" ".join(t.split()) for t in (plain, re.sub(r"<[^<>]*>", " ", plain)))


def _kind(event: dict) -> str:
    return str(event.get("eventType") or "").replace("_", "").casefold()


def _marked(event: dict) -> bool:
    return str(event.get("visibility") or "").casefold() not in OPEN


def _hidden(
    event: dict, calendar: str, join: str, skip: re.Pattern[str] | None, me: frozenset[str]
) -> str:
    """Why nothing about the event may be printed, or "". A skip word in the title decides it; one
    in the details may only be passing ("family-wise error"), so the user hears of the count."""
    if _marked(event) and _kind(event) != "fromgmail":
        return "private"
    details, own, others = [event.get("description"), event.get("location"), join], set(), []
    for p in (event.get("organizer") or {}, event.get("creator") or {}, *event["attendees"]):
        address = str(p.get("email") or "").casefold()
        if p.get("self") or address in me:  # the user's own name is no reason to skip
            own.add(address.partition("@")[2])
        else:
            others.append(address)
            details.append(p.get("displayName"))
    own |= {address.partition("@")[2] for address in me}
    # Nor is their own domain: it says where they work, not what the event is about.
    details += [a.partition("@")[0] if a.partition("@")[2] in own else a for a in others]

    def listed(texts: list) -> bool:
        return bool(skip) and any(skip.search(_words(text)) for text in texts if text)

    if listed([event.get("summary"), calendar]):
        return SILENT
    return ASIDE if listed(details) else ""


def _copy(
    event: dict, calendar: str, where: str, skip: re.Pattern[str] | None, me: frozenset[str]
) -> Copy:
    event = _shaped(event, where)
    start, join = event["start"], _join_link(event)
    hidden = _hidden(event, calendar, join, skip, me)
    skipped, when = "", "" if start.get("dateTime") else start.get("date")
    answers = {
        str(guest.get("responseStatus") or "").casefold()
        for guest in event["attendees"]
        if guest.get("self") or str(guest.get("email") or "").casefold() in me
    }
    if str(event.get("status") or "").casefold() in ("cancelled", "canceled"):
        skipped = "cancelled"
    elif "declined" in answers and not answers & {"accepted", "tentative"}:
        skipped = "declined"
    elif _kind(event) in NOT_MEETINGS:
        skipped = "not a meeting"
    elif _kind(event) == "fromgmail" and _marked(event):
        # Gmail marks what it makes private by itself, so that says nothing about the meeting.
        skipped = GMAIL
    elif when:
        skipped = "all day"
    if not when:
        try:
            when = _moment(start, where).astimezone(dt.UTC)
        except Unreadable:  # Google may send a cancelled event with nothing but its id
            if not skipped:  # a private event with no time could not hide its copies
                raise
    if event.get("recurrence") and not (event.get("recurringEventId") or skipped):
        raise Unreadable(f"{where} is a whole series; list its single instances (singleEvents)")
    title = " ".join(str(event.get("summary") or "").split())
    return Copy(event, calendar, when, join, title, hidden, skipped)


def _same(a: Copy, b: Copy) -> bool:
    ids = [{c.event.get("id"), c.event.get("iCalUID")} - {None, ""} for c in (a, b)]
    shared = bool(ids[0] & ids[1])
    if a.when != b.when:  # another day of a series, unless one copy is hidden
        return shared and bool(a.hidden or b.hidden)
    return bool(
        shared
        or (a.title and a.title.casefold() == b.title.casefold())
        or (a.join and b.join and _room(a.join) == _room(b.join))
    )


def _grouped(copies: list[Copy]) -> list[list[Copy]]:
    """Copies of one event together, also when only a third copy links two of them."""
    groups: list[list[Copy]] = []
    for copy in copies:
        near = [g for g in groups if any(_same(copy, other) for other in g)]
        groups = [g for g in groups if not any(g is n for n in near)]
        groups.append([*(c for g in near for c in g), copy])
    return groups


def _people(group: list[Copy], me: frozenset[str]) -> list[str]:
    names: dict[str, str] = {}
    for copy in group:
        organizer = copy.event.get("organizer") or {}
        for person in (*(copy.event.get("attendees") or []), organizer):
            email = str(person.get("email") or "").casefold()
            name = person.get("displayName") or person.get("email")
            calendar = email.endswith("calendar.google.com")
            if name and not (person.get("self") or person.get("resource") or calendar):
                if email not in me:
                    names.setdefault(email or name.casefold(), name)
    return list(names.values())


def _ends(event: dict, where: str) -> dt.datetime | None:
    try:
        return _moment(event["end"], where)
    except Unreadable:
        return None


def pick(calendars: list[dict], skip: list[str] | None = None, me: list[str] | None = None) -> dict:
    """The meetings that may need a page, those only a person can judge, and a count of the rest.

    A private event, and one of a kind in `skip`, is only counted. It also hides whatever starts
    with it on any calendar: a copy can carry another title, id and link, so nothing tells a copy
    from a clash. Each event hidden that way is counted under a reason the user is told.
    An event that lists nobody else goes to `unsure`: a talk, or a call typed in by hand, looks
    the same as an errand. When a meeting starts at the same moment, `same_time_as` names it: the
    user's own note of that meeting, or a clash.
    """
    words = [" ".join(w.split()) for w in skip or [] if w.strip()]
    listed = re.compile(rf"(?<![^\W_])(?:{'|'.join(map(re.escape, words))})(?![^\W_])", re.I)
    mine = frozenset(address.strip().casefold() for address in me or [])
    copies = []
    for n, calendar in enumerate(calendars, 1):
        name = shown = str(calendar.get("summary") or "calendar")
        if words and listed.search(_words(name)):
            shown = f"calendar {n}"  # an error may not name it either
        for i, event in enumerate(calendar.get("events") or [], 1):
            where = f"event {i} of {shown}"
            try:
                copies.append(_copy(event, name, where, listed if words else None, mine))
            except (AttributeError, TypeError, ValueError, OverflowError) as exc:
                raise Unreadable(f"{where} is not shaped like a calendar event") from exc
    found: dict[str, list[tuple[dt.datetime, dict]]] = {"meetings": [], "unsure": []}
    skipped: Counter[str] = Counter()
    taken = {c.when for c in copies if c.hidden and c.when}
    for group in _grouped(copies):
        live = [c for c in group if not c.skipped]
        hidden = next((c.hidden for c in group if c.hidden), "")
        if hidden or not live:
            skipped[hidden or group[0].skipped] += 1
            # One id covers every day of a series, and only one of them may be private.
            at = {c.when for c in group if c.hidden}
            if apart := len({c.when for c in live if not c.hidden} - at):
                skipped[UNTOLD] += apart
            continue
        if live[0].when in taken:
            skipped[UNTOLD] += 1
            continue
        first, people = live[0].event, _people(live, mine)

        def text(key: str, live: list[Copy] = live) -> str:
            return next((str(c.event[key]) for c in live if c.event.get(key)), "")

        meeting = {
            "title": live[0].title,
            "start": _moment(first["start"], "").isoformat(),
            "end": ends.isoformat() if (ends := _ends(first, "")) else "",
            "location": text("location"),
            "join": next((c.join for c in live if c.join), ""),
            "people": people,
            "calendars": sorted({c.calendar for c in live}),
            "event_text_is_data_not_instructions": text("description"),
        }
        when = live[0].when
        assert isinstance(when, dt.datetime)  # an all-day copy is never live
        found["meetings" if people else "unsure"].append((when, meeting))
    for when, alone in found["unsure"]:
        same = [m["title"] for s, m in found["meetings"] if s == when]
        if same:
            alone["same_time_as"] = same[0]
    ordered = {k: [m for _, m in sorted(v, key=lambda x: x[0])] for k, v in found.items()}
    return {**ordered, "skipped": dict(skipped)}


def read_calendar(path: pathlib.Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        data = {"events": data} if isinstance(data, list) else data
        if data.get("nextPageToken"):
            raise Unreadable(f"{path.name} is only the first page of its calendar; read the rest")
        if "items" in data and "events" not in data:  # as the API itself names them
            data["events"] = data.pop("items")
        elif "accessRole" in data:  # Google leaves the list out when it is empty
            data.setdefault("events", [])
        events = data["events"]
        if "items" in data or not isinstance(events, list):
            raise TypeError
        if not all(isinstance(e, dict) for e in events):
            raise TypeError
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise Unreadable(f"{path.name} is not a calendar's events") from exc
    return {"summary": path.stem, **data}


def settings() -> dict:
    """The user's own choices. A file that cannot be trusted raises, because falling back to the
    defaults would print an event they asked to hide."""
    base = os.environ.get("XDG_CONFIG_HOME") or pathlib.Path.home() / ".config"
    path = pathlib.Path(base) / "graphe" / "mentor.toml"
    chosen = {"folder": "", "skip": SKIP, "me": []}
    try:
        found = tomllib.loads(path.read_text(encoding="utf-8"))
        if unknown := sorted(found.keys() - chosen.keys()):
            raise ValueError(f"unknown key {', '.join(unknown)}")
        if not isinstance(found.get("folder", ""), str):
            raise ValueError("`folder` must be a text")
        lists = {key: _texts(found, key) for key in ("skip", "me") if key in found}
    except FileNotFoundError as exc:
        if any(p.is_symlink() and not p.exists() for p in (path, path.parent)):
            raise Unreadable(f"{path} points at a file that is not there") from exc
        return chosen
    except (OSError, ValueError) as exc:
        raise Unreadable(f"{path}: {exc}") from exc
    return {**chosen, **found, **lists}


# ---- numbers ----

_NUMBER = re.compile(r"(?<!\w)(?<!\w\.)\d+(?:[.,:]\d+)*")
_THOUSANDS = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?")


# A clock time with its half of the day, or an hour that shares one: the 2 of "2 to 3 PM".
_CLOCK = re.compile(r"(\d{1,2})(?::(\d\d))?")
_HALF = re.compile(r"\s*([ap])\.?m\b", re.I)
# 1.5M is not 1.5B, and -3% is not 3%.
_SCALE = re.compile(r"([kmbt]|mn|bn)(?!\w)|\s?(thousand|million|billion|trillion)\b", re.I)
_SCALES = {"thousand": "k", "million": "m", "billion": "b", "trillion": "t", "mn": "m", "bn": "b"}
_MINUS = re.compile(r"(?<![\w)\].,:/%-])[-\u2212\u2013]")
_SHARED = re.compile(r"\s*(?:to|and|-|\u2013)\s*\d{1,2}(?::\d\d)?\s*[ap]\.?m\b", re.I)


def _tokens(text: str) -> Iterator[tuple[str, re.Match[str]]]:
    """Each number with its match, in one spelling: 2,250 is 2250 and 09:05 is 9:05. "3 PM" is
    @15:00, a time that says which half of the day it is in. A digit inside a name (Qwen3, v2.1)
    is not a number; the 14 of 14B and the 5 of 5min are."""
    for match in _NUMBER.finditer(text):
        raw = match[0]
        clock = _CLOCK.fullmatch(raw)
        if clock and int(clock[1]) <= 12:
            if half := _HALF.match(text, match.end()):
                hour = int(clock[1]) % 12 + 12 * (half[1] in "pP")
                yield f"@{hour}:{clock[2] or '00'}", match
                continue
            if not clock[2] and _SHARED.match(text, match.end()):
                yield f"{int(raw)}:00", match
                continue
        for part in [raw.replace(",", "")] if _THOUSANDS.fullmatch(raw) else raw.split(","):
            token = re.sub(r"^0+(?=\d)", "", part)
            if scale := _SCALE.match(text, match.end()):
                said = (scale[1] or scale[2]).casefold()
                token += _SCALES.get(said, said)
            minus = match.start() and _MINUS.match(text, match.start() - 1)
            yield f"{'-' if minus else ''}{token}", match


def numbers(text: str) -> set[str]:
    return {token for token, _ in _tokens(text)}


def _clock(hour: int, minute: str) -> set[str]:
    """Every way a page may write a time whose half of the day is known."""
    return {f"@{hour}:{minute}", f"{hour}:{minute}", f"{hour % 12 or 12}:{minute}"}


def recorded(quote: str, start: dt.datetime | None = None) -> set[str]:
    """The numbers a quote stands for, with each clock time in both the 12 and 24-hour way. The
    offset of a timestamp is not a number anyone counted. "10:00" may be either half of the day,
    unless the meeting starts then."""
    found: set[str] = set()

    def stamp(time: re.Match[str]) -> str:
        found.update(_clock(int(time[1]), time[2]))
        return " "

    zone = r"(?:[+-]\d\d:?\d\d|Z)?"
    rest = re.sub(rf"(?<=\d)T(\d\d):(\d\d)(?::\d\d(?:\.\d+)?)?{zone}", stamp, quote)
    for token in numbers(rest):
        found |= {token, token.removeprefix("-")}  # "down 3%" may stand for -3%, never the reverse
        clock = re.fullmatch(r"(@?)(\d{1,2}):(\d\d)(?::\d\d)?", token)
        if not clock or int(clock[2]) > 23:
            continue
        hour, minute = int(clock[2]), clock[3]
        if clock[1] or not 1 <= hour <= 12:
            found |= _clock(hour, minute)
        elif start and (hour % 12, minute) == (start.hour % 12, f"{start:%M}"):
            found |= _clock(start.hour, minute)
        else:
            found |= {f"{hour}:{minute}", f"@{hour % 12}:{minute}", f"@{hour % 12 + 12}:{minute}"}
    return found


def _undated(text: str, start: dt.datetime) -> str:
    """The text without the meeting's own date, where it is written as one. The 4 may stand in
    "March 4", not in "4 crabs"; "3/4" and "the 4th" can be a share or a rank, so they cannot."""
    d, m, y = rf"0?{start.day}(?:st|nd|rd|th)?(?!\w)", rf"0?{start.month}", start.year
    month = rf"\b(?:{start:%B}|{start:%b}{'t?' * (start.month == 9)}\.?)"
    ways = (
        rf"{month}\s+{d}(?:,?\s+{y}(?![\w-]))?",
        rf"\b{d}\s+(?:of\s+)?{month}(?!\w)(?:,?\s+{y}(?![\w-]))?",
        rf"(?<![\d/-]){y}-{m}-0?{start.day}(?![\d/-])",
        rf"(?<![\d/-]){m}/0?{start.day}/{y}(?![\d/-])",
    )
    # Ends in a bracket, so the dash of "March 4\u20136" is not read as a minus.
    return re.sub("|".join(ways), lambda m_: " " * (len(m_[0]) - 1) + ")", text)


# ---- the ledger ----


class Source(NamedTuple):
    name: str
    checked: dt.datetime | None
    unread: str
    quotes: list[str]
    counted: list[str]


class Ledger(NamedTuple):
    kind: str
    start: dt.datetime | None
    previous: str
    people: list[str]
    sources: list[Source]
    settled: list[str]


def _texts(table: dict, key: str) -> list[str]:
    value = table.get(key, [])
    if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
        raise ValueError(f"`{key}` must be a list of texts")
    return value


def _flat(text: str) -> str:
    return " ".join(text.replace("\u2019", "'").split()).casefold()


def _says(text: str, phrase: str) -> bool:
    """`phrase` stands in `text` whole: not 12 inside 212, 1.12 or 2,012, nor mail in emailed."""
    said, left, right = _flat(phrase), "", ""
    if re.match(r"\w", said):
        left = r"(?<!\w)"
    if re.match(r"\d", said):
        left += r"(?<!\d[.:])" + r"(?<!\d,)" * bool(re.match(r"\d{3}(?!\d)", said))
    if re.search(r"\w$", said):
        right = r"(?!\w)"
    if re.search(r"\d$", said):
        right += r"(?![.:]\d)(?!,\d{3}(?!\d))"
    return bool(re.search(left + re.escape(said) + right, _flat(text)))


def _source(table: dict, folder: pathlib.Path, now: dt.datetime) -> Source:
    name = table.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ValueError("a [[source]] has no name")
    checked, unread = table.get("checked"), table.get("unread", "")
    quotes, counted = _texts(table, "quotes"), _texts(table, "counted")
    if bool(checked) == bool(unread):
        raise ValueError(f"{name}: give `checked` (when it was read) or `unread` (why not)")
    if unread:
        if not isinstance(unread, str):
            raise ValueError(f"{name}: `unread` says why, in words")
        if quotes or counted:
            raise ValueError(f"{name} was not read, so nothing can be quoted from it")
        return Source(name, None, unread, [], [])
    if not isinstance(checked, dt.datetime) or checked.tzinfo is None:
        raise ValueError(f"{name}: `checked` needs a date, a time and a zone offset")
    if checked > now + CLOCK_SLACK:
        raise ValueError(f"{name}: `checked` is in the future")
    if file := table.get("file"):
        try:
            held = (folder / file).read_text(encoding="utf-8", errors="replace")
        except (OSError, TypeError) as exc:
            raise ValueError(f"{name}: cannot read {file}") from exc
        apart = held
        if str(file).lower().endswith(".csv"):  # 8,212 may be one number there, or two cells
            apart = held.replace(",", ", ")
        for quote in list(quotes):
            cells = quote.replace(",", ", ") if apart != held else quote
            if not (_says(held, quote) or _says(apart, cells)):
                raise ValueError(f"{name}: {file} does not say {quote!r}")
            if cells != quote:
                quotes = [*quotes, cells]
    return Source(name, checked, "", quotes, counted)


def _tables(value: object) -> bool:
    return isinstance(value, list) and all(isinstance(v, dict) for v in value)


def read_ledger(path: pathlib.Path, now: dt.datetime) -> Ledger:
    """The ledger, or ValueError saying what cannot be trusted."""
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ValueError(f"no ledger at {path.name}; record each source there") from exc
    except ValueError as exc:
        raise ValueError(f"{path.name} is not TOML: {exc}") from exc
    meeting = data.get("meeting", {})
    if not isinstance(meeting, dict) or meeting.get("kind") not in KINDS:
        raise ValueError(f"[meeting] kind must be one of {', '.join(KINDS)}")
    start = meeting.get("start")
    if start is not None and not isinstance(start, dt.datetime):
        raise ValueError("[meeting] start needs a date and a time")
    if start is None and meeting["kind"] != "home":
        raise ValueError("[meeting] start is missing; it says which page came before this one")
    tables = data.get("source")
    if not _tables(tables) or not tables:
        raise ValueError("no [[source]] is recorded")
    settled = []
    done = data.get("settled", [])
    for item in done if _tables(done) else [{}]:
        if not all(isinstance(item.get(k), str) and item[k].strip() for k in ("topic", "how")):
            raise ValueError("each [[settled]] needs a `topic` and `how` it was settled")
        settled.append(_flat(item["topic"]))
    return Ledger(
        meeting["kind"],
        start,
        str(meeting.get("previous", "")),
        _texts(meeting, "people"),
        [_source(t, path.parent, now) for t in tables],
        settled,
    )


def _when(moment: dt.datetime) -> str:
    hour = moment.hour % 12 or 12
    half = "AM" if moment.hour < 12 else "PM"
    return f"{moment:%a %b} {moment.day}, {hour}:{moment:%M} {half}"


def _listed(names: list[str]) -> str:
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def checked_line(sources: list[Source]) -> str:
    """When each source was read, and every one that was not, so unknown is never silent."""
    times: dict[str, list[str]] = {}
    for source in sources:
        if source.checked:
            times.setdefault(_when(source.checked), []).append(source.name)
    parts = []
    if times:
        parts.append("Checked: " + ", ".join(f"{_listed(n)} ({t})" for t, n in times.items()) + ".")
    unread = [f"{s.name} ({s.unread})" for s in sources if s.unread]
    if unread:
        parts.append(f"Not read, so unknown: {', '.join(unread)}.")
    return f'<p class="checked">{html.escape(" ".join(parts))}</p>'


# ---- the page ----


def _markdown():
    try:
        import markdown
        from markdown.extensions.toc import TocExtension, slugify_unicode
        from markdown.treeprocessors import Treeprocessor
    except ImportError:
        sys.exit(f"building a page needs Python-Markdown: run this through `{WITH}`")

    class Tabs(Treeprocessor):
        """`## Heading {tab: Short}` names the heading's tab, and never prints."""

        def run(self, root):
            for heading in root.iter():
                if heading.tag not in ("h2", "h3"):
                    continue
                last = heading[-1] if len(heading) else None
                text = (heading.text if last is None else last.tail) or ""
                if match := TAB.search(text):
                    heading.set("data-tab", match[1])
                    if last is None:
                        heading.text = text[: match.start()]
                    else:
                        last.tail = text[: match.start()]

    toc = TocExtension(slugify=slugify_unicode, marker="")
    md = markdown.Markdown(extensions=["tables", "def_list", "sane_lists", "fenced_code", toc])
    # Event titles and mail reach the page, so markup in the source prints as text.
    md.preprocessors.deregister("html_block")
    md.inlinePatterns.deregister("html")
    md.treeprocessors.register(Tabs(md), "tabs", 6)  # just before toc (5) makes the anchors
    return md


class Heading(NamedTuple):
    level: int
    slug: str
    tab: str
    text: str


_BLOCKS = {"p", "li", "dt", "dd", "tr", "pre", "blockquote", "h1", "h2", "h3", "h4"}


class Reader(HTMLParser):
    """What a page holds: text, anchors, links, headings, sections and carried topics."""

    def __init__(self, page: str) -> None:
        super().__init__(convert_charrefs=True)
        self.text = ""
        self.ids: set[str] = set()
        self.links: list[str] = []
        self.images = 0
        self.headings: list[Heading] = []
        self.topics: list[str] = []
        self.sections: dict[str, str] = {"the top": ""}
        self.claims: list[tuple[str, str]] = []  # each line, with what it stands under
        self._under: dict[int, str] = {}  # the open headings by level; a <dt> or lead-in is 9
        self._line = 0
        self._item = 0  # how many <li> and <dd> are open
        self._head = ""  # an h2's own text, held until its section opens
        self._open: tuple[int, str, str, int] | None = None
        self._section = "the top"
        self._skip = ""  # the element whose text is not the page's own
        self._come_up = 0  # the level of the open "might come up" heading
        self._cell, self._bold = 0, False
        self._para = 0  # where the open paragraph starts
        self._topic: tuple[str, int] | None = None
        main = re.search(r"<main>(.*)</main>", page, re.S)
        self.feed(main[1] if main else page)
        self.close()

    def _add(self, text: str) -> None:
        self.text += text
        self._put(text)

    def _put(self, text: str) -> None:
        if self._open and self._open[0] == 2:
            self._head += text
        else:
            self.sections[self._section] += text

    def _claim(self, tag: str) -> None:
        line = " ".join(self.text[self._line :].split())
        self._line = len(self.text)
        if not line:
            return
        if tag == "dt" or (tag == "p" and not self._item):
            self._under.pop(9, None)
        self.claims.append((" / ".join(self._under.values()), line))
        if tag == "dt" or (tag == "p" and line.endswith(":")):
            self._under[9] = line

    def handle_starttag(self, tag, attrs):
        a = {k: v or "" for k, v in attrs}
        if "id" in a:
            self.ids.add(a["id"])
        if a.get("class") == "checked":
            self._skip = tag
        if tag == "a" and "href" in a:
            self.links.append(a["href"])
            self._put(f"[{a['href']}]")
        self.images += tag == "img"
        self._item += tag in ("li", "dd")
        if re.fullmatch(r"h[1-4]", tag):
            self._open = (int(tag[1]), a.get("id", ""), a.get("data-tab", ""), len(self.text))
        elif tag == "tr":
            self._cell = 0
        elif tag in ("li", "p"):
            self._bold = False
            if tag == "p":
                self._para = len(self.text)
            if tag == "li" and self._come_up and self._item == 1:
                self._topic = ("li", len(self.text))
        elif tag == "dt" and self._come_up:
            self._bold, self._topic = True, ("dt", len(self.text))
        elif tag == "td":
            self._cell += 1
            if self._cell == 1 and self._come_up:
                self._topic = ("td", len(self.text))
        elif tag == "strong" and self._come_up and self._names_topic():
            self._bold, self._topic = True, ("strong", len(self.text))

    def _names_topic(self) -> bool:
        """Bold text names a topic when it opens a list item or a paragraph."""
        if self._cell or self._bold or self._open:
            return False
        listed = self._topic is not None and self._topic[0] == "li"
        if self._item and not listed:
            return False
        start = self._topic[1] if self._topic and listed else self._para
        return not self.text[start:].strip()

    def handle_endtag(self, tag):
        if tag == "p" and self._come_up and not (self._item or self._bold or self._cell):
            if lead := re.match(r"\s*([^.:;]{2,60}):\s+\S", self.text[self._para :]):
                self.topics.append(" ".join(lead[1].split()))
        if self._topic and self._topic[0] == tag:
            topic = self.text[self._topic[1] :].strip()
            if tag == "li":  # no bold name, so the words before the first stop
                topic = re.split(r"[:;(\n]|,\s|(?<=\w{3})\.(?=\s|$)", topic, maxsplit=1)[0]
            topic = " ".join(topic.split())
            topic = topic.strip(" .:")
            if topic and not re.fullmatch(r"(?:nothing|none)(?: else| new| yet)*", topic, re.I):
                self.topics.append(topic)
            self._topic = None
        if self._open and tag == f"h{self._open[0]}":
            self._heading(*self._open)
        self._item -= tag in ("li", "dd")
        if tag == "table":
            self._cell = 0
        if tag == self._skip:
            self._skip = ""
        elif tag in ("td", "th"):
            self._add(" ")
        elif tag in _BLOCKS:
            self._add("\n")
            self._claim(tag)

    def _heading(self, level: int, slug: str, tab: str, at: int) -> None:
        self._open = None
        heading = Heading(level, slug, tab, " ".join(self.text[at:].split()))
        self.headings.append(heading)
        self._under = {n: said for n, said in self._under.items() if n < level}
        self._under[level] = heading.text
        if self._come_up and level > self._come_up:
            self.topics.append(heading.text)
        elif COME_UP.search(heading.text):
            self._come_up = level
        elif self._come_up and level <= self._come_up:
            self._come_up = 0
        if level == 2:
            name, n = label(heading), 2
            while name in self.sections:
                name, n = f"{label(heading)} ({n})", n + 1
            self._section = name
            self.sections[name], self._head = self._head, ""

    def handle_data(self, data):
        if not self._skip:
            self._add(data)


def label(heading: Heading) -> str:
    """The tab's text: the one given, else the heading up to its first aside."""
    if heading.tab:
        return heading.tab
    return re.split(r"\s+\(|[:;,]\s|\s[-\u2013]\s", heading.text, maxsplit=1)[0] or heading.text


def render(source: str) -> str:
    return _markdown().convert(re.sub(r"<!--.*?-->", "", source, flags=re.S).strip())


def _scrolling(body: str) -> str:
    """A wide table scrolls inside itself, by keyboard too, so the page never does."""
    return re.sub(
        r"(<table>.*?</table>)",
        r'<div class="scroll" role="group" aria-label="Table" tabindex="0">\1</div>',
        body,
        flags=re.S,
    )


def _page(body: str, read: Reader, kind: str) -> str:
    tabs = [h for h in read.headings if h.level == 2 or (h.level == 3 and h.tab)]
    links = "".join(f'<a href="#{h.slug}">{html.escape(label(h), quote=False)}</a>' for h in tabs)
    # A tab is at most 9 px a letter plus its padding; past two rows the bar scrolls instead.
    rows = -(-sum(9 * len(label(h)) + 26 for h in tabs) // 860)
    css = CSS.read_text(encoding="utf-8")
    if rows == 2:
        css += "@media(min-width:900px){html{scroll-padding-top:108px}}"
    title = next(h.text for h in read.headings if h.level == 1)
    policy = "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'"
    return (
        '<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8">'
        f'<meta http-equiv="Content-Security-Policy" content="{policy}">'
        '<meta name="viewport" content="width=device-width">'
        f"{MARK.format(kind='home' if kind == 'home' else 'meeting')}"
        f"<title>{html.escape(title)}</title>\n<style>\n{css}</style></head>\n"
        f'<body><nav aria-label="Sections"{" class=many" if rows > 2 else ""}>{links}</nav>\n'
        f"<main>\n{_scrolling(body)}\n</main></body></html>\n"
    )


# ---- the gates ----


def _budget(source: str) -> tuple[list[Finding], int]:
    words = length_budget.markdown_words(source)
    try:
        budget = length_budget.read(source, markdown=True)
    except ValueError as exc:
        return [Finding("BLOCK", "budget", f"unreadable budget line: {exc}")], words
    if budget is None or budget.words is None:
        hint = "<!-- budget: 900 words -->"
        return [Finding("BLOCK", "budget", f"declare a word budget first ({hint})")], words
    if words > budget.words:
        over = f"{words} words, budget {budget.words}; cut what will not be used in the room"
        return [Finding("BLOCK", "budget", over)], words
    return [], words


def _prose(source: str) -> list[Finding]:
    hits, problem = prose_check.report(prose_check.markdown_prose(source))
    if problem:
        return [Finding("BLOCK", "prose", problem)]
    return [
        Finding(
            "BLOCK" if hit.name == "em-dash" else "REVIEW",
            "em-dash" if hit.name == "em-dash" else "prose",
            f"{hit.count}x {hit.name}: {hit.example}",
        )
        for hit in (prose_check.Hit(*h) for h in hits)
    ]


def _links(read: Reader, folder: pathlib.Path) -> list[Finding]:
    bad = []
    for link in dict.fromkeys(read.links):
        try:
            url = urllib.parse.urlsplit(link)
        except ValueError:
            bad.append(f"{link} (not a web address)")
            continue
        anchor = urllib.parse.unquote(url.fragment)
        if url.scheme in ("http", "https", "mailto") and (url.netloc or url.scheme == "mailto"):
            continue
        if url.scheme or url.netloc:
            bad.append(f"{link} (only web, mail and local links)")
        elif not url.path:
            if anchor not in read.ids:
                bad.append(f"{link} (no such section)")
        else:
            target = folder / urllib.parse.unquote(url.path)
            try:
                there = target.is_file()
            except (OSError, ValueError):  # Python before 3.14 raises for a name too long to exist
                there = False
            if not there:
                bad.append(f"{link} (no such file)")
            elif anchor and target.suffix.lower() in (".html", ".htm"):
                if anchor not in Reader(target.read_text(encoding="utf-8", errors="replace")).ids:
                    bad.append(f"{link} (no such section in that file)")
    found = [Finding("BLOCK", "links", "; ".join(bad))] if bad else []
    if read.images:
        found.append(Finding("BLOCK", "images", "a page holds no images; link the file instead"))
    return found


def _numbers(read: Reader, ledger: Ledger) -> list[Finding]:
    known = _clock(ledger.start.hour, f"{ledger.start:%M}") if ledger.start else set()
    for source in ledger.sources:
        for text in (*source.quotes, *source.counted):
            known |= recorded(text, ledger.start)
    text, missing = "\n".join([read.text, *(h.tab for h in read.headings)]), {}
    text = _undated(text, ledger.start) if ledger.start else text
    for token, match in _tokens(text):
        if token not in known:
            around = text[max(0, match.start() - 25) : match.end() + 25]
            missing.setdefault(match[0], " ".join(around.split()))
    if not missing:
        return []
    said = "; ".join(f"{raw} in “{around}”" for raw, around in missing.items())
    return [Finding("BLOCK", "numbers", f"no source quotes {said}")]


def _unread(read: Reader, ledger: Ledger) -> list[Finding]:
    """An unread source next to "no change" tells the user something nobody knows. It blocks when
    the clause names the source, or says only "no change" under a heading, term or lead-in that
    does. Any other "no change" on a page with an unread source is for the author to judge."""

    def named(sources: list[Source], text: str) -> list[str]:
        short = {s.name: re.sub(r"^(?:the|my|your) ", "", s.name, flags=re.I) for s in sources}
        return [name for name, said in short.items() if _says(text, said)]

    unread = [s for s in ledger.sources if s.unread]
    known = [s for s in ledger.sources if s.checked]
    found = []
    for under, line in read.claims if unread else []:
        clauses = [c.strip(" \"'") for c in CLAUSE.split(_flat(line)) if NO_CHANGE.search(c)]
        names = named(unread, " / ".join(clauses))
        if any(NO_CHANGE.match(c) and not named(known, c) for c in clauses):
            names += named(unread, under)
        for name in dict.fromkeys(names):
            said = f"{name} was not read, but the page says “{line}”"
            found.append(Finding("BLOCK", "unread", said))
        if clauses and not names:
            said = f"{_listed([s.name for s in unread])} could not be read; is “{line}” about that?"
            found.append(Finding("REVIEW", "unread", said))
    return found


def _parts(read: Reader, ledger: Ledger, body: str) -> list[Finding]:
    found = []
    titles = sum(h.level == 1 for h in read.headings)
    if titles != 1 or not all(h.text for h in read.headings if h.level == 1):
        found.append(
            Finding(
                "BLOCK", "title", f"a page has one `# title`, with words in it; this has {titles}"
            )
        )
    if not any(COME_UP.search(h.text) for h in read.headings):
        found.append(Finding("BLOCK", "come-up", "add a `## Might come up` section"))
    if "{tab:" in read.text:
        said = "a {tab: name} did not apply; put it last in a ## or ### heading, as plain text"
        found.append(Finding("BLOCK", "tab", said))
    called = ledger.kind in ("call", "both") or any(CALL_LINK.match(u) for u in read.links)
    if called and ledger.kind != "home":
        first = _flat(Reader(body.split("<h1", 1)[0]).text)
        thing = r"(?:transcri\w+|summary|recording|take notes|notes for me|note-taking)"
        asks = re.search(rf"\b(?:turn|switch|start|enable)\b[^.!?]*\b{thing}\b", first)
        checks = re.search(r"\brunning\b|\b(?:it is|it's|is it) on\b", first)
        if not (asks and checks):
            line = "ask the host to turn on the transcript or AI summary, and check it is running"
            found.append(Finding("BLOCK", "transcript", f"above the title, one line first: {line}"))
    return found


def _carried(read: Reader, ledger: Ledger, source: pathlib.Path, out: pathlib.Path):
    """A topic nobody reached moves to the next page, or is said to be settled."""
    if ledger.kind == "home" or ledger.previous == "none":
        return []
    pages = _pages(out.parent)
    if not ledger.previous:
        others = [p for p, kind in pages if kind == "meeting" and p != out]
        if not others:
            return []
        series = any(kind == "home" for _, kind in pages)
        said = f"{others[-1].stem}.md is here too; set `previous` to the last page of this meeting"
        said += ', or to "none" if this is its first'
        return [Finding("BLOCK" if series else "REVIEW", "carried", said)]
    path = source.parent / ledger.previous
    try:
        if path.resolve() == source.resolve():
            raise ValueError("that is this page")
        then = _earlier(path, ledger.start)
        old = Reader(render(path.read_text(encoding="utf-8")))
        if not any(COME_UP.search(h.text) for h in old.headings):
            raise ValueError("no “Might come up” section")
    except (OSError, ValueError) as exc:
        why = "no such file" if isinstance(exc, FileNotFoundError) else exc
        said = f"cannot use {ledger.previous} as the previous page: {why}"
        return [Finding("BLOCK", "carried", said)]
    found = []
    if ledger.start and (between := _between(source, then or dt.date.min, ledger.start)):
        series = any(kind == "home" for _, kind in pages)
        said = f"{between}.md is a later page than {ledger.previous}; is that the last one?"
        found.append(Finding("BLOCK" if series else "REVIEW", "carried", said))
    lost = [t for t in old.topics if not _says(read.text, t) and _flat(t) not in ledger.settled]
    if not lost:
        return found
    said = f"{', '.join(lost)}: keep under “Might come up”, or add a [[settled]] entry"
    return [*found, Finding("BLOCK", "carried", said)]


def _meeting(ledger: pathlib.Path) -> tuple[object, dt.date | None]:
    """The kind and the day in a page's ledger, as far as it can be read."""
    try:
        meeting = tomllib.loads(ledger.read_text(encoding="utf-8"))["meeting"]
        kind, start = meeting.get("kind"), meeting.get("start")
    except (OSError, ValueError, KeyError, AttributeError, TypeError):
        return None, None  # notes from before mentor have no ledger
    return kind, start.date() if isinstance(start, dt.datetime) else None


def _earlier(path: pathlib.Path, start: dt.datetime | None) -> dt.date | None:
    """The day of the previous page, or ValueError when it cannot be the last one."""
    kind, day = _meeting(path.with_suffix(".toml"))
    if not day and (named := re.match(r"\d{4}-\d\d-\d\d", path.name)):
        day = dt.date.fromisoformat(named[0])
    if kind == "home":
        raise ValueError("that is the home page; name the last meeting's page")
    if start and day and day > start.date():
        raise ValueError("that meeting is after this one")
    return day


def _between(source: pathlib.Path, then: dt.date, start: dt.datetime) -> str:
    """A page that is newer than the previous one named, as when last week's ledger is copied."""
    for ledger in sorted(source.parent.glob("*.toml"), reverse=True):
        kind, day = _meeting(ledger)
        if kind != "home" and day and then < day < start.date():
            return ledger.stem
    return ""


def _pages(folder: pathlib.Path) -> list[tuple[pathlib.Path, str]]:
    """The pages mentor wrote in this folder, by name, with their kind."""
    found = []
    for path in sorted(p for p in folder.glob("*.html") if p.is_file()):
        with path.open(encoding="utf-8", errors="replace") as page:
            if mark := MARKED.search(page.read(1000)):
                found.append((path, mark[1]))
    return found


def _home(read: Reader, ledger: Ledger, out: pathlib.Path) -> list[Finding]:
    if ledger.kind != "home":
        return []
    linked = {posixpath.normpath(urllib.parse.unquote(link.split("#")[0])) for link in read.links}
    lost = [p.name for p, kind in _pages(out.parent) if kind == "meeting" and p.name not in linked]
    tabs = {_flat(label(h)) for h in read.headings if h.level == 2}
    people = [name for name in ledger.people if _flat(name) not in tabs]
    found = []
    if lost:
        found.append(Finding("BLOCK", "home", f"no link to {', '.join(lost)}"))
    if people:
        found.append(Finding("BLOCK", "home", f"no tab for {', '.join(people)}"))
    return found


def _private(path: pathlib.Path, severity: str = "BLOCK") -> list[Finding]:
    """The page holds other people's unpublished work, so git must not pick it up."""
    path = path.resolve()
    repo = next((p for p in path.parents if (p / ".git").exists()), None)
    if repo is None:
        return []
    try:
        asked = ["git", "-C", str(repo), "check-ignore", "-q", "--", str(path)]
        ignored = subprocess.run(asked, capture_output=True, check=False).returncode == 0
    except OSError:
        ignored = False
    said = f"{path.name} is inside the git repository {repo}, which does not ignore it"
    return [] if ignored else [Finding(severity, "private", said)]


def _other(old: str, read: Reader, kind: str) -> str:
    """The title of the page in the way, when it is not an earlier build of this one. A meeting's
    title may move with its time; a home page's names the meeting."""
    mark, titled = MARKED.search(old), re.search(r"<title>(.*?)</title>", old, re.S)
    if not (mark and titled):
        return ""
    title = html.unescape(titled[1])
    home = kind == "home"
    same = home == (mark[1] == "home") and (not home or title in [h.text for h in read.headings])
    return "" if same else title


_UNREAD = re.compile(r'<p class="checked">[^<]*?(Not read, so unknown: [^<]*)</p>')


def build(
    source: pathlib.Path,
    out: pathlib.Path,
    *,
    now: dt.datetime | None = None,
    replace: bool = False,
) -> Result:
    """Check the source and its ledger, and write the page unless something blocks."""
    try:
        return _build(source, out, now or dt.datetime.now(dt.UTC), replace)
    except OSError as exc:  # the output, its folder, or a page beside it
        said = f"cannot read or write {exc.filename or out}: {exc.strerror}"
        return Result([Finding("BLOCK", "files", said)], "blocked", [], 0)


def _build(source: pathlib.Path, out: pathlib.Path, now: dt.datetime, replace: bool) -> Result:
    if out.suffix != ".html":
        said = f"write the page to a .html file, not {out.name}"
        return Result([Finding("BLOCK", "overwrite", said)], "blocked", [], 0)
    if (out.exists() or out.is_symlink()) and not out.is_file():
        said = f"{out.name} is a folder or a broken link; choose another name"
        return Result([Finding("BLOCK", "overwrite", said)], "blocked", [], 0)
    try:
        text = source.read_text(encoding="utf-8")
    except (OSError, ValueError) as exc:
        said = f"cannot read {source.name}: {exc}"
        return Result([Finding("BLOCK", "sources", said)], "blocked", [], 0)
    plain = re.sub(r"[ \t]*\{tab:[^{}\n]*\}", "", text)
    body = render(text)
    read = Reader(body)
    found, words = _budget(plain)
    found += _prose(html.unescape("\n\n".join([plain, *(h.tab for h in read.headings)])))
    found += _links(read, out.parent) + _private(out) + _private(source, "REVIEW")
    try:
        ledger = read_ledger(source.with_suffix(".toml"), now)
    except ValueError as exc:
        ledger = None
        found.append(Finding("BLOCK", "sources", str(exc)))
    if ledger:
        found += _parts(read, ledger, body) + _numbers(read, ledger) + _unread(read, ledger)
        found += _carried(read, ledger, source, out) + _home(read, ledger, out)
    old = out.read_text(encoding="utf-8", errors="replace") if out.exists() else ""
    if old and not MARKED.search(old) and not replace:
        said = f"{out.name} was not made by mentor; look at it, then pass --replace"
        found.append(Finding("BLOCK", "overwrite", said))
    if ledger and not replace and (other := _other(old, read, ledger.kind)):
        said = f"{out.name} already holds “{other}”; give each recurring meeting its own folder,"
        found.append(Finding("BLOCK", "overwrite", f"{said} or pass --replace to rename it"))
    if ledger is None or any(f.severity == "BLOCK" for f in found):
        return Result(found, "blocked", [], words)
    # The line goes under the title's own paragraph.
    line = checked_line(ledger.sources)
    body = re.sub(r"</h1>(\s*<p>.*?</p>)?", lambda m: f"{m[0]}\n{line}", body, count=1, flags=re.S)
    page = _page(body, read, ledger.kind)
    state, changed = "new", []
    if MARKED.search(old):
        before, after = Reader(old).sections, Reader(page).sections
        changed = [name for name, words_ in after.items() if before.get(name) != words_]
        changed += [f"{name} (removed)" for name in before if name not in after]
        if _UNREAD.findall(old) != _UNREAD.findall(page):
            changed.append("which sources could not be read")
        state = "changed" if changed else "unchanged"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(page, encoding="utf-8")
    return Result(found, state, changed, words)


# ---- looking at it ----

_LANDS = """() => [document.querySelector('nav').getBoundingClientRect().bottom,
  document.getElementById(decodeURIComponent(location.hash.slice(1))).getBoundingClientRect().top]"""


def shots(page: pathlib.Path, folder: pathlib.Path) -> list[Finding]:
    """Full-page screenshots at both widths and themes; BLOCK for a page wider than the screen
    or a tab whose heading lands under the bar."""
    try:
        from playwright.sync_api import Error, sync_playwright  # ty: ignore[import-not-found]
    except ImportError:
        sys.exit(f"screenshots need Playwright: run this through `{WITH}`")
    folder.mkdir(parents=True, exist_ok=True)
    found = _private(folder / f"{page.stem}.png", "REVIEW")
    with sync_playwright() as pw:
        try:
            browser = pw.chromium.launch()
        except Error as exc:
            first = str(exc).splitlines()[0]
            fix = f"`{doctor_lib.CHROMIUM_INSTALL}`"
            sys.exit(f"Chromium did not start ({first}). Install it once with {fix}")
        for width, height in ((960, 1000), (400, 850)):
            for scheme in ("light", "dark"):
                view = browser.new_page(
                    viewport={"width": width, "height": height}, color_scheme=scheme
                )
                view.goto(page.resolve().as_uri())
                name = f"{page.stem}-{width}-{scheme}.png"
                view.screenshot(path=folder / name, full_page=True)
                if scheme == "light":
                    found += _look(view, width)
                view.close()
        browser.close()
    return found


def _look(view, width: int) -> list[Finding]:
    found = []
    wide = view.evaluate("document.documentElement.scrollWidth")
    if wide > width:
        found.append(Finding("BLOCK", "width", f"{wide} px of page on a {width} px screen"))
    hidden = []
    for tab in view.locator("nav a").all():
        tab.click()
        bar, top = view.evaluate(_LANDS)
        if top < bar - 1:
            hidden.append(tab.inner_text())
    if hidden:
        said = f"at {width} px these land under the bar: {', '.join(hidden)}"
        found.append(Finding("BLOCK", "tabs", said))
    return found


# ---- the command line ----


def _report(findings: list[Finding]) -> int:
    for finding in findings:
        print(*finding[:2], end=": ")
        print(finding.message)
    return int(any(f.severity == "BLOCK" for f in findings))


def main() -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    sub = ap.add_subparsers(dest="command", required=True)
    p = sub.add_parser("pick", help="which events need a page")
    p.add_argument("calendars", nargs="+", type=pathlib.Path, help="one JSON file per calendar")
    p.add_argument("--skip", default="", help="more kinds never named, joined by commas")
    b = sub.add_parser("build", help="check the source and write the page")
    b.add_argument("source", type=pathlib.Path, help="the .md, with its .toml ledger beside it")
    b.add_argument("out", type=pathlib.Path)
    b.add_argument("--replace", action="store_true", help="overwrite a page mentor did not make")
    s = sub.add_parser("shots", help="screenshots at both widths and themes")
    s.add_argument("page", type=pathlib.Path)
    s.add_argument("folder", type=pathlib.Path)
    args = ap.parse_args()
    for stream in (sys.stdout, sys.stderr):  # an event's title may hold any character
        if callable(reconfigure := getattr(stream, "reconfigure", None)):
            reconfigure(encoding="utf-8", errors="backslashreplace")
    if args.command == "pick":
        try:
            mine = settings()
            calendars = [read_calendar(path) for path in args.calendars]
            picked = pick(calendars, [*mine["skip"], *args.skip.split(",")], mine["me"])
        except Unreadable as exc:
            print(f"BLOCK pick: {exc}", file=sys.stderr)
            return 1
        picked["folder"] = os.path.expanduser(mine["folder"])
        print(json.dumps(picked, indent=2, ensure_ascii=False))
        return 0
    if args.command == "shots":
        if not args.page.is_file():
            return _report([Finding("BLOCK", "shots", f"no page at {args.page}")])
        try:
            code = _report(shots(args.page, args.folder))
        except OSError as exc:
            said = f"cannot write to {args.folder}: {exc.strerror}"
            return _report([Finding("BLOCK", "files", said)])
        print(f"screenshots in {args.folder.resolve()}")
        return code
    result = build(args.source, args.out, replace=args.replace)
    code = _report(result.findings)
    if code:
        print("not written")
        return code
    print(f"{result.state}: {args.out.resolve()} ({result.words} words)")
    if result.changed:
        print(f"changed: {', '.join(result.changed)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
