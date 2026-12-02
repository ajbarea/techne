import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from schole import d2l, ledger

NY = ZoneInfo("America/New_York")
FIXTURE = Path(__file__).parent / "fixtures" / "schole_ledger" / "site.json"
ISTE, QF, RF = 1231594, 1229589, 1231367
LE = d2l.LE
NOW = datetime(2026, 11, 18, 23, 0, tzinfo=UTC)  # the day Assignment 4's files were downloaded
COURSES = [
    (ISTE, "ISTE78201.2261", "ISTE.476/782.01 - Visual Analytics"),
    (QF, "CISC82001.2261", "CISC.820.01 - Quantitative Foundations"),
    (RF, "CISC81001.2261", "CISC.810.01 - Research Foundations"),
]
CALENDAR = "/calendar/events/myEvents/?"


def enrollments(units=COURSES):
    items = [{"OrgUnit": {"Id": ou, "Code": code, "Name": name}} for ou, code, name in units]
    return json.dumps({"Items": items, "PagingInfo": {"HasMoreItems": False}})


class Site:
    """Replays recorded GETs. A calendar request matches by route, since its window moves with
    the time the test runs at; every request must pass the allowlist."""

    def __init__(self, pages):
        self.pages = pages
        self.seen = []

    def __call__(self, path):
        assert d2l.allowed(path), path
        self.seen.append(path)
        if path in self.pages:
            status, body = self.pages[path]
            return status, body
        if CALENDAR in path:
            route = path.split("?")[0]
            for k, v in self.pages.items():
                if k.split("?")[0] == route and "bookmark=" not in k:
                    return tuple(v)
        return 404, ""


def recorded(on_nov_18=True):
    pages = {k: tuple(v) for k, v in json.loads(FIXTURE.read_text()).items()}
    pages[d2l.ENROLLMENTS] = (200, enrollments())
    if on_nov_18:
        for folder in (2298674, 2296092):  # Assignment 4 and Teamwork Assessment, in Dec 01
            pages[f"{LE}/{ISTE}/dropbox/folders/{folder}/submissions/mysubmissions/"] = (200, "[]")
    return pages


def run(pages, seen=None, now=NOW, only_open=False):
    out, state, ledgers = ledger.run_lines(Site(pages), "2261", now, NY, seen, only_open)
    return out, state, ledgers


def item(lines, name, course="ISTE.476/782.01 - Visual Analytics"):
    found = [x for x in lines if x.startswith(f"ITEM {course} :: ") and f":: {name} ::" in x]
    assert len(found) == 1, (name, found)
    return found[0]


# The Power BI miss (techne#479): ISTE-782 Assignment 4, posted mid-November and due Dec 07,
# never reached a sweep, which lists only what falls due within 14 days.
def test_assignment_4_was_invisible_to_the_sweep_on_nov_18():
    pages = recorded()
    for ou in (ISTE, QF, RF):
        pages.setdefault(f"{LE}/{ou}/news/", (200, "[]"))
        pages.setdefault(f"{LE}/{ou}/content/toc", (200, '{"Modules": []}'))
    lines = d2l.sweep(Site(pages), "2261", NOW - timedelta(days=1), NOW, NY)
    assert not any("Assignment 4" in x for x in lines)


def test_the_ledger_shows_assignment_4_new_and_not_submitted_on_nov_18():
    day_before, _, _ = run(recorded())
    _, state, _ = run(recorded())
    del state[f"{ISTE}:dropbox:2298674"]  # the run before it was posted
    lines, _, _ = run(recorded(), seen=state)
    assert item(lines, "Assignment 4") == (
        "ITEM ISTE.476/782.01 - Visual Analytics :: dropbox :: Assignment 4 :: "
        "due Mon Dec 07 23:59 EST :: NOT SUBMITTED :: NEW"
    )
    assert sum(":: NEW" in x for x in lines) == 1
    assert not any(":: NEW" in x for x in day_before)  # a first run marks nothing


