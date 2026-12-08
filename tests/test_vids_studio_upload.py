"""graphe:vids `studio_upload.py`: the YouTube Studio steps written for the Playwright MCP.

The config tests run anywhere. The step tests run each generated step the way the MCP's
browser_run_code does, against stand-in Studio and watch pages built from the selectors verified
live on 2026-12-08 (tests/fixtures/vids/studio_harness.js). They prove the steps' own logic (the
channel check, the read-backs, the duplicate count, the pin check); only a live run proves the
selectors still match YouTube.
"""

from __future__ import annotations

import importlib.util
import json
import os
import pathlib
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "plugins" / "graphe" / "skills" / "vids" / "scripts"
HARNESS = ROOT / "tests" / "fixtures" / "vids" / "studio_harness.js"
_spec = importlib.util.spec_from_file_location("vids_studio_upload", SCRIPTS / "studio_upload.py")
assert _spec and _spec.loader
su = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = su
_spec.loader.exec_module(su)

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


def spec(tmp_path, **fields) -> pathlib.Path:
    (tmp_path / "final.mp4").write_bytes(b"video")
    data = {"channel": CHANNEL, "file": "final.mp4", "title": "A title", "comment": "Hi.", **fields}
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
        ({"channel": None}, "no channel"),
        ({"channel": {**CHANNEL, "id": "UCshort"}}, "not a YouTube channel id"),
        ({"channel": {**CHANNEL, "handle": "ajbarea"}}, "must read @name"),
        ({"channel": {**CHANNEL, "account": "me"}}, "email"),
        ({"title": ""}, "title must be 1 to 100"),
        ({"title": "x" * 101}, "title must be 1 to 100"),
        ({"title": "a <b>"}, "no < or >"),
        ({"description": "x" * 5001}, "5000 characters"),
        ({"description": "see <here>"}, "no < >"),
        ({"file": "missing.mp4"}, "is not a file"),
        ({"visibility": "PRIVATE"}, "UNLISTED or PUBLIC"),
        ({"visibility": "PUBLIC"}, '"approved": true'),
        ({"visibility": "PUBLIC", "approved": "yes"}, '"approved": true'),
    ],
)
def test_a_bad_upload_config_is_refused(tmp_path, fields, message):
    with pytest.raises(ValueError, match=None) as err:
        su.config(spec(tmp_path, **fields), "upload", None)
    assert message in str(err.value)


def test_public_needs_the_users_approval(tmp_path):
    cfg = su.config(spec(tmp_path, visibility="public", approved=True), "upload", None)
    assert cfg["visibility"] == "PUBLIC"


def test_a_comment_needs_the_video_url(tmp_path):
    with pytest.raises(ValueError, match="URL"):
        su.config(spec(tmp_path), "comment", None)
    cfg = su.config(spec(tmp_path), "comment", "https://youtube.com/shorts/abcdefghijk")
    assert cfg["comment"] == "Hi." and "file" not in cfg


def test_the_script_fills_title_description_and_comment(tmp_path):
    (tmp_path / "script.md").write_text(SCRIPT, encoding="utf-8")
    path = spec(tmp_path, script="script.md")
    data = json.loads(path.read_text())
    for key in ("title", "comment"):
        del data[key]
    path.write_text(json.dumps(data))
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


def test_main_refuses_to_overwrite_the_video(tmp_path, capsys):
    path = spec(tmp_path)
    assert su.main([str(path), "upload", "--out", str(tmp_path / "final.mp4")]) == 2
    assert (tmp_path / "final.mp4").read_bytes() == b"video"


def test_the_template_alone_refuses_to_run():
    assert su.PLACEHOLDER in su.TEMPLATE.read_text()
    assert "the template does nothing alone" in su.TEMPLATE.read_text()


# ---------- the steps, run as browser_run_code runs them ----------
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


def run_step(
    tmp_path, step: str, shown: str = "@ajbarea", existing: str = "", fault: str = "", **fields
) -> dict:
    assert DRIVER is not None
    path = spec(tmp_path, **fields)
    url = ["--url", "https://youtube.com/shorts/abcdefghijk"] if step == "comment" else []
    assert su.main([str(path), step, *url]) == 0
    node, package = DRIVER
    done = subprocess.run(
        [node, str(HARNESS), package, str(tmp_path / f"upload.{step}.js"), shown, existing, fault],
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
def test_a_new_channel_uploads_with_allow_duplicate(tmp_path):
    out = run_step(tmp_path, "upload", existing="NONE", allow_duplicate=True)
    assert "error" not in out, out
    assert out["result"]["copies"] == 1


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
def test_check_on_a_new_channel_reads_an_empty_list_with_allow_duplicate(tmp_path):
    out = run_step(tmp_path, "check", existing="NONE", allow_duplicate=True)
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
