"""graphe:vids `studio_upload.py`: the YouTube Studio steps written for the Playwright MCP.

The config tests run anywhere. The step tests run each generated step the way the MCP's
browser_run_code_unsafe does, against stand-in Studio and watch pages built from the selectors
verified live on 2026-12-08 (tests/fixtures/vids/studio_harness.js). They prove the steps' own
logic (the channel check, the read-backs, the duplicate count, the pin check); only a live run
proves the selectors still match YouTube.
"""

from __future__ import annotations

import functools
import hashlib
import importlib.util
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "plugins" / "graphe" / "skills" / "vids" / "scripts"
HARNESS = ROOT / "tests" / "fixtures" / "vids" / "studio_harness.js"
_spec = importlib.util.spec_from_file_location("vids_studio_upload", SCRIPTS / "studio_upload.py")
assert _spec and _spec.loader
su = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = su
_spec.loader.exec_module(su)

NO_FFMPEG = os.environ.get("TECHNE_NO_FFMPEG") == "1"


@functools.cache
def video_bytes(width: int = 72, height: int = 128, seconds: float = 1.0, turn: int = 0) -> bytes:
    """A real video of that shape and length, made once by ffmpeg; TURN stores it on its side
    with a display rotation, as a phone does (ffmpeg 6 or newer)."""
    if not shutil.which("ffmpeg"):
        if NO_FFMPEG:
            pytest.skip("no ffmpeg (TECHNE_NO_FFMPEG=1)")
        pytest.fail("ffmpeg is missing; set TECHNE_NO_FFMPEG=1 to skip these tests")
    with tempfile.TemporaryDirectory() as tmp:
        out = pathlib.Path(tmp) / "v.mp4"
        source = f"color=c=black:s={width}x{height}:d={seconds}"
        cmd = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", source, "-c:v", "mpeg4", str(out)]
        subprocess.run(cmd, check=True, timeout=60)
        if turn:
            turned = pathlib.Path(tmp) / "t.mp4"
            cmd = ["ffmpeg", "-v", "error", "-display_rotation", str(turn), "-i", str(out)]
            subprocess.run([*cmd, "-c", "copy", str(turned)], check=True, timeout=60)
            out = turned
        return out.read_bytes()


def video_sha() -> str:
    return hashlib.sha256(video_bytes()).hexdigest()


CHANNEL = {"id": "UC" + "a" * 22, "handle": "@ajbarea", "account": "me@example.com"}
SCRIPT = """Names: 'Heph'

### Segment 1 (0:00 – 0:12): One
- **Environment & Lighting:** a desk at night, close-up.
- **Avatar (Wardrobe & Physicality):** grey hoodie.
- **Visual Overlay:** None.
- **Spoken Script:** "I fire my manager, Heph."
- **Vocal Direction:** flat.

## YouTube metadata

- **Title:** I Fire My AI Manager
- **Description:**
  Heph, my orchestrator, retires.

  An AI avatar of AJ narrates.
- **Pinned comment:** What would yours write?
"""  # noqa: RUF001


DESCRIPTION = {"description": "Plain words.\n\nAn AI avatar narrates."}
SCRIPT_FIELDS = ("title", "description", "comment")


def from_script_only(path: pathlib.Path) -> pathlib.Path:
    """Leave title, description and comment to the script, as upload.json should."""
    data = json.loads(path.read_text())
    path.write_text(json.dumps({k: v for k, v in data.items() if k not in SCRIPT_FIELDS}))
    return path


def context_text(channel: dict[str, str]) -> str:
    return (
        "# skill-context\n\n## vids\n```yaml\n"
        f"youtube_channel_id: {channel['id']}   # Studio's /channel/<id>\n"
        f'youtube_handle: "{channel["handle"]}"\n'
        f"google_account: {channel['account']}\n```\n\n## elenchus\nyoutube_handle: '@other'\n"
    )


def spec(tmp_path, channel=None, **fields) -> pathlib.Path:
    """upload.json in TMP_PATH, with the repo's skill-context naming CHANNEL above it."""
    (tmp_path / ".claude").mkdir(exist_ok=True)
    (tmp_path / ".claude" / "skill-context.md").write_text(context_text(channel or CHANNEL))
    (tmp_path / "final.mp4").write_bytes(video_bytes())
    data = {"file": "final.mp4", "title": "A title", "comment": "Hi.", **DESCRIPTION, **fields}
    path = tmp_path / "upload.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


# ---------- the config ----------
def test_an_upload_config_carries_the_fixed_settings(tmp_path):
    cfg = su.config(spec(tmp_path, description="Line one\n\nLine three"), "upload", None)
    assert cfg["radios"] == list(su.RADIOS) and cfg["visibility"] == "UNLISTED"
    assert cfg["file"] == str((tmp_path / "final.mp4").resolve())
    assert cfg["description"] == "Line one\n\nLine three"


@pytest.mark.parametrize(
    "fields, message",
    [
        ({"channel": {**CHANNEL, "id": "UCshort"}}, "not a YouTube channel id"),
        ({"channel": {**CHANNEL, "handle": "ajbarea"}}, "must read @name"),
        ({"channel": {**CHANNEL, "account": "me"}}, "email"),
        ({"channel": {**CHANNEL, "account": "me@"}}, "email"),
        ({"channel": {**CHANNEL, "account": "ajb@g.rit.edu"}}, "school account"),
        ({"channel": {**CHANNEL, "account": "me@school.EDU"}}, "school account"),
        ({"title": ""}, "title must be 1 to 100"),
        ({"title": "x" * 101}, "title must be 1 to 100"),
        ({"title": "a <b>"}, "no < or >"),
        ({"description": "x" * 5001}, "5000 characters"),
        ({"description": "see <here>"}, "no < >"),
        ({"file": "missing.mp4"}, "is not a file"),
        ({"visibility": "PRIVATE"}, "UNLISTED or PUBLIC"),
        ({"visibility": "PUBLIC"}, '"approved_sha256"'),
        ({"visibility": "PUBLIC", "approved": True}, '"approved_sha256"'),
        ({"visibility": "PUBLIC", "approved_sha256": "yes"}, '"approved_sha256"'),
        ({"visibility": "PUBLIC", "approved_sha256": "0" * 64}, "not the file the user approved"),
    ],
)
def test_a_bad_upload_config_is_refused(tmp_path, fields, message):
    with pytest.raises(ValueError, match=None) as err:
        su.config(spec(tmp_path, **fields), "upload", None)
    assert message in str(err.value)


