"""The skip list (techne#546): an item the user skips never prints as DUE or PASTDUE, never gets
a ledger ITEM line and never reaches the to-do file; an unlisted item still does."""

import contextlib
import tomllib
from datetime import timedelta

import pytest
import test_schole_remind
from schole import cli, config, d2l, ledger, remind, skiplist
from test_schole_d2l import NOW, NY, SINCE, Site, course_pages, enrollments, iso

ML = d2l.Course(11, "CSCI.739.01 - TopicsinArtificialIntelligence", "CSCI73901.2261")
COLLOQ = d2l.Course(12, "CISC.896.01 - Colloquium", "CISC89601.2261")
OTHER = d2l.Course(13, "CISC.820.01 - Quantitative Foundations", "CISC82001.2261")
# AJ's own entries, as seeded in his schole.toml
SEED = """
[[skip]]
course = "CSCI.739*"
title = "Homework 5"
reason = "optional bonus; AJ skips bonus work"

[[skip]]
course = "CISC.896*"
title = "Weekly Report*"
reason = "colloquium weekly reports are not done"
"""
SITE = 'site = "https://courses.example.test"\nterm = "2261"\n'
run_cli = test_schole_remind.run_cli  # the schole-remind entry point on the recorded site


def rules(text=SEED):
    data = tomllib.loads(text)
    return skiplist.Lists(*(skiplist.parse(data.get(t, []), t) for t in ("skip", "keep")))


def why(course, name, key=None, rs=None):
    return skiplist.reason(rules() if rs is None else rs, course, key or f"{course.ou}:x:1", name)


def test_the_seed_skips_homework_5_and_every_weekly_report():
    assert why(ML, "Homework 5") == "optional bonus; AJ skips bonus work"
    for n in (1, 14, 15, 30):  # #15 needs no entry of its own
        assert why(COLLOQ, f"Weekly Report #{n}") == "colloquium weekly reports are not done"


@pytest.mark.parametrize(
    ("course", "name"),
    [
        (ML, "Homework 4"),  # an unlisted item in a listed course
        (ML, "Homework 5 resubmission"),  # a glob without * matches the whole title only
        (OTHER, "Weekly Report #15"),  # the title glob needs its course glob too
        (OTHER, "Homework 5"),
    ],
)
def test_unlisted_items_are_kept(course, name):
    assert why(course, name) is None


def test_globs_ignore_case_and_runs_of_spaces_and_match_the_code_too():
    rs = rules('[[skip]]\ncourse = "cisc8960*"\ntitle = "weekly  REPORT*"\nreason = "r"\n')
    assert why(COLLOQ, "Weekly Report  #3", rs=rs) == "r"


def test_an_id_entry_matches_that_item_only():
    rs = rules('[[skip]]\nid = "11:dropbox:42"\nreason = "by id"\n')
    assert why(ML, "Anything", key="11:dropbox:42", rs=rs) == "by id"
    assert why(ML, "Anything", key="11:dropbox:43", rs=rs) is None
    assert why(ML, "Anything", key="11:quiz:42", rs=rs) is None


@pytest.mark.parametrize(
    "name",
    ["Bonus: reading", "Extra Credit: reading", "Optional - paper review", "Optional \u2013 essay",
     "Assignment 4 (bonus)", "Lab 6 [Optional]", "Quiz 2 (extra credit).", "**Bonus**: quiz",
     "Quiz 5 - Extra Credit", "Homework 3: Bonus", "Lab 6 \u2013 optional"],
)  # fmt: skip
def test_a_title_tagged_optional_is_skipped_without_an_entry(name):
    assert why(OTHER, name) == skiplist.OPTIONAL_REASON


