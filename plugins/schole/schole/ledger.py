"""schole-ledger: every dropbox, quiz, discussion topic and calendar event in every current course,
with its due date and the student's own state, and what is new since the last recorded run.

Read-only, like the sweep: GETs on d2l's allowlist only. A student's own submissions come from
the documented `mysubmissions` route (group folders included); quiz attempts come from the
student Quizzes list page, since the attempts API needs a grader's permission. Reading
discussion posts could mark them read, so a topic's posting state is not checked.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta, tzinfo
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

from schole import d2l, fetch, skiplist
from schole import state as store

STATE_NAME = "ledger-state.json"
EVENTS_BEFORE = timedelta(days=180)
EVENTS_AFTER = timedelta(days=365)
KINDS = ("dropbox", "quiz", "discussion", "event")
# research(2026-12): AssociatedEntityType values from
# docs.valence.desire2learn.com/res/calendar.html
COVERED = {
    "D2L.LE.Dropbox.Dropbox": "dropbox",
    "D2L.LE.Quizzing.Quiz": "quiz",
    "D2L.LE.Discussions.DiscussionTopic": "discussion",
}


StateError = store.StateError


@dataclass(frozen=True)
class Item:
    course: d2l.Course
    kind: str
    id: str
    name: str
    due: datetime | None
    closes: datetime | None
    state: str
    todo: bool | None  # True: the student still has to act; False: done; None: not known
    skipped: str | None = None  # why the user skips it (skiplist.reason), or None

    @property
    def key(self) -> str:
        return f"{self.course.ou}:{self.kind}:{self.id}"

    def fingerprint(self) -> str:
        stamp = [self.name, *(t.isoformat() if t else "" for t in (self.due, self.closes))]
        return json.dumps(stamp)


@dataclass
class CourseLedger:
    course: d2l.Course
    items: list[Item]
    failed: dict[str, str]  # kind -> why it was not read


def state_path() -> Path:
    return fetch.state_path().with_name(STATE_NAME)


def load_state(path: Path) -> dict[str, str] | None:
    """{item key: fingerprint} as last recorded; None when no run was ever recorded."""
    items = store.load(path, "items", store.str_map, "schole-ledger")
    return items if isinstance(items, dict) else None


def save_state(path: Path, items: dict[str, str]) -> None:
    store.save(path, items=items)


def next_state(seen: dict[str, str] | None, ledgers: list[CourseLedger]) -> dict[str, str]:
    """The state to record: each (course, kind) read this run replaces its old entries; one that
    failed keeps them, so its items are not new again once it reads."""
    state = dict(seen or {})
    for led in ledgers:
        for kind in KINDS:
            if kind in led.failed:
                continue
            prefix = f"{led.course.ou}:{kind}:"
            state = {k: v for k, v in state.items() if not k.startswith(prefix)}
            state.update({i.key: i.fingerprint() for i in led.items if i.kind == kind})
    return state


def mark(item: Item, seen: dict[str, str] | None) -> str:
    """NEW, NEW (changed) or empty against the last recorded run; nothing is new on the first."""
    if seen is None:
        return ""
    if item.key not in seen:
        return "NEW"
    return "NEW (changed)" if seen[item.key] != item.fingerprint() else ""


def _json(get: d2l.Get, path: str) -> tuple[object | None, int]:
    status, body = get(path)
    return d2l._json(status, body), status


def _with_bookmark(path: str, mark_: str) -> str:
    base = re.sub(r"[?&]bookmark=[^&]*$", "", path)
    return f"{base}{'&' if '?' in base else '?'}bookmark={quote(mark_, safe='')}"


def object_pages(get: d2l.Get, path: str) -> tuple[list[dict] | None, int]:
    """Every object of a Valence ObjectListPage route, following Next by its bookmark only:
    the next request is this route plus the bookmark, never the URL the server sent."""
    out: list[dict] = []
    seen: set[str] = set()
    for _ in range(d2l.MAX_PAGES):
        data, status = _json(get, path)
        if not isinstance(data, dict) or not isinstance(data.get("Objects"), list):
            return None, status
        out.extend(o for o in data["Objects"] if isinstance(o, dict))
        nxt = data.get("Next")
        if not nxt:
            return out, status
        marks = parse_qs(urlsplit(str(nxt)).query).get("bookmark") or []
        if not marks or marks[0] in seen:
            raise d2l.SiteError(f"{path.split('?')[0]} paged without a usable bookmark")
        seen.add(marks[0])
        path = _with_bookmark(path, marks[0])
    raise d2l.SiteError(f"{path.split('?')[0]} did not finish within {d2l.MAX_PAGES} pages")


def _rich(value: object) -> str:
    return str((value or {}).get("Text") or "") if isinstance(value, dict) else ""


def _id(value: object) -> str | None:
    return str(value) if isinstance(value, int) and not isinstance(value, bool) else None


def own_submission(entries: object) -> tuple[str, bool | None]:
    """The student's state from a mysubmissions reply (a list of EntityDropbox)."""
    if not isinstance(entries, list):
        return "state unknown", None
    entries = [e for e in entries if isinstance(e, dict)]
    subs = [s for e in entries for s in e.get("Submissions") or [] if isinstance(s, dict)]
    group = any((e.get("Entity") or {}).get("EntityType") == "Group" for e in entries)
    if subs:
        times = [t for s in subs if (t := d2l.parse_time(s.get("SubmissionDate")))]
        when = max(times).strftime("%b %d") if times else "date unknown"
        return f"submitted {when}" + (" by the group" if group else ""), False
    graded = any((e.get("Feedback") or {}).get("IsGraded") for e in entries)
    if graded:
        return "graded with no submission", False
    return "NOT SUBMITTED", True


