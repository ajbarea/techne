import json
import os
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from schole import cli, d2l, ledger, remind, skiplist

NY = ZoneInfo("America/New_York")
TODAY = date(2026, 11, 30)
NOW = datetime(2026, 11, 30, 12, tzinfo=ZoneInfo("America/New_York"))
C = d2l.Course(1231594, "ISTE.476/782.01 - Visual Analytics", "ISTE78201.2261")
TODO = """<!-- budget: 900 words -->
# Needs you

Intro paragraph.

- 🔴 **CI techne**: red.

## Waiting on others

- **Someone:** something.
"""


def due_in(days, hour=23, minute=59):
    d = TODAY + timedelta(days=days)
    return datetime(d.year, d.month, d.day, hour, minute, tzinfo=NY)


def mk(
    name="Assignment 4",
    days=7,
    todo=True,
    kind="dropbox",
    iid="2298674",
    due=True,
    skip=skiplist.EMPTY,
):
    why = skiplist.reason(skip, C, f"{C.ou}:{kind}:{iid}", name)
    return ledger.Item(C, kind, iid, name, due_in(days) if due else None, None, "x", todo, why)


def led(*items, failed=None):
    return [ledger.CourseLedger(C, list(items), failed or {})]


@pytest.mark.parametrize(
    ("days", "want"),
    [(30, None), (8, None), (7, "7"), (3, "7"), (2, "2"), (1, "1"), (0, "0"), (-1, "overdue"),
     (-7, "overdue"), (-8, None)],
)  # fmt: skip
def test_stage_by_calendar_days(days, want):
    assert remind.stage(mk(days=days), False, NOW) == want


def test_stage_skips_done_optional_and_unreminded_kinds():
    assert remind.stage(mk(days=1, todo=False), True, NOW) is None
    assert remind.stage(mk("Reading (bonus)", days=1), True, NOW) is None
    assert remind.stage(mk(kind="event", days=0), False, NOW) is None
    assert remind.stage(mk(kind="event", days=0), True, NOW) == "new"
    assert remind.stage(mk(due=False), False, NOW) is None
    assert remind.stage(mk(due=False), True, NOW) == "new"
    assert remind.stage(mk(days=30), True, NOW) == "new"
    assert remind.stage(mk(days=1, todo=None), False, NOW) == "1"


def test_a_due_time_just_after_midnight_counts_by_the_local_date():
    item = ledger.Item(C, "dropbox", "1", "A", datetime(2026, 12, 1, 4, 59, tzinfo=UTC), None,
                       "x", True)  # fmt: skip
    assert remind.stage(item, False, NOW) == "0"  # Nov 30 23:59 in New York


def test_line_reads_like_a_needs_you_line():
    assert remind.line(mk(days=7), "7", NOW, NY) == (
        "- 📋 **Mon 12-07 11:59 PM: ISTE-782 Assignment 4** (dropbox): due in 7 days, "
        "not submitted. <!-- schole:1231594:dropbox:2298674 -->"
    )
    assert "due tomorrow, not attempted" in remind.line(mk(kind="quiz", days=1), "1", NOW, NY)
    assert "no due date: ISTE-782 X** (dropbox): new, due date missing" in remind.line(
        mk("X", due=False), "new", NOW, NY
    )
    overdue = remind.line(mk(days=-1, todo=None), "overdue", NOW, NY)
    assert "came due, state not checked" in overdue


def test_set_line_inserts_replaces_and_removes():
    a = "- 📋 **A** <!-- schole:k1 -->"
    text = remind.set_line(TODO, "k1", a)
    assert text is not None
    assert text.index(a) > text.index("CI techne") and text.index(a) < text.index("## Waiting")
    b = "- 📋 **B** <!-- schole:k1 -->"
    text2 = remind.set_line(text, "k1", b)
    assert text2 is not None and b in text2 and a not in text2 and text2.count("schole:k1") == 1
    assert remind.set_line(text2, "k1", None) == TODO
    assert remind.set_line(TODO, "k9", None) == TODO
    assert remind.set_line("no heading here\n", "k1", a) is None
    assert remind.set_line("# Needs you\n", "k1", a) == "# Needs you\n" + a + "\n"