@pytest.mark.parametrize(
    "name",
    ["Homework 3 + bonus problem", "Final Project (non-optional)", "Final (not optional)",
     "Lab 4 - optional data, required writeup", "Optionality study", "Bonus reading",
     "Extra-credit lab", "Optional vs Required Features Essay", "Bonus Round Presentation",
     "Lab 6 (optional) and Lab 7 report", "Exam (optional for undergrads)", "Homework 5",
     "Homework 3 Bonus", "Final-optional", "Final Project (non-optional).", "Optional"],
)  # fmt: skip
def test_a_title_that_only_mentions_a_bonus_part_is_kept(name):
    assert why(OTHER, name) is None


def test_a_keep_entry_exempts_a_tagged_title_but_not_an_explicit_skip():
    rs = rules(
        '[[keep]]\ncourse = "CISC.820*"\ntitle = "Bonus*"\nreason = "doing it"\n'
        '[[skip]]\ncourse = "CISC.820*"\ntitle = "Bonus quiz"\nreason = "not that one"\n'
    )
    assert why(OTHER, "Bonus: reading", rs=rs) is None
    assert why(OTHER, "Bonus quiz", rs=rs) == "not that one"
    assert why(ML, "Bonus: reading", rs=rs) == skiplist.OPTIONAL_REASON


def test_brackets_in_a_glob_match_themselves():
    rs = rules('[[skip]]\ncourse = "*"\ntitle = "Homework [5]"\nreason = "r"\n')
    assert why(ML, "Homework [5]", rs=rs) == "r"
    assert why(ML, "Homework 5", rs=rs) is None


@pytest.mark.parametrize(
    ("body", "says"),
    [
        ('skip = "Homework 5"\n', "list of [[skip]] tables"),
        ("skip = [1]\n", "skip entry 1 is int"),
        ('[[skip]]\ncourse = "X*"\ntitle = "Y"\n', "skip entry 1 has no reason"),
        ('[[skip]]\ncourse = "X*"\ntitle = "Y"\nreason = " "\n', "reason must be a non-empty"),
        ('[[skip]]\ntitle = "Y"\nreason = "r"\n', "needs a course"),
        ('[[skip]]\ncourse = "X*"\nreason = "r"\n', "needs a title"),
        ('[[skip]]\nreason = "r"\n', "needs an id"),
        ('[[skip]]\nid = "1:dropbox:2"\ntitle = "Y"\nreason = "r"\n', "both id and title"),
        ('[[skip]]\nid = "Homework 5"\nreason = "r"\n', "is not an item key"),
        ('[[skip]]\nid = 5\nreason = "r"\n', "id must be a non-empty string"),
        ('[[skip]]\ncours = "X*"\ntitle = "Y"\nreason = "r"\n', "unknown key 'cours'"),
        ('[[skip]]\ncourse = "X*"\ntitle = "Y"\nreason = "r"\n[[skip]]\nreason = "r"\n',
         "skip entry 2 needs an id"),
        ('[[keep]]\ntitle = "Y"\nreason = "r"\n', "keep entry 1 needs a course"),
    ],
)  # fmt: skip
def test_a_malformed_entry_is_a_clear_error(tmp_path, body, says):
    (tmp_path / "schole.toml").write_text(SITE + body)
    with pytest.raises(config.ConfigError) as caught:
        config.load(tmp_path)
    assert says in str(caught.value) and "schole.toml" in str(caught.value)


def test_signing_in_still_works_beside_a_malformed_entry(tmp_path, monkeypatch):
    (tmp_path / "schole.toml").write_text(SITE + '[[skip]]\ntitle = "Y"\nreason = "r"\n')
    cfg = config.load(tmp_path, lists=False)
    assert cfg.site == "https://courses.example.test" and cfg.skip == skiplist.EMPTY
    monkeypatch.setenv("SCHOLE_HOME", str(tmp_path))

    @contextlib.contextmanager
    def fake_browser(base, url, headless):
        yield object()

    monkeypatch.setattr(cli, "browser", fake_browser)
    monkeypatch.setattr(cli, "signed_in", lambda ctx, url: True)
    assert cli.main(["login", "--status"]) == 0