def _page_state(state: str) -> bool | None:
    if state == "NOT SUBMITTED":
        return True
    return False if state.endswith(" submitted") else None


def dropboxes(get: d2l.Get, c: d2l.Course) -> list[Item] | str:
    folders, status = _json(get, f"{d2l.LE}/{c.ou}/dropbox/folders/")
    if not isinstance(folders, list):
        return f"dropbox:{status}"
    listing: list[d2l.Row] | None = None
    listed, lstatus = False, 0
    items = []
    for f in folders:
        fid = _id(f.get("Id")) if isinstance(f, dict) else None
        if fid is None or f.get("IsHidden"):
            continue
        name = str(f.get("Name") or "")
        group = f.get("GroupTypeId") is not None
        mine, mstatus = _json(
            get, f"{d2l.LE}/{c.ou}/dropbox/folders/{fid}/submissions/mysubmissions/"
        )
        if mine is not None:
            state, todo = own_submission(mine)
        else:
            if not listed:
                lstatus, body = get(f"/d2l/lms/dropbox/user/folders_list.d2l?ou={c.ou}")
                listing, listed = (d2l.rows(body) if lstatus == 200 else None), True
            page = d2l.submission_state(listing, name, lstatus, group)
            todo = _page_state(page)
            state = (
                f"{page} (list page)" if todo is not None else f"{page} (mysubmissions {mstatus})"
            )
        avail = f.get("Availability") or {}
        items.append(
            Item(
                c,
                "dropbox",
                fid,
                name,
                d2l.parse_time(f.get("DueDate")),
                d2l.parse_time(avail.get("EndDate") if isinstance(avail, dict) else None),
                state,
                todo,
            )
        )
    return items


def attempts(row: d2l.Row | None) -> tuple[str, bool | None]:
    """'attempted 1/1', 'NOT ATTEMPTED 0/1', or why not, from a Quizzes list row."""
    if row is None:
        return "attempts unknown (no row)", None
    m = re.search(r"(\d+) / (\d+|Unlimited)$", row.text)
    if not m:
        return "attempts unknown", None
    used, allowed = int(m.group(1)), m.group(2)
    if used:
        return f"attempted {used}/{allowed}", False
    return f"NOT ATTEMPTED 0/{allowed}", True


def quizzes(get: d2l.Get, c: d2l.Course) -> list[Item] | str:
    quizzes_, status = object_pages(get, f"{d2l.LE}/{c.ou}/quizzes/")
    if quizzes_ is None:
        return f"quizzes:{status}"
    active = [q for q in quizzes_ if q.get("IsActive") and _id(q.get("QuizId"))]
    if not active:
        return []
    lstatus, body = get(f"/d2l/lms/quizzing/user/quizzes_list.d2l?ou={c.ou}")
    listing = d2l.rows(body) if lstatus == 200 else None
    items = []
    for q in active:
        name = str(q.get("Name") or "")
        if listing is None:
            state, todo = f"attempts unknown (list {lstatus})", None
        else:
            state, todo = attempts(d2l.find_row(listing, name))
        items.append(
            Item(
                c,
                "quiz",
                str(q["QuizId"]),
                name,
                d2l.parse_time(q.get("DueDate")),
                d2l.parse_time(q.get("EndDate")),
                state,
                todo,
            )
        )
    return items


def discussions(get: d2l.Get, c: d2l.Course) -> list[Item] | str:
    forums, status = _json(get, f"{d2l.LE}/{c.ou}/discussions/forums/")
    if not isinstance(forums, list):
        return f"discussions:{status}"
    items = []
    for f in forums:
        fid = _id(f.get("ForumId")) if isinstance(f, dict) else None
        if fid is None or f.get("IsHidden"):
            continue
        topics, tstatus = _json(get, f"{d2l.LE}/{c.ou}/discussions/forums/{fid}/topics/")
        if not isinstance(topics, list):
            return f"topics:{tstatus}"
        for t in topics:
            tid = _id(t.get("TopicId")) if isinstance(t, dict) else None
            if tid is None or t.get("IsHidden"):
                continue
            items.append(
                Item(
                    c,
                    "discussion",
                    tid,
                    str(t.get("Name") or ""),
                    d2l.parse_time(t.get("DueDate")),
                    d2l.parse_time(t.get("EndDate")),
                    "posts not checked",
                    None,
                )
            )
    return items