def test_real_states_resolve_for_every_item_kind():
    lines, _, ledgers = run(recorded(on_nov_18=False), now=datetime(2026, 12, 2, 12, tzinfo=UTC))
    assert [x for x in lines if not x.startswith("ITEM ")] == [
        "OK ISTE.476/782.01 - Visual Analytics :: dropbox 15 quizzes 0 discussions 2 events 0",
        "OK CISC.820.01 - Quantitative Foundations :: dropbox 5 quizzes 15 discussions 0 events 0",
        "OK CISC.810.01 - Research Foundations :: dropbox 8 quizzes 0 discussions 0 events 1",
    ]
    assert item(lines, "Assignment 4").endswith(":: submitted Dec 01")
    # a group folder: the list page titles it "Group 2: Proposal Lightning Talk"
    assert item(lines, "Proposal Lightning Talk").endswith(":: submitted Nov 01 by the group")
    assert item(lines, "Project Presentation").endswith(":: NOT SUBMITTED")
    qf = "CISC.820.01 - Quantitative Foundations"
    assert item(lines, "Quiz 2", qf).endswith(":: due date missing :: attempted 1/1")
    assert item(lines, "Quiz 2.1", qf).endswith(":: attempted 1/1")
    # a closed folder refuses mysubmissions (403); its state comes from the list page
    rf = "CISC.810.01 - Research Foundations"
    assert item(lines, "Cooking Assignment #1", rf).endswith(":: 1 submitted (list page)")
    assert item(lines, "CISC.810.01 - Research Foundations", rf).endswith(
        ":: event :: CISC.810.01 - Research Foundations :: on Tue Nov 24 11:00 EST"
        " :: calendar event"
    )
    assert item(lines, "Declare your project teams here!").endswith(
        ":: due date missing :: posts not checked"
    )
    assert sum(len(x.items) for x in ledgers) == 46


def test_open_lists_only_items_not_known_done():
    lines, _, _ = run(recorded(), only_open=True)
    items = [x for x in lines if x.startswith("ITEM ")]
    assert items and not any("submitted " in x and "NOT" not in x for x in items)
    assert any(":: Assignment 4 ::" in x for x in items)
    assert any(":: posts not checked" in x for x in items)  # unknown stays listed


def test_a_failed_list_keeps_its_state_and_is_named():
    pages = recorded()
    _, state, _ = run(pages)
    pages[f"{LE}/{QF}/quizzes/"] = (500, "")
    lines, again, _ = run(pages, seen=state)
    assert "APIFAIL CISC.820.01 - Quantitative Foundations :: quizzes:500" in lines
    assert {k for k in again if k.startswith(f"{QF}:quiz:")} == {
        k for k in state if k.startswith(f"{QF}:quiz:")
    }
    restored, _, _ = run(recorded(), seen=again)
    assert not any(":: NEW" in x for x in restored)


def test_a_changed_due_date_is_new_changed():
    pages = recorded()
    _, state, _ = run(pages)
    folders = json.loads(pages[f"{LE}/{ISTE}/dropbox/folders/"][1])
    for f in folders:
        if f["Name"] == "Project Presentation":
            f["DueDate"] = "2026-12-09T04:59:59.000Z"
    pages[f"{LE}/{ISTE}/dropbox/folders/"] = (200, json.dumps(folders))
    lines, _, _ = run(pages, seen=state)
    assert item(lines, "Project Presentation").endswith(":: NOT SUBMITTED :: NEW (changed)")


C = d2l.Course(7, "Course", "X.2261")


@pytest.mark.parametrize(
    ("entries", "want"),
    [
        ([], ("NOT SUBMITTED", True)),
        ([{"Entity": {"EntityType": "User"}, "Submissions": []}], ("NOT SUBMITTED", True)),
        (
            [
                {
                    "Entity": {"EntityType": "User"},
                    "Submissions": [
                        {"SubmissionDate": "2026-11-02T01:00:00.000Z"},
                        {"SubmissionDate": "2026-11-18T19:32:05.323Z"},
                    ],
                }
            ],
            ("submitted Nov 18", False),
        ),
        (
            [{"Entity": {"EntityType": "Group"}, "Submissions": [{"SubmissionDate": None}]}],
            ("submitted date unknown by the group", False),
        ),
        (
            [{"Submissions": [], "Feedback": {"IsGraded": True}}],
            ("graded with no submission", False),
        ),
        ({"Errors": []}, ("state unknown", None)),
        (None, ("state unknown", None)),
        (["x", 3], ("NOT SUBMITTED", True)),
    ],
)
def test_own_submission_cases(entries, want):
    assert ledger.own_submission(entries) == want


@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("Quiz 1 Available on Aug 27 1 / 1", ("attempted 1/1", False)),
        ("Quiz 1 0 / 2", ("NOT ATTEMPTED 0/2", True)),
        ("Quiz 1 3 / Unlimited", ("attempted 3/Unlimited", False)),
        ("Quiz 1 Feedback: On Attempt", ("attempts unknown", None)),
    ],
)
def test_quiz_attempts_from_the_list_row(text, want):
    assert ledger.attempts(d2l.Row("Quiz 1", text)) == want
    assert ledger.attempts(None) == ("attempts unknown (no row)", None)