def test_public_needs_the_users_approval_of_this_exact_file(tmp_path):
    path = spec(tmp_path, visibility="public", approved_sha256=video_sha().upper())
    cfg = su.config(path, "upload", None)
    assert cfg["visibility"] == "PUBLIC"
    # the step uploads a copy checked now, so a re-render before it runs cannot go up instead
    frozen = pathlib.Path(cfg["file"])
    assert frozen.name == f"final.approved-{video_sha()[:12]}.mp4"
    (tmp_path / "final.mp4").write_bytes(b"video, re-rendered after the step was written")
    assert frozen.read_bytes() == video_bytes()
    assert not list(tmp_path.glob("*.part"))
    with pytest.raises(ValueError, match="not the file the user approved"):
        su.config(path, "upload", None)
    assert not list(tmp_path.glob("*.part"))
    (tmp_path / "final.mp4").write_bytes(b"video, re-rendered")  # the same name, another file
    with pytest.raises(ValueError, match="not the file the user approved"):
        su.config(path, "upload", None)


def test_the_channel_comes_from_the_vids_section_only(tmp_path):
    """The ## vids section names the channel; a key of the same name elsewhere does not count."""
    cfg = su.config(spec(tmp_path), "check", None)
    assert cfg["channel"] == CHANNEL


def test_an_upload_json_channel_must_match_the_vids_section(tmp_path):
    path = spec(tmp_path)
    data = json.loads(path.read_text())
    data["channel"] = {**CHANNEL, "handle": "@AJBarea-l6s"}
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="is not the one ## vids names"):
        su.config(path, "check", None)
    data["channel"] = CHANNEL
    path.write_text(json.dumps(data))
    assert su.config(path, "check", None)["channel"] == CHANNEL


@pytest.mark.parametrize(
    "text, message",
    [
        ("# none\n", "lacks youtube_channel_id, youtube_handle, google_account"),
        (context_text(CHANNEL).replace("google_account", "account"), "lacks google_account"),
        (
            context_text(CHANNEL).replace("```\n\n", "youtube_handle: '@AJBarea-l6s'\n```\n\n"),
            "youtube_handle twice",
        ),
    ],
)
def test_a_vids_section_that_names_no_single_channel_is_refused(tmp_path, text, message):
    path = spec(tmp_path)
    (tmp_path / ".claude" / "skill-context.md").write_text(text)
    with pytest.raises(ValueError, match=message):
        su.config(path, "check", None)


def test_no_skill_context_is_refused(tmp_path, monkeypatch):
    (tmp_path / "videos").mkdir()
    path = spec(tmp_path / "videos")
    (tmp_path / "videos" / ".claude" / "skill-context.md").unlink()
    monkeypatch.chdir(tmp_path)
    with pytest.raises(ValueError, match=r"no \.claude/skill-context\.md"):
        su.config(path, "check", None)
    # --context names one anywhere
    (tmp_path / "ctx.md").write_text(context_text(CHANNEL))
    assert su.config(path, "check", None, tmp_path / "ctx.md")["channel"] == CHANNEL


def test_the_nearest_skill_context_above_upload_json_is_used(tmp_path):
    spec(tmp_path)
    (tmp_path / "videos" / "09").mkdir(parents=True)
    path = spec(tmp_path / "videos" / "09")
    (tmp_path / "videos" / "09" / ".claude" / "skill-context.md").unlink()
    assert su.config(path, "check", None)["channel"] == CHANNEL


def test_a_comment_needs_the_video_url(tmp_path):
    with pytest.raises(ValueError, match="URL"):
        su.config(spec(tmp_path), "comment", None)
    cfg = su.config(spec(tmp_path), "comment", "https://youtube.com/shorts/abcdefghijk")
    assert cfg["comment"] == "Hi." and "file" not in cfg


def test_the_script_fills_title_description_and_comment(tmp_path):
    (tmp_path / "script.md").write_text(SCRIPT, encoding="utf-8")
    path = from_script_only(spec(tmp_path, script="script.md"))
    cfg = su.config(path, "upload", None)
    assert cfg["title"] == "I Fire My AI Manager"
    assert cfg["description"] == "Heph, my orchestrator, retires.\n\nAn AI avatar of AJ narrates."
    assert su.config(path, "comment", "https://youtu.be/abcdefghijk")["comment"] == (
        "What would yours write?"
    )


def test_a_script_that_fails_the_lint_is_refused(tmp_path):
    """The upload goes through the lint: here 'Heph' is in no description a viewer reads."""
    (tmp_path / "script.md").write_text(SCRIPT.replace("Heph, my orchestrator,", "It"), "utf-8")
    with pytest.raises(ValueError, match="name 'Heph' is explained nowhere"):
        su.config(spec(tmp_path, script="script.md"), "upload", None)


def test_main_writes_the_step_beside_the_spec(tmp_path, capsys):
    assert su.main([str(spec(tmp_path)), "check"]) == 0
    out = tmp_path / "upload.check.js"
    assert str(out.resolve()) in capsys.readouterr().out
    text = out.read_text()
    assert su.PLACEHOLDER not in text and '"step": "check"' in text


@pytest.mark.parametrize("public", [False, True])
@pytest.mark.parametrize("target", ["final.mp4", "hard.mp4", "FINAL.MP4", "script.md", "ctx"])
def test_main_never_overwrites_an_input(tmp_path, public, target):
    """The video (also by a hard link), the script and the skill-context are all kept; PUBLIC
    uploads a frozen copy, and the video it was copied from is still kept."""
    (tmp_path / "script.md").write_text(SCRIPT, encoding="utf-8")
    fields = {"visibility": "PUBLIC", "approved_sha256": video_sha()} if public else {}
    path = from_script_only(spec(tmp_path, script="script.md", **fields))
    assert su.main([str(path), "upload", "--out", str(tmp_path / "step.js")]) == 0  # the control
    (tmp_path / "hard.mp4").hardlink_to(tmp_path / "final.mp4")
    out = {"ctx": tmp_path / ".claude" / "skill-context.md"}.get(target, tmp_path / target)
    if target == "FINAL.MP4" and not out.exists():
        pytest.skip("a case-sensitive file system: FINAL.MP4 is another file")
    before = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    assert su.main([str(path), "upload", "--out", str(out)]) == 2
    assert all(p.read_bytes() == data for p, data in before.items())