def test_set_line_keeps_a_line_where_the_user_moved_it_and_drops_duplicates():
    moved = TODO.replace("- **Someone:**", "- 📋 **old** <!-- schole:k1 -->\n- **Someone:**")
    moved = moved.replace("Intro paragraph.", "Intro paragraph.\n- dup <!-- schole:k1 -->")
    out = remind.set_line(moved, "k1", "- new <!-- schole:k1 -->")
    assert out is not None and out.count("schole:k1") == 1
    assert out.index("- new") < out.index("## Waiting")


def test_plan_walks_an_item_through_its_stages_and_pushes_once():
    sent: dict = {}
    seen: dict = {}
    due = due_in(9)
    item = ledger.Item(C, "dropbox", "1", "A", due, None, "x", True)
    walk = [(9, "new"), (8, None), (7, "7"), (5, None), (2, "2"), (1, "1"), (0, "0"), (0, None)]
    for days, want in walk:
        now = NOW + timedelta(days=9 - days)
        p = remind.plan(led(item), seen, sent, now, NY)
        assert (p.lines.get(item.key) is not None) == (want is not None), (days, p)
        if want:
            assert p.state[item.key]["stage"] == want
        assert len(p.pushes) == (1 if want == "0" else 0), (days, p)
        for pushed, _ in p.pushes:
            p.pushed(pushed.key, now.date().isoformat())
        sent = p.state
        seen = {item.key: item.fingerprint()}


def test_a_line_the_user_removed_stays_removed_until_the_next_stage():
    item = mk(days=7)
    p = remind.plan(led(item), {}, {}, NOW, NY)
    assert item.key in p.lines
    same = remind.plan(led(item), {item.key: item.fingerprint()}, p.state, NOW, NY)
    assert item.key not in same.lines  # nothing rewritten: a deleted line stays deleted


def test_submitting_removes_the_line_and_the_state():
    item = mk(days=1)
    p = remind.plan(led(item), {}, {}, NOW, NY)
    done = ledger.Item(C, "dropbox", item.id, item.name, item.due, None, "submitted", False)
    p2 = remind.plan(led(done), {item.key: item.fingerprint()}, p.state, NOW, NY)
    assert p2.lines == {item.key: None} and p2.state[item.key] == {"stage": "done"}


def test_an_item_gone_from_a_read_list_loses_its_line_but_not_from_a_failed_one():
    sent = {f"{C.ou}:dropbox:9": {"stage": "2"}, f"{C.ou}:quiz:5": {"stage": "1"}}
    p = remind.plan(led(failed={"quiz": "quizzes:500"}), {}, sent, NOW, NY)
    assert p.lines == {f"{C.ou}:dropbox:9": None}
    assert f"{C.ou}:quiz:5" in p.state


def test_first_run_writes_no_new_lines_only_due_stages():
    items = [mk(days=30, iid="1"), mk(days=2, iid="2"), mk(due=False, iid="3")]
    p = remind.plan(led(*items), None, {}, NOW, NY)
    assert list(p.lines) == [f"{C.ou}:dropbox:2"]


def test_changed_item_with_an_earlier_stage_line_is_not_set_back_to_new():
    item = mk(days=20)
    sent = {item.key: {"stage": "2"}}
    p = remind.plan(led(item), {item.key: "older"}, sent, NOW, NY)
    assert not p.lines