def _stamp(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def events(get: d2l.Get, c: d2l.Course, now: datetime, covered: set[str]) -> list[Item] | str:
    """Calendar events not already listed as the dropbox, quiz or topic they belong to."""
    span = f"startDateTime={_stamp(now - EVENTS_BEFORE)}&endDateTime={_stamp(now + EVENTS_AFTER)}"
    found, status = object_pages(get, f"{d2l.LE}/{c.ou}/calendar/events/myEvents/?{span}")
    if found is None:
        return f"calendar:{status}"
    items = []
    for e in found:
        eid = _id(e.get("CalendarEventId"))
        if eid is None:
            continue
        assoc = e.get("AssociatedEntity") or {}
        kind = (
            COVERED.get(str(assoc.get("AssociatedEntityType") or ""))
            if isinstance(assoc, dict)
            else None
        )
        if kind and f"{c.ou}:{kind}:{assoc.get('AssociatedEntityId')}" in covered:
            continue
        items.append(
            Item(
                c,
                "event",
                eid,
                str(e.get("Title") or ""),
                d2l.parse_time(e.get("StartDateTime")),
                None,
                "calendar event",
                None,
            )
        )
    return items


def course_ledger(
    get: d2l.Get, c: d2l.Course, now: datetime, skip: skiplist.Lists = skiplist.EMPTY
) -> CourseLedger:
    """One course's items, each marked with why the user skips it; a list that cannot be read,
    or pages without end, is named in `failed` and the other lists are still read."""
    led = CourseLedger(c, [], {})
    readers = (
        ("dropbox", lambda: dropboxes(get, c)),
        ("quiz", lambda: quizzes(get, c)),
        ("discussion", lambda: discussions(get, c)),
        # an event for an item whose list failed is still shown, as an event
        ("event", lambda: events(get, c, now, {i.key for i in led.items})),
    )
    for kind, read in readers:
        try:
            got = read()
        except d2l.SiteError as exc:
            got = f"{kind}:{d2l.clean(exc, 80)}"
        if isinstance(got, str):
            led.failed[kind] = got
        else:
            led.items.extend(got)
    led.items = [replace(i, skipped=skiplist.reason(skip, c, i.key, i.name)) for i in led.items]
    return led


def ledger(
    get: d2l.Get, term: str, now: datetime, skip: skiplist.Lists = skiplist.EMPTY
) -> list[CourseLedger]:
    get = d2l.guarded(get)
    return [course_ledger(get, c, now, skip) for c in d2l.courses(get, term)]


def _order(item: Item) -> tuple:
    when = item.due or item.closes
    return (
        when is None,
        when or datetime.max.replace(tzinfo=UTC),
        KINDS.index(item.kind),
        item.name,
    )


def when_text(item: Item, tz: tzinfo) -> str:
    def fmt(moment: datetime) -> str:
        return moment.astimezone(tz).strftime("%a %b %d %H:%M %Z")

    if item.kind == "event":
        return f"on {fmt(item.due)}" if item.due else "date missing"
    if item.due:
        return f"due {fmt(item.due)}"
    return "due date missing" + (f" (closes {fmt(item.closes)})" if item.closes else "")


def lines(
    ledgers: list[CourseLedger], seen: dict[str, str] | None, tz: tzinfo, only_open: bool = False
) -> Iterator[str]:
    """One OK or APIFAIL line per course, then one ITEM line per item, soonest first; an item
    the user skips gets a SKIP line with its reason instead."""
    for led in ledgers:
        name = d2l.clean(led.course.name)
        counts = {k: sum(1 for i in led.items if i.kind == k) for k in KINDS}
        if led.failed:
            yield f"APIFAIL {name} :: " + " ".join(led.failed[k] for k in KINDS if k in led.failed)
        else:
            yield (
                f"OK {name} :: dropbox {counts['dropbox']} quizzes {counts['quiz']} "
                f"discussions {counts['discussion']} events {counts['event']}"
            )
        for item in sorted(led.items, key=_order):
            if only_open and item.todo is False:
                continue
            title = d2l.clean(item.name) or "(untitled)"
            if item.skipped:
                yield f"SKIP {name} :: {item.kind} :: {title} :: {d2l.clean(item.skipped)}"
                continue
            tail = mark(item, seen)
            yield (
                f"ITEM {name} :: {item.kind} :: {title} :: {when_text(item, tz)} :: {item.state}"
                + (f" :: {tail}" if tail else "")
            )


def run_lines(
    get: d2l.Get,
    term: str,
    now: datetime,
    tz: tzinfo,
    seen: dict[str, str] | None,
    only_open: bool = False,
    skip: skiplist.Lists = skiplist.EMPTY,
) -> tuple[list[str], dict[str, str], list[CourseLedger]]:
    ledgers = ledger(get, term, now, skip)
    return list(lines(ledgers, seen, tz, only_open)), next_state(seen, ledgers), ledgers