@pytest.mark.parametrize(
    "shape, message",
    [
        ((128, 72, 1.0), "128x72, 1 s: not a Short"),
        ((72, 128, 181.0), "72x128, 181 s: not a Short"),
    ],
)
def test_a_landscape_or_long_video_is_refused(tmp_path, shape, message):
    """The steps read only the Shorts list, where a landscape or long video never appears."""
    path = spec(tmp_path)
    (tmp_path / "final.mp4").write_bytes(video_bytes(*shape))
    with pytest.raises(ValueError, match=message):
        su.config(path, "upload", None)


def test_a_portrait_video_stored_on_its_side_is_a_short(tmp_path):
    path = spec(tmp_path)
    (tmp_path / "final.mp4").write_bytes(video_bytes(128, 72, 1.0, turn=90))
    assert su.config(path, "upload", None)["file"].endswith("final.mp4")


def test_a_square_video_is_a_short(tmp_path):
    path = spec(tmp_path)
    (tmp_path / "final.mp4").write_bytes(video_bytes(96, 96, 1.0))
    assert su.config(path, "upload", None)["file"].endswith("final.mp4")


def test_the_template_alone_refuses_to_run():
    assert su.PLACEHOLDER in su.TEMPLATE.read_text()
    assert "the template does nothing alone" in su.TEMPLATE.read_text()


# ---------- the steps, run as browser_run_code_unsafe runs them ----------
NO_BROWSER = os.environ.get("TECHNE_NO_BROWSER") == "1"


def _driver() -> tuple[str, str] | None:
    try:
        from playwright._impl._driver import (  # ty: ignore[import-not-found]
            compute_driver_executable,
        )
    except ImportError:
        return None
    node, cli = compute_driver_executable()
    return str(node), str(pathlib.Path(cli).parent)


DRIVER = None if NO_BROWSER else _driver()
needs_driver = pytest.mark.skipif(DRIVER is None, reason="no playwright (TECHNE_NO_BROWSER=1)")


# How long the shipped step waits for the first row of the Shorts list, as its own message says.
ROWS_LIMIT = '.waitFor({ state: "visible", timeout: 30000 })'


