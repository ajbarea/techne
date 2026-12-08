"""schole-remind: the daily reminder run. It reads the ledger, records it, and keeps one line per
open item in a to-do file: a new item the day it appears, then 7, 2, 1 and 0 days before it is
due, and once if it came due unsubmitted. On an item's due day it also appends one wake line to
an alerts file, which a watcher turns into a push. It never submits anything.

Each line ends in a marker (`<!-- schole:<item key> -->`), so a later run replaces its own line
and removes it once the item is in. A line the user deleted stays deleted until the item reaches
its next stage.
"""

from __future__ import annotations

import json
import os
import re
import stat
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, tzinfo
from pathlib import Path

from schole import d2l, fetch, ledger
from schole import state as store

STATE_NAME = "remind-state.json"
STAGES = (7, 2, 1, 0)
OVERDUE_DAYS = 7  # an unsubmitted item is flagged once if it came due within this many days
REMINDED = ("dropbox", "quiz", "discussion")
HEADING = re.compile(r"^\ufeff?#{1,2} Needs you[ \t]*(\r?\n|\Z)", re.M)
MARK = "<!-- schole:{} -->"
LOGIN_KEY = "login"
DONE = "done"


StateError = store.StateError


def state_path() -> Path:
    return fetch.state_path().with_name(STATE_NAME)


def load_state(path: Path) -> tuple[dict[str, dict[str, str]], dict[str, str] | None]:
    """The lines sent ({item key: {"stage": ..., "pushed": YYYY-MM-DD}}) and the items seen at
    the last run ({item key: fingerprint}, None before the first). It keeps its own record of
    what it has seen, so a `schole-ledger --record` by hand cannot use up its NEW marks."""
    what = "schole-remind"
    items = store.load(path, "items", store.map_of_str_maps, what)
    if items is None:
        return {}, None
    seen = store.load(path, "seen", lambda v: v is None or store.str_map(v), what)
    return items if isinstance(items, dict) else {}, seen if isinstance(seen, dict) else None


def save_state(path: Path, items: dict[str, dict[str, str]], seen: dict[str, str] | None) -> None:
    store.save(path, items=items, seen=seen)


def short(course: d2l.Course) -> str:
    """ISTE-782 from the code ISTE78201.2261; the course name when the code has no number."""
    m = fetch.COMPACT.match(course.code)
    return f"{m.group(1).upper()}-{m.group(2)}" if m else d2l.clean(course.name, 40)


def stage(item: ledger.Item, new: bool, now: datetime) -> str | None:
    """The reminder stage the item is in now, or None when it needs no line. Stages count hours
    left, not calendar days, so a deadline at 12:00 AM is "0" (and pushed) the morning before."""
    if item.skipped or item.todo is False:
        return None
    if item.kind not in REMINDED or item.due is None:
        return "new" if new else None
    left = item.due - now
    if left < timedelta(0):
        return "overdue" if -left <= timedelta(days=OVERDUE_DAYS) else None
    for limit in reversed(STAGES):
        if left < timedelta(days=limit + 1):
            return str(limit)
    return "new" if new else None


def clock(moment: datetime, tz: tzinfo) -> str:
    local = moment.astimezone(tz)
    hour = local.hour % 12 or 12
    return local.strftime(f"%a %m-%d {hour}:%M %p")


def phrase(item: ledger.Item, st: str, now: datetime, tz: tzinfo) -> str:
    if st == "new":
        what = "new" if item.due or item.kind == "event" else "new, due date missing"
    elif st == "changed":
        what = "its date changed"
    elif st == "overdue":
        what = "came due"
    else:
        today = now.astimezone(tz).date()
        days = (item.due.astimezone(tz).date() - today).days if item.due else 0
        what = {0: "due today", 1: "due tomorrow"}.get(days, f"due in {days} days")
    if item.kind == "event":
        state = "calendar event"
    elif item.todo is None:
        state = "state not checked"
    else:
        state = "not attempted" if item.kind == "quiz" else "not submitted"
    return f"{what}, {state}"