# The Power BI miss, end to end on the recorded site: on Nov 18 Assignment 4 is new and goes in
# as a line; a week before its due date it goes in again as due in 7 days, with a push on Dec 07.
def test_assignment_4_reaches_needs_you_on_nov_18_and_is_pushed_on_its_due_day():
    from test_schole_ledger import ISTE, Site, recorded

    def ledgers(now):
        return ledger.ledger(Site(recorded()), "2261", now)

    nov17 = ledgers(datetime(2026, 11, 17, 12, tzinfo=UTC))
    seen = ledger.next_state(None, nov17)
    del seen[f"{ISTE}:dropbox:2298674"]
    sent = remind.plan(nov17, None, {}, datetime(2026, 11, 17, 12, tzinfo=NY), NY).state
    key = f"{ISTE}:dropbox:2298674"
    nov18 = remind.plan(ledgers(datetime(2026, 11, 18, 12, tzinfo=UTC)), seen, sent,
                        datetime(2026, 11, 18, 12, tzinfo=NY), NY)  # fmt: skip
    assert nov18.lines[key] == (
        "- 📋 **Mon 12-07 11:59 PM: ISTE-782 Assignment 4** (dropbox): new, not submitted. "
        f"<!-- schole:{key} -->"
    )
    nov30 = remind.plan(ledgers(datetime(2026, 11, 30, 12, tzinfo=UTC)), seen, nov18.state,
                        datetime(2026, 11, 30, 12, tzinfo=NY), NY)  # fmt: skip
    assert "due in 7 days, not submitted" in (nov30.lines[key] or "")
    dec07 = remind.plan(ledgers(datetime(2026, 12, 7, 12, tzinfo=UTC)), seen, nov30.state,
                        datetime(2026, 12, 7, 12, tzinfo=NY), NY)  # fmt: skip
    assert [i.key for i, _ in dec07.pushes].count(key) == 1