def run_step(
    tmp_path,
    step: str,
    shown: str = "@ajbarea",
    existing: str = "",
    fault: str = "",
    channel=None,
    **fields,
) -> dict:
    assert DRIVER is not None
    path = spec(tmp_path, channel, **fields)
    url = ["--url", "https://youtube.com/shorts/abcdefghijk"] if step == "comment" else []
    assert su.main([str(path), step, *url]) == 0
    if existing == "NONE":
        # The list never shows a row, so the step waits its whole limit: 2 s here, not 30.
        script = tmp_path / f"upload.{step}.js"
        text = script.read_text()
        assert text.count(ROWS_LIMIT) == 1, "the 30 s wait for the Shorts list is gone"
        script.write_text(text.replace(ROWS_LIMIT, ROWS_LIMIT.replace("30000", "2000")))
    node, package = DRIVER
    done = subprocess.run(
        [
            node,
            str(HARNESS),
            package,
            str(tmp_path / f"upload.{step}.js"),
            shown,
            existing,
            fault,
            (channel or CHANNEL)["id"],
        ],
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


@needs_driver
def test_upload_fills_in_publishes_and_proves_one_copy(tmp_path):
    out = run_step(
        tmp_path, "upload", description="Heph, my orchestrator.\n\nAn AI avatar narrates."
    )
    assert "error" not in out, out
    assert out["result"]["url"] == "https://youtube.com/shorts/abcdefghijk"
    assert out["result"]["copies"] == 1
    published = out["state"]["published"]
    assert published["title"] == "A title"
    assert published["description"] == "Heph, my orchestrator.\n\nAn AI avatar narrates."
    assert sorted(published["checked"]) == sorted([*su.RADIOS, "UNLISTED"])
    assert out["state"]["files"] == ["final.mp4"]
    assert all("authuser=me%40example.com" in v for v in out["visits"])


@needs_driver
def test_upload_on_the_wrong_channel_changes_nothing(tmp_path):
    out = run_step(tmp_path, "upload", shown="@AJBarea-l6s")
    assert out["error"].startswith("wrong channel: the avatar menu shows @AJBarea-l6s")
    assert out["state"]["creates"] == 0 and out["state"]["files"] == []


@needs_driver
def test_upload_refuses_a_title_already_on_the_channel(tmp_path):
    out = run_step(tmp_path, "upload", existing="A title")
    assert "already on the channel 1 time(s)" in out["error"]
    assert out["state"]["creates"] == 0


@needs_driver
def test_check_counts_the_copies(tmp_path):
    out = run_step(tmp_path, "check", existing="A title")
    assert out["result"]["titles"] == ["An older Short", "A title"]
    assert out["result"]["copies"] == 1


@needs_driver
def test_an_empty_shorts_list_is_refused_unless_the_channel_is_new(tmp_path):
    """A list still loading reads as empty, which would let a duplicate through."""
    out = run_step(tmp_path, "upload", existing="NONE")
    assert "showed no rows" in out["error"] and out["state"]["creates"] == 0


@needs_driver
def test_a_new_channel_uploads_with_new_channel(tmp_path):
    out = run_step(tmp_path, "upload", existing="NONE", new_channel=True)
    assert "error" not in out, out
    assert out["result"]["copies"] == 1


@needs_driver
def test_allow_duplicate_does_not_read_an_empty_list_as_a_new_channel(tmp_path):
    out = run_step(tmp_path, "upload", existing="NONE", allow_duplicate=True)
    assert "showed no rows" in out["error"] and out["state"]["creates"] == 0


@needs_driver
def test_new_channel_does_not_let_a_duplicate_through(tmp_path):
    out = run_step(tmp_path, "upload", existing="A title", new_channel=True)
    assert "already on the channel 1 time(s)" in out["error"]
    assert out["state"]["creates"] == 0


@needs_driver
def test_allow_duplicate_uploads_a_second_copy(tmp_path):
    out = run_step(tmp_path, "upload", existing="A title", allow_duplicate=True)
    assert "error" not in out, out
    assert out["result"]["copies"] == 2


@needs_driver
def test_a_handle_mentioned_in_the_menu_is_not_the_accounts_handle(tmp_path):
    """The name line reads 'Fan of @ajbarea'; the handle line is @AJBarea-l6s."""
    out = run_step(tmp_path, "upload", shown="@AJBarea-l6s", fault="mention")
    assert out["error"].startswith("wrong channel: the avatar menu shows @AJBarea-l6s"), out
    assert out["state"]["creates"] == 0


@needs_driver
def test_a_comment_that_mentions_our_handle_is_not_ours(tmp_path):
    """@someone wrote '@ajbarea Hi.': ours is still posted and pinned."""
    out = run_step(tmp_path, "comment", fault="stranger")
    assert "error" not in out, out
    assert [c["text"] for c in out["state"]["comments"]] == ["@ajbarea Hi.", "Hi."]
    assert out["state"]["pins"] == 1


@needs_driver
@pytest.mark.parametrize(
    "fault, message",
    [
        ("otherowner", "belongs to channel UC" + "b" * 22),
        ("noowner", "belongs to channel (not found on the page)"),
        ("othervideo", "video zzzzzzzzzzz belongs to channel"),
    ],
)
def test_a_comment_goes_only_on_our_own_video(tmp_path, fault, message):
    out = run_step(tmp_path, "comment", fault=fault)
    assert message in out.get("error", ""), out
    assert out["state"]["comments"] == [] and out["state"]["pins"] == 0


@needs_driver
def test_comment_posts_pins_and_reads_the_pin_back(tmp_path):
    out = run_step(tmp_path, "comment", comment="What would yours write?")
    assert "error" not in out, out
    assert out["result"]["pinned"] is True
    assert out["state"]["comments"] == [{"text": "What would yours write?", "pinned": False}]
    assert out["state"]["pins"] == 1
    assert out["visits"] == [
        "https://www.youtube.com/watch?v=abcdefghijk&authuser=me%40example.com"
    ]


@needs_driver
def test_comment_on_the_wrong_channel_posts_nothing(tmp_path):
    out = run_step(tmp_path, "comment", shown="@AJBarea-l6s")
    assert out["error"].startswith("wrong channel")
    assert out["state"]["comments"] == [] and out["state"]["pins"] == 0


@needs_driver
@pytest.mark.parametrize(
    "fault, message",
    [
        ("noshift", "the box reads back"),
        ("stuckradio", "VIDEO_HAS_ALTERED_CONTENT_YES did not take"),
        ("double", "shows 2 copies"),
    ],
)
def test_upload_stops_when_studio_does_not_do_what_was_asked(tmp_path, fault, message):
    out = run_step(tmp_path, "upload", fault=fault, description="One.\n\nTwo.")
    assert message in out.get("error", ""), out


@needs_driver
def test_comment_fails_when_the_pin_does_not_take(tmp_path):
    out = run_step(tmp_path, "comment", fault="nopin")
    assert 'does not read "Pinned by @ajbarea"' in out.get("error", ""), out


@needs_driver
def test_a_rerun_waits_for_comments_to_load_and_posts_nothing_twice(tmp_path):
    out = run_step(tmp_path, "comment", fault="lazy")
    assert "error" not in out, out
    assert "the comment is already posted" in out["result"]["log"]
    assert out["state"]["comments"] == [] and out["state"]["pins"] == 0


@needs_driver
def test_check_on_a_new_channel_reads_an_empty_list_with_new_channel(tmp_path):
    out = run_step(tmp_path, "check", existing="NONE", new_channel=True)
    assert out["result"]["titles"] == [] and out["result"]["copies"] == 0


@needs_driver
def test_a_sibling_handle_is_not_taken_for_ours(tmp_path):
    """'@ajbarea-l6s' already left the same comment: ours is still posted and pinned."""
    out = run_step(tmp_path, "comment", fault="sibling")
    assert "error" not in out, out
    assert [c.get("author") for c in out["state"]["comments"]] == ["@ajbarea-l6s", None]
    assert out["state"]["pins"] == 1


@needs_driver
def test_the_link_is_read_from_whichever_dialog_says_published(tmp_path):
    out = run_step(tmp_path, "upload", fault="pubdialog")
    assert "error" not in out, out
    assert out["result"]["url"] == "https://youtube.com/shorts/abcdefghijk"


@needs_driver
def test_a_handle_with_a_hyphen_or_a_dot_is_matched_whole(tmp_path):
    channel = {**CHANNEL, "handle": "@aj-bar.ea"}
    out = run_step(tmp_path, "upload", shown="@aj-bar.ea", channel=channel)
    assert "error" not in out, out
    (tmp_path / "longer").mkdir()
    out = run_step(tmp_path / "longer", "upload", shown="@aj-bar.eax", channel=channel)
    assert out["error"].startswith("wrong channel")
    (tmp_path / "dot").mkdir()  # '@aj-barxea' left the same comment: the dot is not any letter
    out = run_step(
        tmp_path / "dot", "comment", shown="@aj-bar.ea", fault="sibling", channel=channel
    )
    assert [c.get("author") for c in out["state"]["comments"]] == ["@aj-barxea", None], out


@needs_driver
def test_a_shorts_list_past_one_page_is_refused_unless_allow_duplicate(tmp_path):
    out = run_step(tmp_path, "upload", fault="paged")
    assert "runs past one page" in out.get("error", ""), out
    assert out["state"]["creates"] == 0
    (tmp_path / "dup").mkdir()
    out = run_step(tmp_path / "dup", "upload", fault="paged", allow_duplicate=True)
    assert "error" not in out, out


@needs_driver
def test_our_reply_under_someone_elses_comment_is_not_our_comment(tmp_path):
    out = run_step(tmp_path, "comment", fault="reply")
    assert "error" not in out, out
    assert [c["text"] for c in out["state"]["comments"]] == ["Hi?", "Hi."]
    assert out["state"]["pins"] == 1


@needs_driver
def test_a_comment_that_says_pinned_by_is_still_pinned(tmp_path):
    out = run_step(tmp_path, "comment", comment="Hi. Pinned by @ajbarea, they said.")
    assert "error" not in out, out
    assert out["state"]["pins"] == 1


@needs_driver
def test_public_uploads_the_frozen_copy(tmp_path):
    out = run_step(tmp_path, "upload", visibility="PUBLIC", approved_sha256=video_sha())
    assert "error" not in out, out
    assert out["state"]["files"] == [f"final.approved-{video_sha()[:12]}.mp4"]


@needs_driver
@pytest.mark.parametrize("fault, refused", [("nofooter", False), ("full", True)])
def test_with_no_page_footer_a_full_page_is_refused(tmp_path, fault, refused):
    out = run_step(tmp_path, "upload", fault=fault)
    assert ("runs past one page" in out.get("error", "")) is refused, out


@needs_driver
def test_a_failure_after_publishing_never_says_run_again(tmp_path):
    """The publish fills the list's page: the recount must not refuse as if nothing went up."""
    out = run_step(tmp_path, "upload", fault="crosspage")
    assert "error" not in out, out
    assert out["result"]["copies"] == 1


@needs_driver
def test_a_recount_failure_carries_the_url_and_forbids_a_rerun(tmp_path):
    out = run_step(tmp_path, "upload", fault="double")
    assert "abcdefghijk" in out["error"] and "Do not upload again" in out["error"], out
    assert "run again" not in out["error"]


@needs_driver
def test_a_failure_before_publishing_names_the_draft(tmp_path):
    out = run_step(tmp_path, "upload", fault="stucktitle")
    assert "Nothing was published" in out["error"] and "draft" in out["error"], out
    assert "published" not in out["state"]


def test_a_refused_non_short_leaves_no_frozen_copy(tmp_path):
    path = spec(tmp_path)
    (tmp_path / "final.mp4").write_bytes(video_bytes(128, 72, 1.0))
    sha = hashlib.sha256(video_bytes(128, 72, 1.0)).hexdigest()
    data = json.loads(path.read_text())
    path.write_text(json.dumps({**data, "visibility": "PUBLIC", "approved_sha256": sha}))
    with pytest.raises(ValueError, match="not a Short"):
        su.config(path, "upload", None)
    assert sorted(p.name for p in tmp_path.glob("final*")) == ["final.mp4"]


@needs_driver
def test_a_wrong_channel_after_publishing_carries_the_url_and_forbids_a_rerun(tmp_path):
    out = run_step(tmp_path, "upload", fault="switch")
    error = out.get("error", "")
    assert error.startswith("published https://youtube.com/shorts/abcdefghijk"), out
    assert "wrong channel" in error and "Do not upload again" in error
    assert "run again" not in error


@pytest.mark.parametrize("step", ["check", "upload", "comment"])
@pytest.mark.parametrize(
    "target",
    ["final.mp4", "script.md", "ctx", "spec", "template", "outpath", "frozen"],
)
def test_out_is_refused_on_every_step_before_any_work(tmp_path, step, target):
    """config() refuses before writing anything, so a broken guard here never touches the
    skill's own scripts; PUBLIC's frozen copy is not even made."""
    (tmp_path / "script.md").write_text(SCRIPT, encoding="utf-8")
    fields = {"visibility": "PUBLIC", "approved_sha256": video_sha()} if step == "upload" else {}
    path = from_script_only(spec(tmp_path, script="script.md", **fields))
    out = {
        "ctx": tmp_path / ".claude" / "skill-context.md",
        "spec": path,
        "template": su.TEMPLATE,
        "outpath": su.HERE / "outpath.py",
        "frozen": tmp_path / f"final.approved-{video_sha()[:12]}.mp4",
    }.get(target, tmp_path / target)
    url = "https://youtube.com/shorts/abcdefghijk" if step == "comment" else None
    if target == "frozen" and step != "upload":  # an earlier PUBLIC upload's record
        out.write_bytes(video_bytes())
    before = sorted(tmp_path.glob("final.approved-*"))
    with pytest.raises(ValueError, match="must not overwrite or sit inside an input"):
        su.config(path, step, url, out_path=out)
    assert sorted(tmp_path.glob("final.approved-*")) == before


@pytest.mark.parametrize("key", ["title", "description", "comment"])
def test_upload_json_may_not_change_what_the_script_says(tmp_path, key):
    """The lint checked the script's text (Heph explained); a different description here would
    go up unchecked."""
    (tmp_path / "script.md").write_text(SCRIPT, encoding="utf-8")
    path = from_script_only(spec(tmp_path, script="script.md"))
    data = json.loads(path.read_text())
    path.write_text(json.dumps({**data, key: "A short about my week."}))
    with pytest.raises(ValueError, match=f'"{key}" differs from the script'):
        su.config(path, "upload", None)


def test_upload_json_may_repeat_what_the_script_says(tmp_path):
    (tmp_path / "script.md").write_text(SCRIPT, encoding="utf-8")
    fields = {"title": "I Fire My AI Manager", "comment": "", "description": ""}
    path = spec(tmp_path, script="script.md", **fields)
    assert su.config(path, "upload", None)["title"] == "I Fire My AI Manager"


def test_an_upload_with_no_description_is_refused(tmp_path):
    with pytest.raises(ValueError, match="no description"):
        su.config(spec(tmp_path, description="  "), "upload", None)
    no_field = SCRIPT.replace("- **Description:**\n", "- **Notes:**\n").replace(
        "Visual Overlay:** None.", "Visual Overlay:** a name tag reading 'Heph'."
    )  # the overlay explains Heph, so the lint passes and only the upload refuses
    (tmp_path / "script.md").write_text(no_field, encoding="utf-8")
    with pytest.raises(ValueError, match="no description"):
        su.config(from_script_only(spec(tmp_path, script="script.md")), "upload", None)


def test_a_field_the_script_lacks_is_named_as_missing(tmp_path):
    (tmp_path / "script.md").write_text(SCRIPT.replace("- **Pinned comment:**", "- **Note:**"))
    path = from_script_only(spec(tmp_path, script="script.md"))
    path.write_text(json.dumps({**json.loads(path.read_text()), "comment": "Hi."}))
    with pytest.raises(ValueError, match='"comment" is missing from the script'):
        su.config(path, "comment", "https://youtu.be/abcdefghijk")


def test_an_earlier_copy_of_a_video_with_glob_characters_is_kept(tmp_path):
    path = spec(tmp_path, file="final[1].mp4")
    (tmp_path / "final[1].mp4").write_bytes(video_bytes())
    earlier = tmp_path / "final[1].approved-0123456789ab.mp4"
    earlier.write_bytes(video_bytes())
    with pytest.raises(ValueError, match="must not overwrite"):
        su.config(path, "check", None, out_path=earlier)


def test_no_writer_may_put_a_file_in_the_skills_scripts_folder():
    outpath = importlib.util.spec_from_file_location("vids_outpath", SCRIPTS / "outpath.py")
    assert outpath and outpath.loader
    module = importlib.util.module_from_spec(outpath)
    outpath.loader.exec_module(module)
    assert module.refusal(SCRIPTS / "check_script.py", []) is not None
    assert module.refusal(SCRIPTS / "new-file.json", []) is not None


EARLIER = "approved-0123456789ab.mp4"


@pytest.mark.parametrize("shape", ["plain", "symlink", "dotdot", "hardlink"])
def test_the_frozen_copies_are_guarded_where_they_are_written(tmp_path, shape):
    """The guard names the frozen copies from the resolved video, the path config() writes
    beside: a symlinked or '..' file name cannot point it at names that are never written."""
    path = spec(tmp_path)
    renders = tmp_path / "renders"
    renders.mkdir()
    real = renders / "v3.mp4"
    real.write_bytes(video_bytes())
    named = {"plain": "renders/v3.mp4", "dotdot": "nosuch/../renders/v3.mp4"}.get(
        shape, "final.mp4"
    )
    (tmp_path / "final.mp4").unlink()
    if shape == "symlink":
        (tmp_path / "final.mp4").symlink_to(real)
    elif shape == "hardlink":
        (tmp_path / "final.mp4").hardlink_to(real)
    data = json.loads(path.read_text())
    sha = video_sha()
    path.write_text(
        json.dumps({**data, "file": named, "visibility": "PUBLIC", "approved_sha256": sha})
    )
    target = (tmp_path / "final.mp4").resolve() if shape == "hardlink" else real
    new = target.with_name(f"{target.stem}.approved-{sha[:12]}.mp4")
    with pytest.raises(ValueError, match="must not overwrite"):
        su.config(path, "upload", None, out_path=new)
    earlier = target.with_name(f"{target.stem}.{EARLIER}")
    earlier.write_bytes(b"the record of an earlier upload")
    with pytest.raises(ValueError, match="must not overwrite"):
        su.config(path, "check", None, out_path=earlier)
    assert earlier.read_bytes() == b"the record of an earlier upload"


def test_a_junk_approved_sha256_does_not_break_an_unlisted_step(tmp_path):
    path = spec(tmp_path, approved_sha256="ab/cd")
    assert su.main([str(path), "check"]) == 0  # main always guards an --out


@pytest.mark.parametrize("value", [0, False, 3.5, ["x"]])
@pytest.mark.parametrize("key", ["title", "description", "comment"])
def test_a_field_that_is_not_text_is_refused(tmp_path, key, value):
    url = "https://youtu.be/abcdefghijk" if key == "comment" else None
    step = {"title": "check", "description": "upload", "comment": "comment"}[key]
    with pytest.raises(ValueError, match=f'"{key}" must be text'):
        su.config(spec(tmp_path, **{key: value}), step, url)


def test_a_null_description_is_no_description(tmp_path):
    with pytest.raises(ValueError, match="no description"):
        su.config(spec(tmp_path, description=None), "upload", None)


def two_cuts(youtube: str) -> str:
    """SCRIPT's segment as a Long and a Short cut, with the given YouTube sections."""
    seg = SCRIPT[SCRIPT.index("### Segment 1") : SCRIPT.index("## YouTube metadata")]
    body = SCRIPT[SCRIPT.index("- **Title:**") :]
    return (
        "Names: 'Heph'\n\n## Long version\n\n"
        + seg
        + "## Short\n\n"
        + seg
        + youtube.format(body=body)
    )


@pytest.mark.parametrize(
    "youtube, version, ok",
    [
        ("## YouTube metadata (Long version)\n\n{body}", "Short", False),
        ("## YouTube metadata (Long version)\n\n{body}", "Long", False),  # Short: no section
        ("## YouTube metadata\n\n{body}", "Short", True),
        ("## YouTube (Long version)\n\n{body}\n## YouTube (Short)\n\n{body}", "Short", True),
        ("## YouTube metadata\n\n{body}", "Shrot", False),
        ("## YouTube metadata\n\n{body}", 3, False),
    ],
)
def test_version_picks_its_own_youtube_section(tmp_path, youtube, version, ok):
    (tmp_path / "script.md").write_text(two_cuts(youtube), encoding="utf-8")
    path = from_script_only(spec(tmp_path, script="script.md", version=version))
    if ok:
        assert su.config(path, "upload", None)["title"] == "I Fire My AI Manager"
    else:
        with pytest.raises(ValueError, match=r"version|YouTube"):
            su.config(path, "upload", None)


def cuts_script(
    cuts: tuple[str, str],
    youtube: list[tuple[str, str]],
    overlays=("None.", "None."),
    spoken=("I fire my manager, Heph.", "I fire my manager, Heph."),
    descriptions: tuple[str, ...] = (),
):
    """SCRIPT's segment under two cuts (each with its own overlay and spoken line), then one
    '## YouTube' section per (heading, title), with the given descriptions in turn."""
    seg = SCRIPT[SCRIPT.index("### Segment 1") : SCRIPT.index("## YouTube metadata")]
    body = SCRIPT[SCRIPT.index("- **Description:**") :]
    text = "Names: 'Heph'\n\n"
    for cut, overlay, line in zip(cuts, overlays, spoken, strict=True):
        shown = seg.replace("Visual Overlay:** None.", f"Visual Overlay:** {overlay}")
        text += f"## {cut}\n\n" + shown.replace("I fire my manager, Heph.", line)
    for i, (heading, title) in enumerate(youtube):
        own = (
            body.replace("Heph, my orchestrator, retires.", descriptions[i])
            if descriptions
            else body
        )
        text += f"## {heading}\n\n- **Title:** {title}\n" + own + "\n"
    return text


@pytest.mark.parametrize(
    "cuts", [("Short", "Short v2"), ("Short v2", "Short"), ("Long", "Long version")]
)
def test_each_cut_uploads_its_own_section_when_one_name_holds_the_other(tmp_path, cuts):
    youtube = [(f"YouTube ({c})", f"Title of {c}") for c in cuts]
    (tmp_path / "script.md").write_text(cuts_script(cuts, youtube), encoding="utf-8")
    for cut in cuts:
        path = from_script_only(spec(tmp_path, script="script.md", version=cut))
        assert su.config(path, "upload", None)["title"] == f"Title of {cut}"


def test_a_sole_section_for_the_longer_cut_is_not_the_shorter_cuts(tmp_path):
    youtube = [("YouTube (Short v2)", "T for v2")]
    (tmp_path / "script.md").write_text(cuts_script(("Short", "Short v2"), youtube), "utf-8")
    path = from_script_only(spec(tmp_path, script="script.md", version="Short"))
    with pytest.raises(ValueError, match="Short"):
        su.config(path, "upload", None)


def test_a_version_naming_two_cuts_is_refused(tmp_path):
    youtube = [("YouTube (Long version)", "L"), ("YouTube (Short version)", "T")]
    cuts = ("Long version", "Short version")
    (tmp_path / "script.md").write_text(cuts_script(cuts, youtube), encoding="utf-8")
    path = from_script_only(spec(tmp_path, script="script.md", version="version"))
    with pytest.raises(ValueError, match="2 versions named like 'version'"):
        su.config(path, "upload", None)


def test_a_name_one_cut_says_and_explains_needs_nothing_from_the_other(tmp_path):
    """The Long says Heph and shows a name tag; the Short never says Heph; the shared description
    does not explain it. Both cuts go up."""
    text = cuts_script(
        ("Long", "Short"),
        [("YouTube", "T")],
        overlays=("a name tag reading 'Heph'.", "None."),
        spoken=("I fire my manager, Heph.", "I fire my manager."),
        descriptions=("My orchestrator retires.",),
    )
    (tmp_path / "script.md").write_text(text, encoding="utf-8")
    for cut in ("Long", "Short"):
        path = from_script_only(spec(tmp_path, script="script.md", version=cut))
        assert su.config(path, "upload", None)["title"] == "T"


def test_another_cuts_overlay_does_not_explain_a_name_for_this_cut(tmp_path):
    """Both cuts say Heph; only the Long shows a name tag; the description never says Heph."""
    text = cuts_script(
        ("Long", "Short"),
        [("YouTube", "T")],
        overlays=("a name tag reading 'Heph'.", "None."),
        descriptions=("My orchestrator retires.",),
    )
    (tmp_path / "script.md").write_text(text, encoding="utf-8")
    for cut in ("Long", "Short"):
        path = from_script_only(spec(tmp_path, script="script.md", version=cut))
        with pytest.raises(
            ValueError, match=r"name 'Heph' is explained nowhere .* in the Short cut"
        ):
            su.config(path, "upload", None)


def test_each_cut_is_explained_by_its_own_section_only(tmp_path):
    """The Long's section explains Heph and the Short's does not, but the Short shows a name tag:
    both go up; reading the other cut's section would refuse the Long."""
    text = cuts_script(
        ("Long", "Short"),
        [("YouTube (Long)", "L"), ("YouTube (Short)", "S")],
        overlays=("None.", "a name tag reading 'Heph'."),
        descriptions=("Heph, my orchestrator, retires.", "My orchestrator retires."),
    )
    (tmp_path / "script.md").write_text(text, encoding="utf-8")
    for cut, title in (("Long", "L"), ("Short", "S")):
        path = from_script_only(spec(tmp_path, script="script.md", version=cut))
        assert su.config(path, "upload", None)["title"] == title


@pytest.mark.parametrize("heading", ["YouTube metadata (Long)", "YouTube metadata (Long version)"])
def test_a_heading_naming_a_cut_by_part_of_its_name_serves_that_cut_only(tmp_path, heading):
    """'(Long)' names the cut 'Long version', as --version Long does: never the Short's text."""
    text = cuts_script(
        ("Long version", "Short"), [(heading, "L")], overlays=("a tag 'Heph'.", "a tag 'Heph'.")
    )
    (tmp_path / "script.md").write_text(text, encoding="utf-8")
    long_cut = from_script_only(spec(tmp_path, script="script.md", version="Long"))
    assert su.config(long_cut, "upload", None)["title"] == "L"
    short = from_script_only(spec(tmp_path, script="script.md", version="Short"))
    with pytest.raises(ValueError, match="0 '## YouTube' sections for the cut 'Short'"):
        su.config(short, "upload", None)


def test_a_heading_naming_no_single_cut_is_refused_at_upload(tmp_path):
    text = cuts_script(
        ("Long version", "Short version"),
        [("YouTube metadata (version)", "X")],
        overlays=("a tag 'Heph'.", "a tag 'Heph'."),
    )
    (tmp_path / "script.md").write_text(text, encoding="utf-8")
    path = from_script_only(spec(tmp_path, script="script.md", version="Short"))
    with pytest.raises(ValueError, match="2 versions named like 'version'"):
        su.config(path, "upload", None)


def test_a_version_on_a_one_cut_script_says_to_leave_it_out(tmp_path):
    (tmp_path / "script.md").write_text(SCRIPT, encoding="utf-8")
    path = from_script_only(spec(tmp_path, script="script.md", version="Short"))
    with pytest.raises(ValueError, match="one unnamed cut; leave out the version"):
        su.config(path, "upload", None)


def test_a_title_on_two_lines_is_refused(tmp_path):
    with pytest.raises(ValueError, match="on one line"):
        su.config(spec(tmp_path, title="I Fire\nMy AI Manager"), "check", None)


@pytest.mark.parametrize("key, value", [("script", 5), ("script", True), ("version", 3)])
def test_script_and_version_must_be_text(tmp_path, key, value):
    with pytest.raises(ValueError, match=f'"{key}" must be text'):
        su.config(spec(tmp_path, **{key: value}), "upload", None)


def test_a_blank_title_is_refused(tmp_path):
    with pytest.raises(ValueError, match="title must be"):
        su.config(spec(tmp_path, title="   "), "check", None)


@pytest.mark.parametrize("said", ["Heph's note", "the Hephs", "Heph'll know"])
def test_a_name_said_with_a_suffix_is_still_owed_by_that_cut(tmp_path, said):
    """The Short says the name only as "Heph's"; its own section never explains it."""
    text = cuts_script(
        ("Long", "Short"),
        [("YouTube (Long)", "L"), ("YouTube (Short)", "S")],
        spoken=("I fire my manager, Heph.", f"I keep {said} close."),
        descriptions=("Heph, my orchestrator, retires.", "A short video."),
    )
    (tmp_path / "script.md").write_text(text, encoding="utf-8")
    path = from_script_only(spec(tmp_path, script="script.md", version="Short"))
    with pytest.raises(ValueError, match="name 'Heph' is explained nowhere"):
        su.config(path, "upload", None)


def one_section_two_blocks(order: tuple[str, str]) -> str:
    seg = SCRIPT[SCRIPT.index("### Segment 1") : SCRIPT.index("## YouTube metadata")]
    text = "Names: 'Heph'\n\n## Long version\n\n" + seg + "## Short\n\n" + seg
    text += "## YouTube metadata\n\n"
    for cut in order:
        text += (
            f"### {cut}\n\n- **Title:** {cut} title\n- **Description:** Heph, my orchestrator.\n"
        )
    return text


@pytest.mark.parametrize("order", [("Short", "Long version"), ("Long version", "Short")])
def test_one_section_with_a_block_per_cut_is_refused(tmp_path, order):
    """Its second Title would overwrite the first, so one cut would publish the other's."""
    (tmp_path / "script.md").write_text(one_section_two_blocks(order), encoding="utf-8")
    path = from_script_only(spec(tmp_path, script="script.md", version="Short"))
    with pytest.raises(ValueError, match="given twice in one YouTube section"):
        su.config(path, "upload", None)


@pytest.mark.parametrize(
    "heading, message",
    [
        ("YouTube metadata (both cuts)", "no version named like 'both cuts'"),
        ("YouTube metadata: Short", "names a cut outside parentheses"),
    ],
)
def test_the_lint_refuses_a_heading_the_upload_would(tmp_path, heading, message):
    text = cuts_script(
        ("Long version", "Short"), [(heading, "T")], overlays=("a tag 'Heph'.", "a tag 'Heph'.")
    )
    lint = su._sibling("check_script")
    assert any(message in m for _, m in lint.check(text)), lint.check(text)
    (tmp_path / "script.md").write_text(text, encoding="utf-8")
    path = from_script_only(spec(tmp_path, script="script.md", version="Short"))
    with pytest.raises(ValueError, match=message):
        su.config(path, "upload", None)


def test_a_cuts_own_section_beats_the_shared_one(tmp_path):
    text = cuts_script(
        ("Long", "Short"),
        [("YouTube metadata (Short)", "Own"), ("YouTube metadata", "Shared")],
        overlays=("a tag 'Heph'.", "a tag 'Heph'."),
    )
    (tmp_path / "script.md").write_text(text, encoding="utf-8")
    for cut, title in (("Short", "Own"), ("Long", "Shared")):
        path = from_script_only(spec(tmp_path, script="script.md", version=cut))
        assert su.config(path, "upload", None)["title"] == title


def test_old_bold_metadata_heading_fails_loudly(tmp_path, capsys):
    seg = SCRIPT[SCRIPT.index("### Segment 1") : SCRIPT.index("## YouTube metadata")]
    text = (
        "Names: 'Heph'\n\n## Long version\n\n"
        + seg
        + "## Short\n\n"
        + seg
        + "## YouTube Studio Metadata\n\n**Long version**\n\nTitle: Long\n\n"
        + "**Short**\n\nTitle: Short\nDescription: Heph, my orchestrator.\n"
    )
    script_path = tmp_path / "script.md"
    script_path.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError) as err:
        su.from_script(script_path, "Short")
    msg = str(err.value)
    assert str(script_path) in msg and "## YouTube metadata (Short)" in msg
    upload_path = from_script_only(spec(tmp_path, script="script.md", version="Short"))
    assert su.main([str(upload_path), "upload"]) == 2
    err_out = capsys.readouterr().err
    assert "script.md" in err_out and "## YouTube metadata (Short)" in err_out


