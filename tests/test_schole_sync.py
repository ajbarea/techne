import json
import os
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from schole import d2l, sync

NY = ZoneInfo("America/New_York")
NOW = datetime(2026, 12, 2, 12, tzinfo=UTC)
LE = d2l.LE
C = d2l.Course(7, "CSCI.739.01 - Quantum ML", "CSCI73901.2261")


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "classes" / "csci739-quantum-ml"
    (r / ".git").mkdir(parents=True)
    (r / "AGENTS.md").write_text("rules\n")
    (r / "02-lectures").mkdir()
    (r / "02-lectures" / "lecture-01.pdf").write_bytes(b"%PDF lecture one")
    return r


def deliver(rel, data, key="7:topic:1", version="v1"):
    return sync.Delivery(key, version, Path(rel), data, "T")


@pytest.mark.parametrize(
    ("url", "title", "want"),
    [
        ("/content/enforced2/7-X/01 - Course Overview.pdf", "t", "01-course-overview.pdf"),
        ("/content/x/Activity%208.PDF", "t", "activity-8.pdf"),
        ("/content/x/../../etc/passwd", "t", "passwd"),
        ("/content/x/.bashrc", "t", "bashrc"),
        ("", "Lecture 4: Notes", "lecture-4-notes"),
        ("/content/x/", "Notes", "notes"),
        ("/content/x/日本.pdf", "t", "untitled.pdf"),
        ("/content/x/a.tar.gz", "t", "a-tar.gz"),
        ("/content/x/file.p$y", "t", "file.py"),
    ],
)
def test_file_names_are_kebab_and_never_paths(url, title, want):
    assert sync.file_name(url, title) == want


@pytest.mark.parametrize(
    "rel", [Path("../x.pdf"), Path("mycourses/../../x.pdf"), Path("/etc/x"), Path(".")]
)
def test_inside_refuses_paths_that_leave_the_repo(repo, rel):
    with pytest.raises(sync.Refused):
        sync.inside(repo, rel)