@pytest.fixture
def run_cli(tmp_path, monkeypatch):
    """schole-remind through its entry point, on the recorded site at a fixed day."""
    from test_schole_ledger import Site, recorded

    home = tmp_path / "home"
    home.mkdir()
    (home / "schole.toml").write_text(
        'site = "https://courses.example.test"\nterm = "2261"\ntimezone = "America/New_York"\n'
    )
    monkeypatch.setenv("SCHOLE_HOME", str(home))
    monkeypatch.setenv("SCHOLE_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.delenv("SCHOLE_NEEDS_YOU", raising=False)
    monkeypatch.delenv("SCHOLE_ALERTS", raising=False)
    pages = recorded(on_nov_18=False)
    reply = {"site": Site(pages)}

    class Ctx:
        pass

    import contextlib

    @contextlib.contextmanager
    def fake_browser(base, site, headless):
        yield Ctx()

    monkeypatch.setattr(cli, "browser", fake_browser)
    monkeypatch.setattr(cli, "getter", lambda ctx, site: reply["site"])

    class Clock(datetime):
        now_at = datetime(2026, 12, 2, 12, tzinfo=UTC)

        @classmethod
        def now(cls, tz=None):
            return cls.now_at.astimezone(tz)

    monkeypatch.setattr(cli, "datetime", Clock)
    todo = tmp_path / "needs-you.md"
    todo.write_text(TODO)
    alerts = tmp_path / "alerts.jsonl"

    def go(*extra, site=None):
        if site is not None:
            reply["site"] = site
        return cli.main(["remind", "--needs-you", str(todo), "--alerts", str(alerts), *extra])

    return SimpleNamespace(run=go, todo=todo, alerts=alerts, clock=Clock, pages=pages)


def test_cli_writes_the_line_records_and_is_quiet_the_second_time(run_cli, capsys):
    assert run_cli.run() == 0
    text = run_cli.todo.read_text()
    assert "ISTE-782 Project Presentation** (dropbox): due in 5 days, not submitted." in text
    assert text.count("<!-- schole:") == 1
    assert run_cli.run() == 0
    assert run_cli.todo.read_text() == text
    assert not run_cli.alerts.exists()


def test_cli_dry_run_writes_and_records_nothing(run_cli, tmp_path):
    assert run_cli.run("--dry-run") == 0
    assert run_cli.todo.read_text() == TODO
    assert not (tmp_path / "state").exists()


def test_cli_pushes_on_the_due_day_once(run_cli):
    run_cli.clock.now_at = datetime(2026, 12, 7, 12, tzinfo=UTC)
    assert run_cli.run() == 0
    assert run_cli.run() == 0
    pushes = [json.loads(x) for x in run_cli.alerts.read_text().splitlines()]
    assert [(p["kind"], p["repo"], p["wake"]) for p in pushes] == [("schole-due", "ISTE-782", True)]
    assert "due today, not submitted" in pushes[0]["text"] and "<!--" not in pushes[0]["text"]


def test_cli_login_failure_gets_a_line_until_it_reads_again(run_cli):
    signed_out = lambda path: (403, "{}")  # noqa: E731
    assert run_cli.run(site=signed_out) == 3
    assert run_cli.run(site=signed_out) == 3
    text = run_cli.todo.read_text()
    assert text.count("Course site (schole) needs login") == 1
    assert len(run_cli.alerts.read_text().splitlines()) == 1  # pushed once a day
    from test_schole_ledger import Site

    assert run_cli.run(site=Site(run_cli.pages)) == 0
    assert "needs login" not in run_cli.todo.read_text()


def test_cli_a_read_drops_a_login_line_its_state_forgot(run_cli, tmp_path):
    # The line is in the file but not in the state (the state was reset, or a run dropped the
    # key while the file write failed): a good read must still remove it.
    stale = remind.login_line("needs login")
    run_cli.todo.write_text(remind.set_line(TODO, remind.LOGIN_KEY, stale))
    assert "schole:login" in run_cli.todo.read_text()
    assert run_cli.run() == 0
    assert "schole:login" not in run_cli.todo.read_text()


def test_cli_a_file_that_is_not_utf8_is_a_reason_not_a_traceback(run_cli, tmp_path):
    raw = TODO.encode() + b"\xff\n"
    run_cli.todo.write_bytes(raw)
    assert run_cli.run() == 1
    assert run_cli.todo.read_bytes() == raw
    assert not (tmp_path / "state" / "remind-state.json").exists()


def test_cli_without_a_heading_records_nothing_so_it_retries(run_cli, tmp_path):
    run_cli.todo.write_text("# Something else\n")
    assert run_cli.run() == 1
    assert not (tmp_path / "state" / "remind-state.json").exists()


def test_a_due_day_push_is_sent_once_even_if_the_due_date_moves_and_back():
    today = mk(days=0)
    p = remind.plan(led(today), {}, {}, NOW, NY)
    assert len(p.pushes) == 1
    p.pushed(today.key, NOW.date().isoformat())
    later = mk(days=1)
    p = remind.plan(led(later), {today.key: today.fingerprint()}, p.state, NOW, NY)
    p = remind.plan(led(today), {later.key: later.fingerprint()}, p.state, NOW, NY)
    assert today.key in p.lines and not p.pushes


def test_rewrite_reads_again_when_the_file_is_saved_meanwhile(tmp_path):
    path = tmp_path / "needs-you.md"
    path.write_text(TODO)
    calls = []

    def change(text):
        calls.append(text)
        if len(calls) == 1:  # another writer saves while this one works
            path.write_text(text + "- someone else's line\n")
            os.utime(path, ns=(1, 1))
        return remind.set_line(text, "k", "- mine <!-- schole:k -->")

    assert remind.rewrite(path, change) == "written"
    final = path.read_text()
    assert "someone else's line" in final and "- mine" in final and len(calls) == 2


def test_rewrite_changes_a_symlinked_file_at_its_target(tmp_path):
    real = tmp_path / "briefing" / "needs-you.md"
    real.parent.mkdir()
    real.write_text(TODO)
    link = tmp_path / "needs-you.md"
    link.symlink_to(real)
    assert (
        remind.rewrite(link, lambda t: remind.set_line(t, "k", "- x <!-- schole:k -->"))
        == "written"
    )
    assert link.is_symlink() and "- x" in real.read_text()


def test_lines_of_unknown_state_go_once_long_past():
    topic = ledger.Item(C, "discussion", "5", "Post", due_in(-8), None, "posts not checked", None)
    event = ledger.Item(C, "event", "6", "Exam", due_in(-1), None, "calendar event", None)
    late = mk(days=-30)  # not submitted: its line stays until the user removes it
    sent = {i.key: {"stage": "overdue"} for i in (topic, event, late)}
    seen = {i.key: i.fingerprint() for i in (topic, event, late)}
    p = remind.plan(led(topic, event, late), seen, sent, NOW, NY)
    assert p.lines == {topic.key: None, event.key: None}
    assert set(p.state) == {late.key}
    soon = ledger.Item(C, "event", "7", "Exam", due_in(3), None, "calendar event", None)
    p = remind.plan(
        led(soon), {soon.key: soon.fingerprint()}, {soon.key: {"stage": "new"}}, NOW, NY
    )
    assert not p.lines


def test_rewrite_keeps_the_file_mode(tmp_path):
    path = tmp_path / "needs-you.md"
    path.write_text(TODO)
    path.chmod(0o600)
    assert (
        remind.rewrite(path, lambda t: remind.set_line(t, "k", "- x <!-- schole:k -->"))
        == "written"
    )
    assert path.stat().st_mode & 0o777 == 0o600


def test_remind_keeps_its_own_seen_record(run_cli, tmp_path):
    from schole import ledger as led_mod

    led_file = tmp_path / "state" / "ledger-state.json"
    led_mod.save_state(led_file, {"anything": "x"})  # a schole-ledger --record by hand
    assert run_cli.run() == 0
    _, seen = remind.load_state(tmp_path / "state" / "remind-state.json")
    assert seen and "anything" not in seen and led_mod.load_state(led_file) == {"anything": "x"}


def test_a_failed_first_run_does_not_make_everything_new(run_cli, tmp_path):
    assert run_cli.run(site=lambda path: (403, "{}")) == 3
    _, seen = remind.load_state(tmp_path / "state" / "remind-state.json")
    assert seen is None
    from test_schole_ledger import Site

    assert run_cli.run(site=Site(run_cli.pages)) == 0
    assert run_cli.todo.read_text().count("<!-- schole:") == 1  # the due-soon line only


def test_a_midnight_deadline_is_pushed_the_morning_before():
    item = ledger.Item(C, "dropbox", "1", "A", datetime(2026, 12, 8, 0, 0, tzinfo=NY), None,
                       "x", True)  # fmt: skip
    morning = datetime(2026, 12, 7, 7, 0, tzinfo=NY)
    assert remind.stage(item, False, morning) == "0"
    p = remind.plan(led(item), {item.key: item.fingerprint()}, {}, morning, NY)
    assert len(p.pushes) == 1
    assert "Tue 12-08 12:00 AM" in (p.lines[item.key] or "") and "due tomorrow" in (
        p.lines[item.key] or ""
    )
    after = datetime(2026, 12, 8, 7, 0, tzinfo=NY)
    assert remind.stage(item, False, after) == "overdue"


@pytest.mark.parametrize("error", ["playwright", "permission"])
def test_a_browser_or_allowlist_failure_takes_the_failure_path(run_cli, error):
    def broken(path):
        if error == "permission":
            raise PermissionError(f"schole refuses to request {path!r}")
        exc = type("Error", (Exception,), {"__module__": "playwright._impl._errors"})
        raise exc("net::ERR_NAME_NOT_RESOLVED")

    assert run_cli.run(site=broken) == 4
    assert "Course site (schole) could not be read" in run_cli.todo.read_text()
    assert len(run_cli.alerts.read_text().splitlines()) == 1


def test_crlf_files_keep_their_line_endings(tmp_path):
    path = tmp_path / "needs-you.md"
    path.write_bytes(TODO.replace("\n", "\r\n").encode())
    change = lambda t: remind.set_line(t, "k", "- x <!-- schole:k -->")  # noqa: E731
    assert remind.rewrite(path, change) == "written"
    assert remind.rewrite(path, lambda t: remind.set_line(t, "k", "- y <!-- schole:k -->")) == (
        "written"
    )
    data = path.read_bytes()
    assert b"- y <!-- schole:k -->\r\n" in data and b"\n" not in data.replace(b"\r\n", b"")


def test_a_marker_in_an_item_name_is_dropped():
    item = mk("Evil <!-- schole:1231594:dropbox:9 -->", days=1)
    text = remind.line(item, "1", NOW, NY)
    assert text.count("<!--") == 1 and text.endswith(f"<!-- schole:{item.key} -->")


def test_only_the_needs_you_heading_takes_new_lines():
    text = "# Needs your review\n\n- a\n\n# Needs you\n\n- b\n\n# Later\n\n- c\n"
    out = remind.set_line(text, "k", "- new <!-- schole:k -->")
    assert out is not None
    assert out.index("- new") > out.index("- b") and out.index("- new") < out.index("# Later")
    assert remind.set_line("# Needs your review\n", "k", "- x") is None


def test_a_malformed_state_key_is_ignored():
    p = remind.plan(led(), {}, {"oddkey": {"stage": "1"}, "7:x": {"stage": "2"}}, NOW, NY)
    assert p.lines == {}


def test_a_bare_run_records_nothing_so_the_timer_run_still_writes_and_pushes(run_cli, tmp_path):
    run_cli.clock.now_at = datetime(2026, 12, 7, 12, tzinfo=UTC)
    assert cli.main(["remind"]) == 0  # by hand, without the unit's environment
    assert not (tmp_path / "state" / "remind-state.json").exists()
    assert run_cli.run() == 0
    assert "due today, not submitted" in run_cli.todo.read_text()
    assert len(run_cli.alerts.read_text().splitlines()) == 1


def test_a_push_without_an_alerts_file_is_not_recorded_as_sent(run_cli, tmp_path):
    run_cli.clock.now_at = datetime(2026, 12, 7, 12, tzinfo=UTC)
    assert cli.main(["remind", "--needs-you", str(run_cli.todo)]) == 0
    sent, _ = remind.load_state(tmp_path / "state" / "remind-state.json")
    assert all("pushed" not in v for v in sent.values())
    assert run_cli.run() == 0
    assert len(run_cli.alerts.read_text().splitlines()) == 1


def test_an_unwritable_alerts_file_is_retried(run_cli, tmp_path, capsys):
    run_cli.clock.now_at = datetime(2026, 12, 7, 12, tzinfo=UTC)
    run_cli.alerts.mkdir()  # a folder where the file should be: every append fails
    assert run_cli.run() == 0
    assert "could not write" in capsys.readouterr().err
    sent, _ = remind.load_state(tmp_path / "state" / "remind-state.json")
    assert all("pushed" not in v for v in sent.values())
    run_cli.alerts.rmdir()
    assert run_cli.run() == 0
    assert len(run_cli.alerts.read_text().splitlines()) == 1


def test_a_due_time_moved_within_a_stage_rewrites_the_line_without_a_new_push():
    item = mk(days=0)
    p = remind.plan(led(item), {}, {}, NOW, NY)
    p.pushed(item.key, NOW.date().isoformat())
    earlier = ledger.Item(C, "dropbox", item.id, item.name, due_in(0, hour=17, minute=0), None,
                          "x", True)  # fmt: skip
    p2 = remind.plan(led(earlier), {item.key: item.fingerprint()}, p.state, NOW, NY)
    assert "Mon 11-30 5:00 PM" in (p2.lines[item.key] or "") and not p2.pushes
    p3 = remind.plan(led(earlier), {}, p2.state, NOW, NY)
    assert not p3.lines


def test_a_due_date_moved_far_out_says_it_changed():
    item = mk(days=2)
    p = remind.plan(led(item), {}, {}, NOW, NY)
    later = mk(days=30)
    p2 = remind.plan(led(later), {item.key: item.fingerprint()}, p.state, NOW, NY)
    assert "its date changed, not submitted" in (p2.lines[item.key] or "")


@pytest.mark.parametrize(
    "name", ["Evil <!-- schole:K -->", "<!<!---- schole:K ---->>", "a <b> c", "<<<>>>"]
)
def test_no_item_name_can_carry_a_marker(name):
    text = remind.line(mk(name, days=1), "1", NOW, NY)
    assert text.count("<!--") == 1 and text.count("-->") == 1
    assert text.endswith(f"<!-- schole:{mk().key} -->")


def test_a_state_change_within_a_stage_rewrites_the_line():
    unknown = mk(days=1, todo=None)
    p = remind.plan(led(unknown), {}, {}, NOW, NY)
    assert "state not checked" in (p.lines[unknown.key] or "")
    known = mk(days=1, todo=True)
    p2 = remind.plan(led(known), {unknown.key: unknown.fingerprint()}, p.state, NOW, NY)
    assert "not submitted" in (p2.lines[known.key] or "") and not p2.pushes


def test_a_marker_in_the_course_name_is_dropped():
    course = d2l.Course(8, "Seminar <!-- schole:8:quiz:1 -->", "SEMINAR")
    item = ledger.Item(course, "dropbox", "2", "Paper", due_in(1), None, "x", True)
    text = remind.line(item, "1", NOW, NY)
    assert text.count("<!--") == 1 and text.endswith("<!-- schole:8:dropbox:2 -->")


def test_an_item_renamed_optional_loses_its_line():
    item = mk(days=1)
    p = remind.plan(led(item), {}, {}, NOW, NY)
    bonus = mk("Assignment 4 (bonus)", days=1)
    p2 = remind.plan(led(bonus), {item.key: item.fingerprint()}, p.state, NOW, NY)
    assert p2.lines == {item.key: None} and item.key not in p2.state


def test_lines_of_a_course_that_left_the_term_go_unless_nothing_read():
    sent = {"999:dropbox:1": {"stage": "2"}}
    p = remind.plan(led(mk(days=30)), None, sent, NOW, NY)
    assert p.lines == {"999:dropbox:1": None}
    p = remind.plan([], {}, sent, NOW, NY)
    assert not p.lines and "999:dropbox:1" in p.state


def test_a_heading_on_the_last_line_takes_new_lines():
    assert remind.set_line("# Needs you", "k", "- x <!-- schole:k -->") == (
        "# Needs you\n- x <!-- schole:k -->\n"
    )


def test_the_state_is_recorded_before_a_closed_pipe_can_stop_the_run(
    run_cli, tmp_path, monkeypatch
):
    import builtins

    real = builtins.print

    def closed(*args, **kw):
        if kw.get("file") is None and args and str(args[0]).startswith(str(run_cli.todo)):
            raise BrokenPipeError
        real(*args, **kw)

    monkeypatch.setattr(builtins, "print", closed)
    with pytest.raises(BrokenPipeError):
        run_cli.run()
    sent, _ = remind.load_state(tmp_path / "state" / "remind-state.json")
    assert any(":dropbox:" in k for k in sent)


def test_every_list_failing_is_a_failed_read(run_cli):
    def lists_fail(path):
        if path == d2l.ENROLLMENTS:
            return run_cli.pages[path]
        return 0, ""

    assert run_cli.run(site=lists_fail) == 4
    assert "could not be read (every list failed)" in run_cli.todo.read_text()


def test_a_bom_and_bad_bytes_in_the_to_do_file(tmp_path):
    path = tmp_path / "needs-you.md"
    path.write_text("\ufeff# Needs you\n\n- a\n", encoding="utf-8")
    assert remind.rewrite(path, lambda t: remind.set_line(t, "k", "- x <!-- schole:k -->")) == (
        "written"
    )
    assert path.read_text(encoding="utf-8").startswith("\ufeff# Needs you")
    path.write_bytes(b"# Needs you\n\xff\xfe\n")
    assert remind.rewrite(path, lambda t: t).startswith("could not write")


def test_a_done_item_stays_done_when_its_state_cannot_be_read():
    todo = mk(days=0)
    p = remind.plan(led(todo), {}, {}, NOW, NY)
    done = mk(days=0, todo=False)
    p = remind.plan(led(done), {todo.key: todo.fingerprint()}, p.state, NOW, NY)
    assert p.lines == {todo.key: None} and p.state[todo.key] == {"stage": "done"}
    unknown = mk(days=0, todo=None)
    p2 = remind.plan(led(unknown), {todo.key: todo.fingerprint()}, p.state, NOW, NY)
    assert not p2.lines and not p2.pushes
    reopened = mk(days=0, todo=True)  # the instructor asks for it again
    p3 = remind.plan(led(reopened), {todo.key: todo.fingerprint()}, p.state, NOW, NY)
    assert "due today, not submitted" in (p3.lines[todo.key] or "")


def test_an_item_done_at_the_first_run_writes_no_line():
    p = remind.plan(led(mk(days=1, todo=False)), None, {}, NOW, NY)
    assert not p.lines and p.state[mk().key] == {"stage": "done"}


def test_a_reopened_item_far_out_is_still_reminded_when_its_state_is_unknown_later():
    done = mk(days=20, todo=False)
    p = remind.plan(led(done), None, {}, NOW, NY)
    reopened = mk(days=20, todo=True)
    p = remind.plan(led(reopened), {done.key: done.fingerprint()}, p.state, NOW, NY)
    assert p.state.get(done.key, {}).get("stage") != "done"
    later = NOW + timedelta(days=20)
    unknown = mk(days=20, todo=None)
    p2 = remind.plan(led(unknown), {done.key: done.fingerprint()}, p.state, later, NY)
    assert p2.pushes and "due today" in (p2.lines[done.key] or "")


def test_no_course_for_the_term_gets_its_own_line(run_cli):
    def none(path):
        return 200, json.dumps({"Items": [], "PagingInfo": {"HasMoreItems": False}})

    assert run_cli.run(site=none) == 5
    text = run_cli.todo.read_text()
    assert "found no course for the term" in text and "--term" in text


@pytest.mark.parametrize(
    ("reply", "code", "says", "never"),
    [
        ((403, "{}"), 3, "run `!schole-login`", "by hand"),
        ((500, "{}"), 4, "run `schole-remind` by hand", "schole-login"),
    ],
)
def test_the_failure_line_names_the_right_fix(run_cli, reply, code, says, never):
    assert run_cli.run(site=lambda path: reply) == code
    line = next(x for x in run_cli.todo.read_text().splitlines() if "schole:login" in x)
    assert says in line and never not in line
    alert = json.loads(run_cli.alerts.read_text().splitlines()[0])
    assert alert["kind"] == ("schole-login" if code == 3 else "schole-read")
    assert alert["branch"] == (
        "needs login" if code == 3 else "could not be read (enrollments returned HTTP 500)"
    )


def test_the_unit_never_retries_what_needs_the_user():
    from pathlib import Path

    unit = Path(remind.__file__).parent.parent / "systemd" / "schole-remind.service"
    keys, section = {}, ""
    for raw in unit.read_text().splitlines():
        text = raw.strip()
        if text.startswith("["):
            section = text.strip("[]")
        elif "=" in text and not text.startswith("#"):
            key, value = text.split("=", 1)
            keys[(section, key)] = value
    assert keys[("Unit", "StartLimitIntervalSec")] == "2h"
    assert keys[("Unit", "StartLimitBurst")] == "4"
    assert keys[("Service", "Restart")] == "on-failure"
    assert set(keys[("Service", "RestartPreventExitStatus")].split()) == {"3", "5"}


def exec_start(home, *, installed: str | None):
    """Run the unit's ExecStart in HOME, whose cache holds two versions; the older is newer by
    date, as an update can leave it."""
    import shlex
    import subprocess
    from pathlib import Path

    cache = home / ".claude" / "plugins" / "cache" / "techne" / "schole"
    for version, when in (("current", 1_000), ("older", 2_000)):
        script = cache / version / "bin" / "schole-remind"
        script.parent.mkdir(parents=True)
        script.write_text(f"#!/bin/bash\necho {version}\n")
        script.chmod(0o755)
        for path in (script, script.parent, script.parent.parent):
            os.utime(path, (when, when))
    if installed:
        entry = {"scope": "user", "installPath": str(cache / installed)}
        (home / ".claude" / "plugins" / "installed_plugins.json").write_text(
            json.dumps({"version": 2, "plugins": {"schole@techne": [entry]}})
        )
    unit = Path(remind.__file__).parent.parent / "systemd" / "schole-remind.service"
    (line,) = [x for x in unit.read_text().splitlines() if x.startswith("ExecStart=")]
    return subprocess.run(
        shlex.split(line.removeprefix("ExecStart=")),
        env={"HOME": str(home), "PATH": os.environ["PATH"]},
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


def test_the_unit_starts_the_installed_version_not_the_newest_folder(tmp_path):
    proc = exec_start(tmp_path, installed="current")
    assert (proc.returncode, proc.stdout) == (0, "current\n"), proc.stderr


def test_the_unit_fails_with_a_reason_when_nothing_is_installed(tmp_path):
    proc = exec_start(tmp_path, installed=None)
    assert proc.returncode != 0 and "installed_plugins.json" in proc.stderr