def test_every_command_refuses_a_malformed_entry(tmp_path, monkeypatch, capsys):
    (tmp_path / "schole.toml").write_text(SITE + '[[skip]]\ntitle = "Y"\nreason = "r"\n')
    monkeypatch.setenv("SCHOLE_HOME", str(tmp_path))
    monkeypatch.setenv("SCHOLE_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.delenv("SCHOLE_NEEDS_YOU", raising=False)
    for cmd in (["sweep"], ["ledger"], ["remind", "--dry-run"]):
        assert cli.main(cmd) == 1
        assert "skip entry 1 needs a course" in capsys.readouterr().err


def test_a_config_without_skip_loads_as_before(tmp_path):
    (tmp_path / "schole.toml").write_text(SITE)
    assert config.load(tmp_path).skip == skiplist.EMPTY


# The sweep: the 12-08 repro printed `DUE CSCI.739.01 - ... :: Homework 5 :: ...`.


def sweep_site():
    soon, gone = iso(NOW + timedelta(days=1)), iso(NOW - timedelta(hours=2))
    pages = {
        d2l.ENROLLMENTS: enrollments(
            (ML.ou, ML.code, ML.name), (COLLOQ.ou, COLLOQ.code, COLLOQ.name)
        ),
        **course_pages(
            ML.ou,
            folders=[
                {"Id": 1, "Name": "Homework 5", "DueDate": soon},
                {"Id": 2, "Name": "Homework 4", "DueDate": soon},
            ],
            listing="<table><tr><td>Homework 4Due on</td><td>Not Submitted</td></tr></table>",
        ),
        **course_pages(
            COLLOQ.ou,
            folders=[
                {"Id": 3, "Name": "Weekly Report #15", "DueDate": soon},
                {"Id": 4, "Name": "Weekly Report #14", "DueDate": gone},
            ],
        ),
    }
    return Site(pages)


def test_the_sweep_prints_skip_never_due_or_pastdue():
    site = sweep_site()
    rs = rules()
    lines = d2l.sweep(site, "2261", SINCE, NOW, NY, lambda c, k, n: skiplist.reason(rs, c, k, n))
    assert lines.count(f"SKIP {ML.name} :: Homework 5 :: optional bonus; AJ skips bonus work") == 1
    assert not [x for x in lines if x.startswith(("DUE ", "PASTDUE ")) and "Homework 5" in x]
    assert not [x for x in lines if x.startswith(("DUE ", "PASTDUE ")) and "Weekly" in x]
    assert f"SKIP {ML.name} :: Homework 5 :: optional bonus; AJ skips bonus work" in lines
    reason = "colloquium weekly reports are not done"
    assert f"SKIP {COLLOQ.name} :: Weekly Report #15 :: {reason}" in lines
    assert f"SKIP {COLLOQ.name} :: Weekly Report #14 :: {reason}" in lines
    assert any(x.startswith(f"DUE {ML.name} :: Homework 4 ::") for x in lines)
    # a course whose due work is all skipped needs no submissions page
    assert f"/d2l/lms/dropbox/user/folders_list.d2l?ou={COLLOQ.ou}" not in site.seen


def test_the_sweep_command_counts_what_it_skipped(tmp_path, monkeypatch, capsys):
    (tmp_path / "schole.toml").write_text(SITE + SEED)
    monkeypatch.setenv("SCHOLE_HOME", str(tmp_path))
    site = sweep_site()

    @contextlib.contextmanager
    def fake_browser(base, url, headless):
        yield object()

    class Clock(cli.datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW.astimezone(tz)

    monkeypatch.setattr(cli, "browser", fake_browser)
    monkeypatch.setattr(cli, "getter", lambda ctx, url: site)
    monkeypatch.setattr(cli, "datetime", Clock)
    assert cli.main(["sweep", "--since", str(int(SINCE.timestamp()))]) == 0
    out = capsys.readouterr().out
    assert out.splitlines()[0].endswith(": 2 courses, 3 skipped")
    assert "\nDUE " in out and "Homework 5 ::" not in out.split("SKIP", 1)[0]


# The ledger and the reminders.


def test_the_ledger_prints_skip_in_place_of_item():
    item = ledger.Item(COLLOQ, "dropbox", "3", "Weekly Report #15", NOW, None, "NOT SUBMITTED",
                       True, "colloquium weekly reports are not done")  # fmt: skip
    kept = ledger.Item(COLLOQ, "dropbox", "5", "Paper", NOW, None, "NOT SUBMITTED", True)
    out = list(ledger.lines([ledger.CourseLedger(COLLOQ, [item, kept], {})], {}, NY))
    assert f"SKIP {COLLOQ.name} :: dropbox :: Weekly Report #15 :: {item.skipped}" in out
    assert not any(x.startswith("ITEM") and "Weekly" in x for x in out)
    assert any(x.startswith("ITEM") and ":: Paper ::" in x for x in out)


def test_the_ledger_marks_items_from_the_list(monkeypatch):
    from test_schole_ledger import NOW as LNOW
    from test_schole_ledger import Site as LSite
    from test_schole_ledger import recorded

    rs = rules('[[skip]]\ncourse = "ISTE.476*"\ntitle = "Assignment 4"\nreason = "r"\n')
    out, _, ledgers = ledger.run_lines(LSite(recorded()), "2261", LNOW, NY, None, skip=rs)
    marked = {i.name: i.skipped for x in ledgers for i in x.items if i.skipped}
    assert marked == {"Assignment 4": "r"}
    assert any(x.startswith("SKIP ISTE") and ":: Assignment 4 :: r" in x for x in out)


def test_a_listed_item_never_reaches_the_todo_and_its_old_line_goes(run_cli, tmp_path):
    line = "ISTE-782 Project Presentation"
    assert run_cli.run() == 0  # unlisted: it gets its line
    assert line in run_cli.todo.read_text()
    home = tmp_path / "home"
    (home / "schole.toml").write_text(
        (home / "schole.toml").read_text()
        + '[[skip]]\ncourse = "ISTE.476*"\ntitle = "Project Presentation"\nreason = "r"\n'
    )
    assert run_cli.run() == 0  # listed now: the line is removed and never comes back
    assert line not in run_cli.todo.read_text()
    run_cli.clock.now_at += timedelta(days=4)  # its due day, which would push
    assert run_cli.run() == 0
    assert line not in run_cli.todo.read_text()
    assert not run_cli.alerts.exists()


def test_a_malformed_entry_says_so_in_the_todo_until_it_is_fixed(run_cli, tmp_path):
    toml = tmp_path / "home" / "schole.toml"
    good = toml.read_text()
    toml.write_text(good + '[[skip]]\ntitle = "Y"\nreason = "r"\n')
    assert run_cli.run() == 1
    text = run_cli.todo.read_text()
    assert "has a bad setting" in text and "needs a course" in text
    toml.write_text(good)
    assert run_cli.run() == 0
    assert "has a bad setting" not in run_cli.todo.read_text()


# schole-login rewrites schole.toml; the skip list and comments survive it.


def test_save_keeps_the_skip_list_and_comments(tmp_path):
    body = "# mine\n" + SITE + 'timezone = "America/New_York"\n' + SEED
    (tmp_path / "schole.toml").write_text(body)
    old = config.load(tmp_path)
    config.save(tmp_path, config.Config(old.site, "2262", None))
    text = (tmp_path / "schole.toml").read_text()
    new = config.load(tmp_path)
    assert (new.term, new.timezone, new.skip) == ("2262", None, old.skip)
    assert text.startswith("# mine\n") and "timezone" not in text


def test_save_refuses_rather_than_drop_what_it_cannot_place(tmp_path):
    body = 'site = """https://courses.example.test"""\nterm = "2261"\nskip = [\n' + (
        '  {course = "X*", title = "Y", reason = "r"},\n]\n'
    )
    (tmp_path / "schole.toml").write_text(body)
    config.load(tmp_path)
    config.save(tmp_path, config.Config("https://courses.example.test", "2262", None))
    assert config.load(tmp_path).term == "2262" and config.load(tmp_path).skip
    # a key line inside a string: the edit would change another value, so it is refused
    tricky = 'note = """\ntimezone = x\n"""\nsite = "https://a.example.test"\nterm = "2261"\n'

    (tmp_path / "schole.toml").write_text(tricky)
    with pytest.raises(config.ConfigError, match="edit it by hand"):
        config.save(tmp_path, config.Config("https://courses.example.test", "2262", None))
    assert (tmp_path / "schole.toml").read_text() == tricky


def test_needs_you_reminder_keys_match_id_entries():
    # the id an entry takes is the key in a reminder line's marker
    item = ledger.Item(ML, "dropbox", "42", "Homework 5", NOW, None, "x", True)
    assert remind.MARK.format(item.key) == "<!-- schole:11:dropbox:42 -->"
    assert skiplist.ITEM_KEY.fullmatch(item.key)


def test_login_keeps_term_and_timezone_beside_a_malformed_entry(tmp_path, monkeypatch):
    body = SITE + 'timezone = "America/New_York"\n[[skip]]\ntitle = "Y"\nreason = "r"\n'
    (tmp_path / "schole.toml").write_text(body)
    monkeypatch.setenv("SCHOLE_HOME", str(tmp_path))
    args = cli.argparse.Namespace(site="https://other.example.test", term=None, timezone=None)
    cli.update_config(tmp_path, args)
    data = tomllib.loads((tmp_path / "schole.toml").read_text())
    assert (data["term"], data["timezone"]) == ("2261", "America/New_York")
    assert data["site"] == "https://other.example.test" and data["skip"] == [
        {"title": "Y", "reason": "r"}
    ]


@pytest.mark.parametrize("via", ["save", "login"])
def test_a_file_that_is_not_toml_is_refused_not_rewritten(tmp_path, via):
    broken = SITE + '[[skip]]\ncourse = "X*"\ntitle = "Y"\nreason = not done\n'
    (tmp_path / "schole.toml").write_text(broken)
    with pytest.raises(config.ConfigError, match="not valid TOML"):
        if via == "save":
            config.save(tmp_path, config.Config("https://courses.example.test", "2265", None))
        else:
            args = cli.argparse.Namespace(site="https://x.example.test", term="2265", timezone=None)
            cli.update_config(tmp_path, args)
    assert (tmp_path / "schole.toml").read_text() == broken


def test_a_byte_order_mark_still_loads_and_saves(tmp_path):
    (tmp_path / "schole.toml").write_text("\ufeff" + SITE + SEED, encoding="utf-8")
    assert len(config.load(tmp_path).skip.skip) == 2
    config.save(tmp_path, config.Config("https://courses.example.test", "2262", None))
    assert config.load(tmp_path).term == "2262" and len(config.load(tmp_path).skip.skip) == 2


def test_a_malformed_entry_pushes_once_a_day(run_cli, tmp_path):
    toml = tmp_path / "home" / "schole.toml"
    toml.write_text(toml.read_text() + '[[skip]]\ntitle = "Y"\nreason = "r"\n')
    assert run_cli.run() == 1
    assert run_cli.run() == 1
    pushes = run_cli.alerts.read_text().splitlines()
    assert len(pushes) == 1 and "has a bad setting" in pushes[0]


def test_a_malformed_entry_with_no_todo_file_only_prints(tmp_path, monkeypatch, capsys):
    (tmp_path / "schole.toml").write_text(SITE + '[[skip]]\ntitle = "Y"\nreason = "r"\n')
    monkeypatch.setenv("SCHOLE_HOME", str(tmp_path))
    monkeypatch.setenv("SCHOLE_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.delenv("SCHOLE_NEEDS_YOU", raising=False)
    alerts = tmp_path / "alerts.jsonl"
    assert cli.main(["remind", "--alerts", str(alerts)]) == 1
    assert not alerts.exists() and not (tmp_path / "state").exists()


def test_login_refuses_a_saved_value_that_is_not_a_string(tmp_path):
    (tmp_path / "schole.toml").write_text(SITE + "timezone = 5\n")
    args = cli.argparse.Namespace(site=None, term="2262", timezone=None)
    with pytest.raises(config.ConfigError, match=r"timezone in schole\.toml must be a string"):
        cli.update_config(tmp_path, args)


def test_a_comment_heading_the_first_table_stays_with_it(tmp_path):
    body = SITE + "\n# what I skip\n" + SEED.lstrip()
    (tmp_path / "schole.toml").write_text(body)
    config.save(tmp_path, config.Config("https://courses.example.test", "2261", "America/New_York"))
    text = (tmp_path / "schole.toml").read_text()
    assert '"2261"\ntimezone = "America/New_York"\n\n# what I skip\n[[skip]]' in text


def test_the_bad_setting_line_strips_marker_characters(run_cli, tmp_path):
    toml = tmp_path / "home" / "schole.toml"
    toml.write_text(toml.read_text() + '[[skip]]\nid = "<!-- schole:x -->"\nreason = "r"\n')
    assert run_cli.run() == 1
    line = next(x for x in run_cli.todo.read_text().splitlines() if "bad setting" in x)
    assert line.count("<") == 1 and line.endswith("<!-- schole:login -->")


def test_a_done_item_stays_known_done_while_skipped():
    rs = rules('[[skip]]\ncourse = "*"\ntitle = "Assignment 4"\nreason = "r"\n')
    item = test_schole_remind.mk(days=1)
    skipped = test_schole_remind.mk(days=1, skip=rs)
    sent = {item.key: {"stage": remind.DONE}}
    p = remind.plan(test_schole_remind.led(skipped), {}, sent, test_schole_remind.NOW, NY)
    assert p.state[item.key] == {"stage": remind.DONE}


@pytest.mark.parametrize(
    ("body", "want"),
    [
        ("# what I skip\n[[skip]]\n", 'timezone = "America/New_York"\n# what I skip\n[[skip]]'),
        ("# header\n\n# what I skip\n[[skip]]\n", "# header\nsite"),
        ("# header\n\n[[skip]]\n", '# header\nsite = "https://courses.example.test"'),
    ],
)
def test_a_file_with_no_keys_keeps_its_comments_in_place(tmp_path, body, want):
    (tmp_path / "schole.toml").write_text(body + 'course = "X*"\ntitle = "Y"\nreason = "r"\n')
    config.save(tmp_path, config.Config("https://courses.example.test", "2261", "America/New_York"))
    text = (tmp_path / "schole.toml").read_text()
    assert want in text and config.load(tmp_path).term == "2261"
    assert "# what I skip\n[[skip]]" in text or "# what I skip" not in body


def test_a_done_skipped_item_is_not_removed_again_each_run():
    rs = rules('[[skip]]\ncourse = "*"\ntitle = "Assignment 4"\nreason = "r"\n')
    skipped = test_schole_remind.mk(days=1, skip=rs)
    sent = {skipped.key: {"stage": remind.DONE}}
    p = remind.plan(test_schole_remind.led(skipped), {}, sent, test_schole_remind.NOW, NY)
    assert p.lines == {}


def test_the_bad_setting_push_links_the_saved_site(run_cli, tmp_path):
    toml = tmp_path / "home" / "schole.toml"
    toml.write_text(toml.read_text() + '[[skip]]\ntitle = "Y"\nreason = "r"\n')
    assert run_cli.run() == 1
    assert '"url": "https://courses.example.test/d2l/home"' in run_cli.alerts.read_text()