def line(item: ledger.Item, st: str, now: datetime, tz: tzinfo) -> str:
    when = clock(item.due, tz) if item.due else "no due date"
    name = d2l.clean(item.name) or "(untitled)"
    body = (
        f"- 📋 **{when}: {short(item.course)} {name}** ({item.kind}): {phrase(item, st, now, tz)}."
    )
    # course text carrying a marker would make another item's line match this one
    return re.sub(r"[<>]", "", body) + f" {MARK.format(item.key)}"


def shown(item: ledger.Item) -> str:
    """Everything a line shows but the clock: a change rewrites the line."""
    return json.dumps([item.fingerprint(), item.kind, item.todo, short(item.course)])


def set_line(text: str, key: str, new: str | None) -> str | None:
    """`text` with the line marked `key` replaced by `new` (None removes it); a new line goes
    at the end of the block under the Needs you heading. None when there is no such heading."""
    mark = MARK.format(key)
    lines = text.splitlines(keepends=True)
    hit = [i for i, ln in enumerate(lines) if mark in ln]
    if hit:
        for i in reversed(hit[1:]):
            del lines[i]
        if new is None:
            del lines[hit[0]]
        else:
            ending = lines[hit[0]][len(lines[hit[0]].rstrip("\r\n")) :] or "\n"
            lines[hit[0]] = new + ending
        return "".join(lines)
    if new is None:
        return text
    m = HEADING.search(text)
    if not m:
        return None
    nxt = re.search(r"^#{1,2} ", text[m.end() :], re.M)
    at = m.end() + nxt.start() if nxt else len(text)
    nl = "\r\n" if "\r\n" in text else "\n"
    head = text[:at].rstrip("\r\n")
    tail = text[at:]
    return head + nl + new + nl + (nl + tail if tail else "")


def rewrite(path: Path, change: Callable[[str], str | None]) -> str:
    """Apply `change` to the file through a temp file, reading again if someone saved it
    meanwhile. A symlinked file is changed at its target, as config.write_private does.
    Returns "written", "unchanged", or why not."""
    path = Path(os.path.realpath(path))
    if not path.is_file():
        return f"no file {path}"
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        for _ in range(3):
            before = path.stat().st_mtime_ns
            with open(path, encoding="utf-8", newline="") as fh:
                text = fh.read()
            new = change(text)
            if new is None:
                return f"no Needs you heading in {path}"
            if new == text:
                return "unchanged"
            with open(tmp, "w", encoding="utf-8", newline="") as fh:
                fh.write(new)
            os.chmod(tmp, stat.S_IMODE(path.stat().st_mode))
            if path.stat().st_mtime_ns != before:
                tmp.unlink(missing_ok=True)
                continue
            tmp.replace(path)
            return "written"
        return f"{path} kept changing"
    except (OSError, UnicodeError) as exc:
        tmp.unlink(missing_ok=True)
        return f"could not write {path}: {exc}"


def gone_by(item: ledger.Item, now: datetime, tz: tzinfo) -> bool:
    """Its date has passed: an event's day, or a week after anything else came due."""
    when = item.due or item.closes
    if when is None:
        return False
    days = (now.astimezone(tz).date() - when.astimezone(tz).date()).days
    return days > (0 if item.kind == "event" else OVERDUE_DAYS)


@dataclass
class Plan:
    lines: dict[str, str | None]  # key -> its line, or None to remove it
    pushes: list[tuple[ledger.Item, str]]
    state: dict[str, dict[str, str]]

    def pushed(self, key: str, day: str) -> None:
        """Record a push as sent; call it only once its alert line is written."""
        self.state.setdefault(key, {})["pushed"] = day