def test_find_row_by_title_group_prefix_and_untitled_fallback():
    rows = [
        d2l.Row("Quiz 2.1", "Quiz 2.1 1 / 1"),
        d2l.Row("Quiz 2", "Quiz 2 0 / 1"),
        d2l.Row("Group 2: Talk", "Group 2: TalkDue on Oct 30 1 Submission"),
        d2l.Row(None, "Lab 1Due on Oct 1 Not Submitted"),
        d2l.Row(None, "Lab 10Due on Oct 9 1 Submission"),
    ]
    assert d2l.find_row(rows, "Quiz 2") == rows[1]
    assert d2l.find_row(rows, "Talk", group=True) == rows[2]
    assert d2l.find_row(rows, "Talk") is None  # a group prefix only for a group folder
    assert d2l.find_row(rows, "Lab 1") == rows[3]
    assert d2l.find_row(rows, "Lab") is None
    assert d2l.find_row(rows, "  ") is None


def test_rows_take_the_title_from_the_first_cell_only():
    html = (
        "<table><tr><th><label><strong>Closed one</strong></label><strong>Due on Oct 1</strong>"
        "</th><td><a>1 Submission, 1 File</a></td></tr>"
        "<tr><td><a><strong>Group 2: Open</strong></a></td><td><a>Not Submitted</a></td></tr>"
        "<tr><td>no title</td><td><a>2 Submissions</a></td></tr></table>"
    )
    assert [r.title for r in d2l.rows(html)] == ["Closed one", "Group 2: Open", None]


def test_object_pages_follow_the_bookmark_not_the_server_url():
    base = f"{LE}/7/quizzes/"
    site = Site(
        {
            base: (
                200,
                json.dumps({"Objects": [{"a": 1}], "Next": "https://x/QUIZZES/?bookmark=a%2Fb"}),
            ),
            base + "?bookmark=a%2Fb": (200, json.dumps({"Objects": [{"a": 2}], "Next": None})),
        }
    )
    assert ledger.object_pages(site, base) == ([{"a": 1}, {"a": 2}], 200)
    assert site.seen == [base, base + "?bookmark=a%2Fb"]


@pytest.mark.parametrize("nxt", ["https://x/quizzes/", "https://x/quizzes/?bookmark=b"])
def test_object_pages_refuse_a_missing_or_repeated_bookmark(nxt):
    base = f"{LE}/7/quizzes/"
    page = (200, json.dumps({"Objects": [], "Next": nxt}))
    with pytest.raises(d2l.SiteError, match="usable bookmark"):
        ledger.object_pages(Site({base: page, base + "?bookmark=b": page}), base)


def test_hidden_inactive_and_idless_entries_are_skipped():
    folders = [
        {"Id": 1, "Name": "Shown", "DueDate": None},
        {"Id": 2, "Name": "Hidden", "IsHidden": True},
        {"Id": True, "Name": "Bool id"},
        {"Name": "No id"},
        "junk",
    ]
    quizzes = {"Objects": [{"QuizId": 5, "Name": "Off", "IsActive": False}], "Next": None}
    pages = {
        f"{LE}/7/dropbox/folders/": (200, json.dumps(folders)),
        f"{LE}/7/dropbox/folders/1/submissions/mysubmissions/": (200, "[]"),
        f"{LE}/7/quizzes/": (200, json.dumps(quizzes)),
        f"{LE}/7/discussions/forums/": (
            200,
            json.dumps([{"ForumId": 3, "IsHidden": True}, {"ForumId": 4}]),
        ),
        f"{LE}/7/discussions/forums/4/topics/": (
            200,
            json.dumps(
                [{"TopicId": 8, "Name": "Open"}, {"TopicId": 9, "Name": "Hid", "IsHidden": True}]
            ),
        ),
    }
    led = ledger.course_ledger(Site(pages), C, NOW)
    assert [(i.kind, i.name) for i in led.items] == [("dropbox", "Shown"), ("discussion", "Open")]
    assert led.failed == {"event": "calendar:404"}


def test_optional_comes_from_the_name_only():
    def make(name):
        return ledger.Item(C, "dropbox", "1", name, None, None, "NOT SUBMITTED", True)

    assert make("Bonus reading").optional and make("Extra-credit lab").optional
    assert not make("Homework 5").optional and not make("Optionality study").optional


def test_ledger_requests_stay_on_the_allowlist():
    site = Site(recorded())
    ledger.ledger(site, "2261", NOW)
    assert site.seen and all(d2l.allowed(p) for p in site.seen)