def test_inside_refuses_a_symlink_on_the_way(repo, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (repo / "mycourses").symlink_to(outside)
    with pytest.raises(sync.Refused, match="symlink"):
        sync.inside(repo, Path("mycourses/a.pdf"))
    d = deliver("mycourses/a.pdf", b"new bytes")
    with pytest.raises(sync.Refused):
        sync.place(repo, sync.RepoIndex(repo), d, {}, "2026-12-02")
    assert list(outside.iterdir()) == []


def test_a_new_file_lands_and_the_same_bytes_elsewhere_are_present(repo):
    index = sync.RepoIndex(repo)
    tail, rec = sync.place(repo, index, deliver("mycourses/l/new.pdf", b"fresh"), {}, "d")
    assert tail == "NEW mycourses/l/new.pdf"
    assert (repo / "mycourses/l/new.pdf").read_bytes() == b"fresh"
    assert rec == {"version": "v1", "sha256": sync.sha256(b"fresh"), "path": "mycourses/l/new.pdf"}
    # filed under another name by the repo: not written again
    tail, rec = sync.place(repo, index, deliver("mycourses/l/x.pdf", b"%PDF lecture one"), {}, "d")
    assert tail == "PRESENT 02-lectures/lecture-01.pdf" and "path" not in rec
    assert not (repo / "mycourses/l/x.pdf").exists()


def test_the_index_skips_git_claude_and_symlinks(repo, tmp_path):
    (repo / ".git" / "obj").write_bytes(b"secret")
    (repo / ".claude").mkdir()
    (repo / ".claude" / "w").write_bytes(b"secret")
    target = tmp_path / "t"
    target.write_bytes(b"secret")
    (repo / "link").symlink_to(target)
    assert sync.RepoIndex(repo).held(b"secret") is None


def test_an_update_replaces_only_an_unedited_file(repo):
    index = sync.RepoIndex(repo)
    _, rec = sync.place(repo, index, deliver("mycourses/a.pdf", b"one"), {}, "d")
    tail, rec2 = sync.place(repo, index, deliver("mycourses/a.pdf", b"two", version="v2"), rec, "d")
    assert tail == "UPDATED mycourses/a.pdf"
    assert (repo / "mycourses/a.pdf").read_bytes() == b"two"
    (repo / "mycourses/a.pdf").write_bytes(b"AJ's notes")  # edited after delivery
    tail, rec3 = sync.place(
        repo, index, deliver("mycourses/a.pdf", b"three", version="v3"), rec2, "2026-12-02"
    )
    assert tail == "BESIDE mycourses/a.2026-12-02.pdf"
    assert (repo / "mycourses/a.pdf").read_bytes() == b"AJ's notes"
    assert (repo / "mycourses/a.2026-12-02.pdf").read_bytes() == b"three"
    assert rec3["path"] == "mycourses/a.2026-12-02.pdf"
    assert not [p for p in (repo / "mycourses").iterdir() if p.name.startswith(".")]


def test_a_file_schole_never_wrote_is_never_replaced(repo):
    (repo / "mycourses").mkdir()
    (repo / "mycourses" / "a.pdf").write_bytes(b"mine")
    index = sync.RepoIndex(repo)
    tail, _ = sync.place(repo, index, deliver("mycourses/a.pdf", b"theirs"), {}, "d")
    assert tail == "BESIDE mycourses/a.d.pdf"
    tail, _ = sync.place(repo, index, deliver("mycourses/a.pdf", b"theirs 2"), {}, "d")
    assert tail == "BESIDE mycourses/a.d-2.pdf"
    assert (repo / "mycourses" / "a.pdf").read_bytes() == b"mine"


def test_same_bytes_as_last_time_write_nothing_even_if_deleted(repo):
    index = sync.RepoIndex(repo)
    _, rec = sync.place(repo, index, deliver("mycourses/a.pdf", b"one"), {}, "d")
    (repo / "mycourses/a.pdf").unlink()  # filed and removed by the repo's owner
    tail, rec2 = sync.place(repo, index, deliver("mycourses/a.pdf", b"one", version="v2"), rec, "d")
    assert tail == "SAME" and rec2["version"] == "v2"
    assert not (repo / "mycourses/a.pdf").exists()


def test_write_new_never_overwrites(tmp_path):
    target = tmp_path / "a"
    target.write_bytes(b"keep")
    with pytest.raises(FileExistsError):
        sync.write_new(target, b"new")
    assert target.read_bytes() == b"keep"
    assert [p.name for p in tmp_path.iterdir()] == ["a"]


def test_guarded_bytes_admits_only_a_topic_file():
    calls = []
    get = sync.guarded_bytes(lambda p: calls.append(p) or (200, b""))
    get(f"{LE}/7/content/topics/9/file")
    for bad in (f"{LE}/7/news/", f"{LE}/7/content/topics/9/file?stream=true", "/d2l/x"):
        with pytest.raises(PermissionError):
            get(bad)
    assert calls == [f"{LE}/7/content/topics/9/file"]
    assert not d2l.allowed(f"{LE}/7/content/topics/9/file")  # never through the text getter


def test_announcement_markdown_keeps_the_full_text_and_links():
    name, text = sync.announcement(
        {
            "Id": 5,
            "Title": "Room change!",
            "StartDate": "2026-11-30T15:00:00.000Z",
            "Body": {
                "Html": '<p>Class moves to <b>GOL 1440</b>.</p><p>See <a href="https://x.test/m">'
                "the map</a>.</p><ul><li>one</li><li>two</li></ul><script>x()</script>"
            },
            "Attachments": [{"FileName": "map.pdf"}],
        },
        NY,
    )
    assert name == "2026-11-30-room-change.md"
    assert text == (
        "# Room change!\n\nPosted Mon Nov 30 2026 10:00 EST.\n\n"
        "Class moves to GOL 1440.\n\nSee the map (https://x.test/m).\n\n- one\n- two\n"
        "\nAttachments: map.pdf\n"
    )


def site(toc, news=(), files=None):
    pages = {
        d2l.ENROLLMENTS: (
            200,
            json.dumps(
                {
                    "Items": [{"OrgUnit": {"Id": C.ou, "Code": C.code, "Name": C.name}}],
                    "PagingInfo": {"HasMoreItems": False},
                }
            ),
        ),
        f"{LE}/{C.ou}/content/toc": (200, json.dumps({"Modules": toc})),
        f"{LE}/{C.ou}/news/": (200, json.dumps(list(news))),
    }
    seen: list[str] = []

    def get(path):
        seen.append(path)
        return pages.get(path, (404, ""))

    def get_bytes(path):
        seen.append(path)
        return (files or {}).get(path, (404, b""))

    return get, get_bytes, seen


def topic(tid, url, modified="2026-11-01T00:00:00.000Z", **extra):
    return {"TopicId": tid, "Title": f"T{tid}", "TypeIdentifier": "File", "Url": url,
            "LastModifiedDate": modified, **extra}  # fmt: skip


TOC = [
    {
        "Title": "Lecture 4",
        "Topics": [
            topic(1, "/c/QML3 - Copy.pdf"),
            topic(2, "/c/lecture 1.pdf"),
            topic(3, "/c/hidden.pdf", IsHidden=True),
            topic(4, "/c/gone.pdf"),
        ],
        "Modules": [{"Title": "Extra Notes", "Topics": [topic(5, "/c/big.bin")]}],
    }
]
FILES = {
    f"{LE}/7/content/topics/1/file": (200, b"qml3 deck"),
    f"{LE}/7/content/topics/2/file": (200, b"%PDF lecture one"),
    f"{LE}/7/content/topics/4/file": (500, b""),
    f"{LE}/7/content/topics/5/file": (200, b"x" * 21),
}
NEWS = [
    {"Id": 9, "Title": "Welcome", "StartDate": "2026-08-24T12:00:00.000Z", "Body": {"Html": "Hi"}},
    {"Id": 10, "Title": "Hidden", "IsHidden": True, "Body": {"Html": "no"}},
]


def test_run_delivers_new_files_and_news_then_nothing_the_second_time(repo, monkeypatch):
    monkeypatch.setattr(sync, "MAX_BYTES", 20)
    get, get_bytes, seen = site(TOC, NEWS, FILES)
    classes = repo.parent
    lines, state = sync.run(get, get_bytes, "2261", classes, {}, NOW, NY, every=True)
    assert lines == [
        "COURSE CSCI.739.01 - Quantum ML :: repo csci739-quantum-ml",
        "FILE CSCI.739.01 - Quantum ML :: T1 :: NEW mycourses/lecture-4/qml3-copy.pdf",
        "FILE CSCI.739.01 - Quantum ML :: T2 :: PRESENT 02-lectures/lecture-01.pdf",
        "APIFAIL CSCI.739.01 - Quantum ML :: T4 :: file:500",
        "SKIP CSCI.739.01 - Quantum ML :: T5 :: larger than 0 MB",
        "FILE CSCI.739.01 - Quantum ML :: 2026-08-24-welcome.md :: "
        "NEW mycourses/announcements/2026-08-24-welcome.md",
    ]
    assert f"{LE}/7/content/topics/3/file" not in seen
    assert set(state) == {"7:topic:1", "7:topic:2", "7:news:9", "7:course:read"}  # failures retried
    get, get_bytes, seen = site(TOC, NEWS, FILES)
    again, _ = sync.run(get, get_bytes, "2261", classes, state, NOW, NY)
    assert [x.split(" :: ")[-1] for x in again[1:]] == ["file:500", "larger than 0 MB"]
    assert f"{LE}/7/content/topics/1/file" not in seen  # an unchanged topic is not downloaded


def test_dry_run_and_a_course_without_a_repo_write_nothing(repo, tmp_path):
    get, get_bytes, _ = site(TOC, NEWS, FILES)
    lines, state = sync.run(
        get, get_bytes, "2261", repo.parent, {}, NOW, NY, dry_run=True, every=True
    )
    assert (
        "FILE CSCI.739.01 - Quantum ML :: T1 :: WOULD WRITE mycourses/lecture-4/qml3-copy.pdf"
        in lines
    )
    assert not (repo / "mycourses").exists() and state == {}
    empty = tmp_path / "none"
    empty.mkdir()
    get, get_bytes, seen = site(TOC, NEWS, FILES)
    lines, _ = sync.run(get, get_bytes, "2261", empty, {}, NOW, NY, every=True)
    assert lines == [
        "COURSE CSCI.739.01 - Quantum ML :: no class repo (no repo); nothing downloaded"
    ]
    assert not any("/file" in p for p in seen)


def test_the_first_run_records_files_as_delivered_and_files_only_announcements(repo):
    get, get_bytes, seen = site(TOC, NEWS, FILES)
    lines, state = sync.run(get, get_bytes, "2261", repo.parent, {}, NOW, NY)
    assert lines[1:] == [
        "FILE CSCI.739.01 - Quantum ML :: 2026-08-24-welcome.md :: "
        "NEW mycourses/announcements/2026-08-24-welcome.md",
        "BASELINE CSCI.739.01 - Quantum ML :: 4 files on the site recorded as delivered",
    ]
    assert not any("/file" in p for p in seen)
    assert state["7:topic:1"] == {"version": "2026-11-01T00:00:00.000Z", "baseline": "yes"}
    toc = [{**TOC[0], "Topics": [topic(1, "/c/QML3 - Copy.pdf", "2026-12-01T00:00:00.000Z")]}]
    get, get_bytes, seen = site(toc, NEWS, FILES)
    lines, _ = sync.run(get, get_bytes, "2261", repo.parent, state, NOW, NY)
    assert lines[1:] == [
        "FILE CSCI.739.01 - Quantum ML :: T1 :: NEW mycourses/lecture-4/qml3-copy.pdf"
    ]


def test_state_round_trip_and_bad_files(tmp_path):
    path = tmp_path / "s.json"
    assert sync.load_state(path) == {}
    sync.save_state(path, {"7:topic:1": {"version": "v"}})
    assert sync.load_state(path) == {"7:topic:1": {"version": "v"}}
    assert os.stat(path).st_mode & 0o777 == 0o600
    for bad in ("{", '{"version": 1, "items": {"a": "b"}}', '{"version": 2, "items": {}}'):
        path.write_text(bad)
        with pytest.raises(sync.StateError):
            sync.load_state(path)


def test_write_new_without_hard_links_still_refuses_an_existing_file(tmp_path, monkeypatch):
    def no_links(src, dst):
        raise PermissionError("no hard links here")

    monkeypatch.setattr(sync.os, "link", no_links)
    sync.write_new(tmp_path / "a", b"one")
    assert (tmp_path / "a").read_bytes() == b"one"
    with pytest.raises(FileExistsError):
        sync.write_new(tmp_path / "a", b"two")
    assert (tmp_path / "a").read_bytes() == b"one"
    assert [p.name for p in tmp_path.iterdir()] == ["a"]


def test_a_course_is_baselined_on_its_own_first_read(repo):
    get, get_bytes, _ = site(TOC, NEWS, FILES)
    sent = {"99:topic:1": {"version": "v"}, "7:news:9": {"version": "old"}}
    lines, state = sync.run(get, get_bytes, "2261", repo.parent, sent, NOW, NY)
    assert any(x.startswith("BASELINE ") for x in lines)
    assert not any(":: NEW mycourses/lecture-4" in x for x in lines)
    assert "7:topic:1" in state


def test_a_damaged_sync_state_exits_1_through_the_cli(repo, tmp_path, monkeypatch, capsys):
    from schole import cli

    home = tmp_path / "home"
    home.mkdir()
    (home / "schole.toml").write_text('site = "https://courses.example.test"\nterm = "2261"\n')
    monkeypatch.setenv("SCHOLE_HOME", str(home))
    monkeypatch.setenv("SCHOLE_STATE_HOME", str(tmp_path / "state"))
    (tmp_path / "state").mkdir()
    (tmp_path / "state" / "sync-state.json").write_text("{")
    assert cli.main(["fetch", "--download", "--classes", str(repo.parent)]) == 1
    assert "move it aside" in capsys.readouterr().err


def test_the_index_reads_each_candidate_once(repo, monkeypatch):
    for n in range(5):
        (repo / f"same-size-{n}.bin").write_bytes(bytes([n]) * 16)
    index = sync.RepoIndex(repo)
    reads = []
    real = Path.read_bytes
    monkeypatch.setattr(Path, "read_bytes", lambda self: reads.append(self) or real(self))
    for n in range(10):
        index.held(b"z" * 15 + bytes([n]))
    assert len(reads) == len(set(reads)) == 6  # five files plus lecture-01.pdf, 16 bytes each


def test_an_updated_file_is_found_by_its_new_bytes(repo):
    index = sync.RepoIndex(repo)
    _, rec = sync.place(repo, index, deliver("mycourses/a.pdf", b"one"), {}, "d")
    assert index.held(b"one") == Path("mycourses/a.pdf")  # cached
    sync.place(repo, index, deliver("mycourses/a.pdf", b"two", version="v2"), rec, "d")
    tail, _ = sync.place(repo, index, deliver("mycourses/b.pdf", b"two", key="7:topic:2"), {}, "d")
    assert tail == "PRESENT mycourses/a.pdf"


def test_a_course_read_empty_at_first_downloads_its_first_file(repo):
    get, get_bytes, _ = site([{"Title": "Lecture 4", "Topics": []}], [], FILES)
    lines, state = sync.run(get, get_bytes, "2261", repo.parent, {}, NOW, NY)
    assert not any(x.startswith("BASELINE") for x in lines)
    assert state == {"7:course:read": {"version": "2026-12-02"}}
    get, get_bytes, _ = site(TOC, [], FILES)
    lines, _ = sync.run(get, get_bytes, "2261", repo.parent, state, NOW, NY)
    assert "FILE CSCI.739.01 - Quantum ML :: T1 :: NEW mycourses/lecture-4/qml3-copy.pdf" in lines


def test_a_failed_first_read_records_nothing_so_the_next_read_is_the_baseline(repo):
    get, get_bytes, _ = site(TOC, [], FILES)

    def toc_fails(path):
        return (500, "") if path.endswith("/content/toc") else get(path)

    lines, state = sync.run(toc_fails, get_bytes, "2261", repo.parent, {}, NOW, NY)
    assert "APIFAIL CSCI.739.01 - Quantum ML :: toc:500" in lines and state == {}
    lines, state = sync.run(get, get_bytes, "2261", repo.parent, state, NOW, NY)
    assert any(x.startswith("BASELINE") for x in lines)


def test_an_update_leaves_no_temp_file_even_when_the_replace_fails(repo, monkeypatch):
    index = sync.RepoIndex(repo)
    _, rec = sync.place(repo, index, deliver("mycourses/a.pdf", b"one"), {}, "d")

    def broken(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr(sync.os, "replace", broken)
    with pytest.raises(OSError):
        sync.place(repo, index, deliver("mycourses/a.pdf", b"two", version="v2"), rec, "d")
    assert sorted(p.name for p in (repo / "mycourses").iterdir()) == ["a.pdf"]
    assert (repo / "mycourses" / "a.pdf").read_bytes() == b"one"


def test_an_announcement_is_not_delivered_again_in_another_time_zone(repo):
    get, get_bytes, _ = site([], NEWS, FILES)
    _, state = sync.run(get, get_bytes, "2261", repo.parent, {}, NOW, NY)
    (repo / "mycourses/announcements/2026-08-24-welcome.md").unlink()
    chicago = ZoneInfo("America/Chicago")
    lines, _ = sync.run(get, get_bytes, "2261", repo.parent, state, NOW, chicago)
    assert not any("welcome" in x for x in lines)
    edited = [{**NEWS[0], "Body": {"Html": "Hi again"}}]
    get, get_bytes, _ = site([], edited, FILES)
    lines, _ = sync.run(get, get_bytes, "2261", repo.parent, state, NOW, NY)
    assert any(x.endswith("NEW mycourses/announcements/2026-08-24-welcome.md") for x in lines)


def test_a_download_that_breaks_fails_that_file_and_the_run_goes_on(repo, tmp_path, monkeypatch):
    from schole import cli

    class Broken(Exception):
        __module__ = "playwright._impl._errors"

    class Request:
        def get(self, url, **kw):
            raise Broken("Timeout 120000ms exceeded")

    ctx = type("Ctx", (), {"request": Request()})()
    get = cli.bytes_getter(ctx, "https://courses.example.test")
    assert get(f"{LE}/7/content/topics/1/file") == (0, b"")
    text_get, _, _ = site(TOC, NEWS, FILES)
    lines, state = sync.run(text_get, get, "2261", repo.parent, {}, NOW, NY, every=True)
    assert "APIFAIL CSCI.739.01 - Quantum ML :: T1 :: file:0" in lines
    assert "7:news:9" in state and "7:course:read" in state


def test_a_run_stopped_midway_keeps_what_landed_and_an_update_still_replaces(repo):
    other = repo.parent / "cisc810-x"
    (other / ".git").mkdir(parents=True)
    (other / "AGENTS.md").write_text("rules\n")
    get, get_bytes, _ = site(TOC, [], FILES)

    def enrol(path):
        if path == d2l.ENROLLMENTS:
            units = [
                (7, "CSCI73901.2261", "CSCI.739.01 - A"),
                (8, "CISC81001.2261", "CISC.810.01 - B"),
            ]
            items = [{"OrgUnit": {"Id": ou, "Code": c, "Name": n}} for ou, c, n in units]
            return 200, json.dumps({"Items": items, "PagingInfo": {"HasMoreItems": False}})
        if path == f"{LE}/8/content/toc":
            raise TimeoutError("Timeout 30000ms exceeded")
        return get(path)

    lines, state = [], {}
    with pytest.raises(TimeoutError):
        sync.run(
            enrol, get_bytes, "2261", repo.parent, {}, NOW, NY, every=True, lines=lines, state=state
        )
    assert "FILE CSCI.739.01 - A :: T1 :: NEW mycourses/lecture-4/qml3-copy.pdf" in lines
    assert state["7:topic:1"]["path"] == "mycourses/lecture-4/qml3-copy.pdf"
    # and with no state at all, the bytes at schole's own target are claimed back
    _, state2 = sync.run(get, get_bytes, "2261", repo.parent, {}, NOW, NY, every=True)
    assert state2["7:topic:1"]["path"] == "mycourses/lecture-4/qml3-copy.pdf"
    newer = [{**TOC[0], "Topics": [topic(1, "/c/QML3 - Copy.pdf", "2026-12-01T00:00:00.000Z")]}]
    files = {**FILES, f"{LE}/7/content/topics/1/file": (200, b"qml3 deck v2")}
    get, get_bytes, _ = site(newer, [], files)
    lines3, _ = sync.run(get, get_bytes, "2261", repo.parent, state2, NOW, NY)
    assert (
        "FILE CSCI.739.01 - Quantum ML :: T1 :: UPDATED mycourses/lecture-4/qml3-copy.pdf" in lines3
    )


def test_a_tree_too_deep_fails_that_course_only(repo, monkeypatch):
    get, get_bytes, _ = site(TOC, NEWS, FILES)
    monkeypatch.setattr(sync.fetch, "MAX_DEPTH", 0)
    lines, state = sync.run(get, get_bytes, "2261", repo.parent, {}, NOW, NY, every=True)
    assert any(x.startswith("APIFAIL CSCI.739.01 - Quantum ML :: the content tree") for x in lines)
    assert "7:course:read" not in state  # still its first read next time


def test_the_cli_saves_what_landed_when_the_browser_fails_midway(repo, tmp_path, monkeypatch):
    import contextlib

    from schole import cli

    home = tmp_path / "home"
    home.mkdir()
    (home / "schole.toml").write_text('site = "https://courses.example.test"\nterm = "2261"\n')
    monkeypatch.setenv("SCHOLE_HOME", str(home))
    monkeypatch.setenv("SCHOLE_STATE_HOME", str(tmp_path / "state"))
    get, get_bytes, _ = site(TOC, NEWS, FILES)

    class Broken(Exception):
        __module__ = "playwright._impl._errors"

    def text(path):
        if path.endswith("/news/"):
            raise Broken("Target page, context or browser has been closed")
        return get(path)

    @contextlib.contextmanager
    def fake_browser(base, site, headless):
        yield object()

    monkeypatch.setattr(cli, "browser", fake_browser)
    monkeypatch.setattr(cli, "getter", lambda ctx, site: d2l.guarded(text))
    monkeypatch.setattr(cli, "bytes_getter", lambda ctx, site: sync.guarded_bytes(get_bytes))
    assert cli.main(["fetch", "--download", "--all", "--classes", str(repo.parent)]) == 4
    saved = sync.load_state(tmp_path / "state" / "sync-state.json")
    assert saved["7:topic:1"]["path"] == "mycourses/lecture-4/qml3-copy.pdf"


def test_the_fallback_create_leaves_no_partial_file(tmp_path, monkeypatch):
    def no_links(src, dst):
        raise PermissionError("no hard links here")

    class Full:
        def __init__(self, *a, **k):
            self.fh = open(*a, **k)

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self.fh.close()

        def write(self, data):
            self.fh.write(data[:2])
            raise OSError(28, "No space left on device")

    monkeypatch.setattr(sync.os, "link", no_links)
    monkeypatch.setattr(sync, "open", Full, raising=False)
    with pytest.raises(OSError):
        sync.write_new(tmp_path / "a", b"abcdef")
    assert list(tmp_path.iterdir()) == []


def test_a_dry_run_baseline_says_it_would_record(repo):
    get, get_bytes, _ = site(TOC, [], FILES)
    lines, _ = sync.run(get, get_bytes, "2261", repo.parent, {}, NOW, NY, dry_run=True)
    assert any("would be recorded as delivered" in x for x in lines)


def test_the_cli_records_before_a_closed_pipe(repo, tmp_path, monkeypatch):
    import builtins
    import contextlib

    from schole import cli

    home = tmp_path / "home"
    home.mkdir()
    (home / "schole.toml").write_text('site = "https://courses.example.test"\nterm = "2261"\n')
    monkeypatch.setenv("SCHOLE_HOME", str(home))
    monkeypatch.setenv("SCHOLE_STATE_HOME", str(tmp_path / "state"))
    get, get_bytes, _ = site(TOC, NEWS, FILES)

    @contextlib.contextmanager
    def fake_browser(base, site, headless):
        yield object()

    monkeypatch.setattr(cli, "browser", fake_browser)
    monkeypatch.setattr(cli, "getter", lambda ctx, site: d2l.guarded(get))
    monkeypatch.setattr(cli, "bytes_getter", lambda ctx, site: sync.guarded_bytes(get_bytes))
    real = builtins.print

    def closed(*args, **kw):
        if kw.get("file") is None:
            raise BrokenPipeError
        real(*args, **kw)

    monkeypatch.setattr(builtins, "print", closed)
    with pytest.raises(BrokenPipeError):
        cli.main(["fetch", "--download", "--all", "--classes", str(repo.parent)])
    saved = sync.load_state(tmp_path / "state" / "sync-state.json")
    assert saved["7:topic:1"]["path"] == "mycourses/lecture-4/qml3-copy.pdf"


def test_a_file_another_item_owns_is_never_claimed(repo):
    index = sync.RepoIndex(repo)
    _, a = sync.place(repo, index, deliver("mycourses/x.pdf", b"same", key="7:topic:1"), {}, "d")
    tail, b = sync.place(
        repo, index, deliver("mycourses/x.pdf", b"same", key="7:topic:2"), {}, "d",
        owned={a["path"]},
    )  # fmt: skip
    assert tail == "PRESENT mycourses/x.pdf" and "path" not in b
    tail, _ = sync.place(
        repo, index, deliver("mycourses/x.pdf", b"B v2", key="7:topic:2", version="v2"), b, "d",
        owned={a["path"]},
    )  # fmt: skip
    assert tail.startswith("BESIDE") and (repo / "mycourses/x.pdf").read_bytes() == b"same"


def test_two_topics_with_one_file_name_and_bytes_never_overwrite_each_other(repo):
    twins = [{"Title": "Week 1", "Topics": [topic(1, "/c/notes.pdf"), topic(2, "/c/notes.pdf")]}]
    files = {
        f"{LE}/7/content/topics/1/file": (200, b"same"),
        f"{LE}/7/content/topics/2/file": (200, b"same"),
    }
    get, get_bytes, _ = site(twins, [], files)
    lines, state = sync.run(get, get_bytes, "2261", repo.parent, {}, NOW, NY, every=True)
    assert "path" in state["7:topic:1"] and "path" not in state["7:topic:2"]
    newer = [
        {
            **twins[0],
            "Topics": [
                topic(1, "/c/notes.pdf"),
                topic(2, "/c/notes.pdf", "2026-12-01T00:00:00.000Z"),
            ],
        }
    ]
    files[f"{LE}/7/content/topics/2/file"] = (200, b"B v2")
    get, get_bytes, _ = site(newer, [], files)
    lines, _ = sync.run(get, get_bytes, "2261", repo.parent, state, NOW, NY)
    assert any(":: T2 :: BESIDE mycourses/week-1/notes." in x for x in lines)
    assert (repo / "mycourses/week-1/notes.pdf").read_bytes() == b"same"
