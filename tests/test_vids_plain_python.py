"""graphe:vids scripts that SKILL.md runs on plain python3: each runs on the oldest one.

`make test-hooks-oldest` sets TECHNE_GUARD_PYTHON to 3.9 (the doctors' floor), so a newer API
(math.sumprod, itertools.pairwise, zip's strict) fails here rather than on the user's machine.
"""

# ruff: noqa: RUF001  # the segment span uses an en dash, as the lint expects
from __future__ import annotations

import json
import os
import pathlib
import shutil
import subprocess

import pytest
from conftest import HOOK_PYTHON

SCRIPTS = pathlib.Path(__file__).resolve().parent.parent / "plugins/graphe/skills/vids/scripts"
HAVE_FFMPEG = all(shutil.which(t) for t in ("ffmpeg", "ffprobe"))
NO_FFMPEG = os.environ.get("TECHNE_NO_FFMPEG") == "1"
needs_ffmpeg = pytest.mark.skipif(not HAVE_FFMPEG and NO_FFMPEG, reason="no ffmpeg (declared)")


def run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [HOOK_PYTHON, *args], capture_output=True, text=True, timeout=300, check=False
    )


def test_check_script_lints(tmp_path):
    script = tmp_path / "s.md"
    script.write_text(
        "### Segment 1 (0:00 – 0:12): Title\n"
        "- **Environment & Lighting:** a desk at night, close-up.\n"
        "- **Avatar (Wardrobe & Physicality):** grey hoodie.\n"
        "- **Visual Overlay:** None.\n"
        '- **Spoken Script:** "Short line."\n'
        "- **Vocal Direction:** flat and dry.\n",
        encoding="utf-8",
    )
    done = run(str(SCRIPTS / "check_script.py"), str(script))
    assert done.returncode == 0, done.stdout + done.stderr


@needs_ffmpeg
def test_cut_and_assemble_run(tmp_path):
    subprocess.run(
        [
            *("ffmpeg", "-nostdin", "-y", "-v", "error"),
            *("-f", "lavfi", "-i", "testsrc2=s=72x128:r=24:d=2"),
            *("-f", "lavfi", "-i", "sine=frequency=300:sample_rate=48000:duration=2"),
            *("-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest"),
            str(tmp_path / "a.mp4"),
        ],
        check=True,
        timeout=120,
    )
    spec = tmp_path / "cut.json"
    clips = [
        {"name": "a", "src": "a.mp4", "in": 0, "out": 1},
        {"name": "b", "src": "a.mp4", "in": 0, "out": 2, "moves": [{"t": 0}, {"t": 1, "zoom": 2}]},
    ]
    spec.write_text(json.dumps({"fps": 24, "size": [72, 128], "clips": clips}))
    done = run(str(SCRIPTS / "cut.py"), str(spec), str(tmp_path / "cut.mkv"), "--dry-run")
    assert done.returncode == 0, done.stderr
    assert "a | b: tail" in done.stdout and "zoompan" in done.stdout
    done = run(
        str(SCRIPTS / "assemble.py"),
        *("--video", str(tmp_path / "a.mp4"), "--out", str(tmp_path / "final.mp4")),
        "--dry-run",
    )
    assert done.returncode == 0, done.stderr


@needs_ffmpeg
def test_studio_upload_writes_a_step(tmp_path):
    source = "color=c=black:s=72x128:d=1"
    cmd = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", source, "-c:v", "mpeg4"]
    subprocess.run([*cmd, str(tmp_path / "final.mp4")], check=True, timeout=60)
    channel = {"id": "UC" + "b" * 22, "handle": "@someone", "account": "a@example.com"}
    spec = {"channel": channel, "file": "final.mp4", "title": "T", "description": "D"}
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / "skill-context.md").write_text(
        "## vids\nyoutube_channel_id: UC" + "b" * 22 + "\nyoutube_handle: '@someone'\n"
        "google_account: a@example.com\n"
    )
    (tmp_path / "upload.json").write_text(json.dumps(spec))
    done = run(str(SCRIPTS / "studio_upload.py"), str(tmp_path / "upload.json"), "upload")
    assert done.returncode == 0, done.stderr
    assert (tmp_path / "upload.upload.js").is_file()