def test_from_script_never_returns_empty_dict_when_section_has_no_fields(tmp_path, capsys):
    seg = SCRIPT[SCRIPT.index("### Segment 1") : SCRIPT.index("## YouTube metadata")]
    text = (
        "Names: 'Heph'\n\n## Long version\n\n"
        + seg.replace("Visual Overlay:** None.", "Visual Overlay:** a tag 'Heph'.")
        + "## Short\n\n"
        + seg.replace("Visual Overlay:** None.", "Visual Overlay:** a tag 'Heph'.")
        + "## YouTube metadata (Short)\n\n- **Tags:** agent, short\n"
    )
    script_path = tmp_path / "script.md"
    script_path.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError) as err:
        su.from_script(script_path, "Short")
    msg = str(err.value)
    assert str(script_path) in msg and "## YouTube metadata (Short)" in msg
    upload_path = from_script_only(spec(tmp_path, script="script.md", version="Short"))
    assert su.main([str(upload_path), "upload"]) == 2
    err_out = capsys.readouterr().err
    assert "script.md" in err_out and "## YouTube metadata (Short)" in err_out


def test_the_empty_metadata_error_names_a_heading_the_lint_accepts(tmp_path):
    seg = SCRIPT[SCRIPT.index("### Segment 1") : SCRIPT.index("## YouTube metadata")]
    seg = seg.replace("Visual Overlay:** None.", "Visual Overlay:** a tag 'Heph'.")
    text = (
        f"Names: 'Heph'\n\n## Long version (16:9)\n\n{seg}## Short (9:16)\n\n{seg}"
        "## YouTube metadata (Short)\n\n- **Tags:** agent, short\n"
    )
    script_path = tmp_path / "script.md"
    script_path.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError, match=r"expected '## YouTube metadata \(Short\)' with"):
        su.from_script(script_path, "Short")