@pytest.mark.parametrize(
    "path",
    [
        f"{LE}/1/dropbox/folders/2/submissions/mysubmissions/",
        f"{LE}/1/quizzes/",
        f"{LE}/1/quizzes/?bookmark=abc",
        f"{LE}/1/quizzes/?bookmark=a~b%2F",
        f"{LE}/1/discussions/forums/",
        f"{LE}/1/discussions/forums/3/topics/",
        f"{LE}/1/calendar/events/myEvents/?startDateTime=2026-01-01T00:00:00.000Z"
        "&endDateTime=2027-01-01T00:00:00.000Z",
        "/d2l/lms/quizzing/user/quizzes_list.d2l?ou=1",
    ],
)
def test_allowlist_admits_the_ledger_paths(path):
    assert d2l.allowed(path)


@pytest.mark.parametrize(
    "path",
    [
        f"{LE}/1/dropbox/folders/2/submissions/",
        f"{LE}/1/quizzes/5/attempts/",
        f"{LE}/1/discussions/forums/3/topics/4/posts/",
        f"{LE}/1/content/topics/4/file",
        f"{LE}/1/calendar/events/myEvents/?startDateTime=x&endDateTime=y",
        "/d2l/lms/quizzing/user/quiz_summary.d2l?ou=1",
        "/d2l/api/le/1.30/1/dropbox/folders/",
    ],
)
def test_allowlist_refuses_routes_the_ledger_does_not_use(path):
    assert not d2l.allowed(path)


def test_state_round_trip_and_bad_files(tmp_path):
    path = tmp_path / "s" / "ledger-state.json"
    assert ledger.load_state(path) is None
    ledger.save_state(path, {"1:quiz:2": "x"})
    assert ledger.load_state(path) == {"1:quiz:2": "x"}
    assert (path.stat().st_mode & 0o777) == 0o600
    for bad in ("{", '{"version": 2, "items": {}}', '{"version": 1, "items": {"a": 1}}', "[]"):
        path.write_text(bad)
        with pytest.raises(ledger.StateError):
            ledger.load_state(path)


def test_a_failed_list_page_names_its_status():
    pages = {
        f"{LE}/7/dropbox/folders/": (200, json.dumps([{"Id": 1, "Name": "Closed"}])),
        f"{LE}/7/dropbox/folders/1/submissions/mysubmissions/": (403, "{}"),
        "/d2l/lms/dropbox/user/folders_list.d2l?ou=7": (302, ""),
    }
    led = ledger.course_ledger(Site(pages), C, NOW)
    assert led.items[0].state == "LISTFAIL 302 (mysubmissions 403)"
    assert led.items[0].todo is None


@pytest.mark.parametrize("cmd", [["ledger"], ["fetch", "--list"]])
def test_a_damaged_state_file_exits_1_through_the_cli(cmd, tmp_path, monkeypatch, capsys):
    from schole import cli

    home = tmp_path / "home"
    home.mkdir()
    (home / "schole.toml").write_text('site = "https://courses.example.test"\nterm = "2261"\n')
    monkeypatch.setenv("SCHOLE_HOME", str(home))
    monkeypatch.setenv("SCHOLE_STATE_HOME", str(tmp_path / "state"))
    (tmp_path / "state").mkdir()
    for name in ("ledger-state.json", "fetch-state.json"):
        (tmp_path / "state" / name).write_text("{")
    assert cli.main(cmd) == 1
    assert "move it aside" in capsys.readouterr().err


def test_endless_paging_in_one_list_fails_that_list_only():
    pages = recorded()
    page = (200, json.dumps({"Objects": [], "Next": "https://x/quizzes/?bookmark=b"}))
    pages[f"{LE}/{QF}/quizzes/"] = page
    pages[f"{LE}/{QF}/quizzes/?bookmark=b"] = page
    lines, _, ledgers = run(pages)
    assert any(x.startswith("APIFAIL CISC.820.01") and "quiz:" in x for x in lines)
    assert sum(len(x.items) for x in ledgers) == 46 - 15


def test_a_browser_timeout_on_one_list_fails_that_list_only(capsys):
    from schole import cli

    class Timeout(Exception):
        __module__ = "playwright._impl._errors"

    pages = recorded()

    class Response:
        def __init__(self, reply):
            self.status, self.body = reply

        def text(self):
            return self.body

    class Request:
        def get(self, url, **kw):
            path = url.removeprefix("https://x.test")
            if path.endswith("/quizzes/"):
                raise Timeout("Timeout 30000ms exceeded")
            return Response(Site(pages)(path))

    ctx = type("Ctx", (), {"request": Request()})()
    lines, _, ledgers = ledger.run_lines(cli.getter(ctx, "https://x.test"), "2261", NOW, NY, None)
    assert "APIFAIL CISC.820.01 - Quantitative Foundations :: quizzes:0" in lines
    assert sum(len(x.items) for x in ledgers) == 46 - 15
    assert "Timeout 30000ms" in capsys.readouterr().err