def plan(
    ledgers: list[ledger.CourseLedger],
    seen: dict[str, str] | None,
    sent: dict[str, dict[str, str]],
    now: datetime,
    tz: tzinfo,
) -> Plan:
    """What to write: a line when an item enters a stage it was not in at the last run or its
    name or date changed, a removal once it is done, and a push in its last 24 hours until one
    is recorded for today."""
    today = now.astimezone(tz).date().isoformat()
    out = Plan({}, [], {k: dict(v) for k, v in sent.items()})
    failed = {(led.course.ou, k) for led in ledgers for k in led.failed}
    known = set()
    for led in ledgers:
        for item in led.items:
            known.add(item.key)
            st = stage(item, ledger.mark(item, seen) != "", now)
            prev = sent.get(item.key, {})
            if item.skipped:  # on the skip list, or optional by its title
                if prev and prev.get("stage") != DONE:  # a done item's line is already gone
                    out.lines[item.key] = None
                if prev.get("stage") != DONE:  # known done stays known, should it be unskipped
                    out.state.pop(item.key, None)
                continue
            if item.todo is False:
                if prev.get("stage") not in (None, DONE):
                    out.lines[item.key] = None
                # kept, so a state read that fails later cannot bring its line back
                out.state[item.key] = {"stage": DONE}
                continue
            if item.todo is None and prev.get("stage") == DONE:
                continue  # known done before; a read that failed today does not undo it
            if prev.get("stage") == DONE:  # a fresh "not done": reopened, so start over
                out.state.pop(item.key, None)
                prev = {}
            if st is None and prev.get("stage") and item.todo is None and gone_by(item, now, tz):
                out.lines[item.key] = None  # an item whose state is unknown, long past
                out.state.pop(item.key, None)
                continue
            if st is None:
                continue
            fp = shown(item)
            changed = "fp" in prev and prev["fp"] != fp  # renamed or its date moved
            moved_out = st == "new" and prev.get("stage") not in (None, "new")
            if (st != prev.get("stage") and not moved_out) or changed:
                out.lines[item.key] = line(item, "changed" if moved_out else st, now, tz)
                out.state[item.key] = {**prev, "stage": st, "fp": fp}
            if st == "0" and prev.get("pushed") != today:
                # the caller records "pushed" once the alert is written
                out.pushes.append((item, line(item, st, now, tz)))
    # an item gone from a list that was read (deleted or hidden) loses its line
    for key in list(out.state):
        if key == LOGIN_KEY or key in known:
            continue
        parts = key.split(":", 2)
        if len(parts) != 3:
            continue
        ou, kind, _ = parts
        # a list that read lost the item, or its course left the term filter; with no course
        # read at all (a wrong filter), every line stays
        if ou.isdigit() and (int(ou), kind) not in failed and ledgers:
            out.lines[key] = None
            out.state.pop(key)
    return out


def alert(
    path: Path, site: str, item: ledger.Item | None, text: str, why: str = "needs login"
) -> None:
    """One wake line in the fleet's alerts file; its watcher asks the orchestrator to push."""
    path.parent.mkdir(parents=True, exist_ok=True)
    who = short(item.course) if item else "course site"
    entry = {
        "at": int(time.time()),
        "kind": "schole-due"
        if item
        else ("schole-login" if why == "needs login" else "schole-read"),
        "wake": True,
        "repo": who,
        "branch": "due today" if item else why,
        "run_id": item.key if item else LOGIN_KEY,
        "url": f"{site}/d2l/home/{item.course.ou}" if item else f"{site}/d2l/home",
        "text": re.sub(r"\s*<!--.*?-->", "", text).lstrip("- "),
        "ask": "push the user once with this line; never submit anything for them",
    }
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry) + "\n")


def login_line(why: str, fix: str = "run `!schole-login`") -> str:
    why = re.sub(r"[<>]", "", why)  # error text carrying a marker would break the line's own
    return (
        f"- 🔴 **Course site (schole) {why}:** reminders are paused until it reads again; "
        f"{fix}. {MARK.format(LOGIN_KEY)}"
    )
