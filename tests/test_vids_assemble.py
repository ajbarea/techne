"""graphe:vids `assemble.py`: overlays and a song over a Vids export, every input bounded.

The end-to-end cases run real ffmpeg on generated media; a machine without ffmpeg declares so
with TECHNE_NO_FFMPEG=1, and the suite fails rather than skipping them unseen.
"""

from __future__ import annotations

import importlib.util
import json
import os
import pathlib
import shutil
import subprocess
import sys

import pytest
from PIL import Image  # ty: ignore[import-not-found]

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "plugins" / "graphe" / "skills" / "vids" / "scripts" / "assemble.py"
_spec = importlib.util.spec_from_file_location("vids_assemble", SCRIPT)
assert _spec and _spec.loader
asm = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = asm
_spec.loader.exec_module(asm)

HAVE_FFMPEG = all(shutil.which(t) for t in ("ffmpeg", "ffprobe"))
NO_FFMPEG = os.environ.get("TECHNE_NO_FFMPEG") == "1"
needs_ffmpeg = pytest.mark.skipif(not HAVE_FFMPEG and NO_FFMPEG, reason="no ffmpeg (declared)")


def test_ffmpeg_is_present_or_declared_absent():
    assert HAVE_FFMPEG or NO_FFMPEG, "install ffmpeg or set TECHNE_NO_FFMPEG=1"


def layer(path="band", start=1.0, end=3.0, still=False) -> asm.Layer:
    return asm.Layer(pathlib.Path(path), start, end, 0, 0, still)


def cmd(*layers: asm.Layer, music: str | None = "song.wav") -> list[str]:
    return asm.build(
        pathlib.Path("cut.mp4"),
        pathlib.Path("out.mp4"),
        10.0,
        list(layers),
        24.0,
        pathlib.Path(music) if music else None,
        -20.0,
        2.0,
        3.5,
    )


# ---------- the bound on every input (the 12-07 unbounded render) ----------
def test_a_looped_still_gets_an_input_duration():
    argv = cmd(layer("note.png", 2.0, 5.5, still=True))
    i = argv.index("-loop")
    assert argv[i : i + 6] == ["-loop", "1", "-t", "3.500", "-i", "note.png"]


def test_the_output_keeps_the_source_frame_rate_and_bands_keep_theirs():
    argv = cmd(layer())
    assert "-r" not in argv
    i = argv.index("-framerate")
    assert argv[i + 1] == "24"


def test_the_output_stops_at_the_video_length():
    argv = cmd(layer())
    assert argv[-3:] == ["-t", "10.000", "out.mp4"]


def test_unbounded_inputs_finds_a_still_without_a_duration():
    bad = ["ffmpeg", "-i", "cut.mp4", "-loop", "1", "-i", "a.png", "-t", "4", "out.mp4"]
    assert asm.unbounded_inputs(bad) == ["a.png"]


def test_unbounded_inputs_finds_an_output_without_a_duration():
    assert asm.unbounded_inputs(["ffmpeg", "-i", "cut.mp4", "out.mp4"]) == ["output"]


def test_build_refuses_a_command_it_cannot_bound(monkeypatch):
    monkeypatch.setattr(asm, "unbounded_inputs", lambda argv: ["a.png"])
    with pytest.raises(ValueError, match="unbounded inputs"):
        cmd(layer())


def test_every_overlay_passes_the_video_through_when_its_input_ends():
    argv = cmd(layer(), layer("note.png", still=True))
    graph = argv[argv.index("-filter_complex") + 1]
    assert graph.count("overlay=") == 2 and graph.count("eof_action=pass") == 2


# ---------- the mix ----------
def test_the_song_is_mixed_without_halving_the_dialogue():
    argv = cmd(layer())
    graph = argv[argv.index("-filter_complex") + 1]
    assert "amix=inputs=2:duration=first:normalize=0" in graph
    assert "volume=-20.00dB" in graph and "volume=3.50dB,alimiter" in graph


def test_without_a_song_the_dialogue_is_only_levelled():
    argv = cmd(layer(), music=None)
    graph = argv[argv.index("-filter_complex") + 1]
    assert "amix" not in graph and "[dlg]volume=3.50dB" in graph


def test_parse_loudnorm_reads_the_last_json_block():
    stderr = (
        'noise {"a": 1}\n[Parsed_loudnorm_0]\n{\n "input_i" : "-17.70",\n "input_tp" : "0.3"\n}\n'
    )
    assert asm.parse_loudnorm(stderr) == -17.7


@pytest.mark.parametrize("stderr", ['{"input_i": "-inf"}', '{"input_i": "-80"}'])
def test_parse_loudnorm_reads_silence_as_none(stderr):
    assert asm.parse_loudnorm(stderr) is None


def test_parse_loudnorm_refuses_no_reading():
    with pytest.raises(ValueError):
        asm.parse_loudnorm("no json here")


def test_with_no_audio_stream_the_song_is_the_whole_soundtrack():
    argv = asm.build(
        pathlib.Path("cut.mp4"), pathlib.Path("o.mp4"), 5.0, [], 24.0, pathlib.Path("s.wav"),
        -3.0, 2.0, 0.0, dialogue=False,
    )  # fmt: skip
    graph = argv[argv.index("-filter_complex") + 1]
    assert "[0:a]" not in graph and "afade" in graph and "[mix]volume" in graph


def test_with_no_audio_and_no_song_the_output_has_no_audio():
    argv = asm.build(pathlib.Path("cut.mp4"), pathlib.Path("o.mp4"), 5.0, [], 24.0, dialogue=False)
    assert "[aout]" not in argv and argv.count("-map") == 1


# ---------- arguments ----------
def test_band_and_image_arguments(tmp_path):
    band = tmp_path / "s1"
    band.mkdir()
    for i in range(48):
        (band / f"{i:04d}.png").write_bytes(b"")
    got = asm.parse_band(f"{band}@10.2,0,40", 24)
    assert (got.start, got.end, got.x, got.y, got.still) == (10.2, 12.2, 0, 40, False)
    still = tmp_path / "n.png"
    still.write_bytes(b"")
    got = asm.parse_image(f"{still}@1-4.5")
    assert (got.start, got.end, got.still) == (1.0, 4.5, True)


@pytest.mark.parametrize("names", [[], ["0001.png"], ["0000.png", "0002.png"]])
def test_a_band_with_missing_frames_is_refused(tmp_path, names):
    for n in names:
        (tmp_path / n).write_bytes(b"")
    with pytest.raises(ValueError):
        asm.band_frames(tmp_path)


@pytest.mark.parametrize("arg", ["x.png", "x.png@3-1", "x.png@a-b"])
def test_bad_image_arguments_are_refused(tmp_path, arg):
    (tmp_path / "x.png").write_bytes(b"")
    with pytest.raises(ValueError):
        asm.parse_image(str(tmp_path / arg))


@pytest.mark.parametrize("target", ["cut.mp4", "song.wav", "note.png", "band/0003.png"])
def test_out_may_not_overwrite_any_input(tmp_path, capsys, target):
    for name in ("cut.mp4", "song.wav", "note.png"):
        (tmp_path / name).write_bytes(b"")
    (tmp_path / "band").mkdir()
    for i in range(4):
        (tmp_path / "band" / f"{i:04d}.png").write_bytes(b"")
    argv = ["--video", str(tmp_path / "cut.mp4"), "--out", str(tmp_path / target)]
    argv += ["--music", str(tmp_path / "song.wav"), "--image", f"{tmp_path / 'note.png'}@0-1"]
    argv += ["--band", f"{tmp_path / 'band'}@0", "--dry-run"]
    assert asm.main(argv) == 2
    assert "must not overwrite" in capsys.readouterr().err


# ---------- end to end with real ffmpeg ----------
def ffmpeg(*args: str) -> None:
    subprocess.run(["ffmpeg", "-nostdin", "-y", "-v", "error", *args], check=True, timeout=120)


@pytest.fixture
def media(tmp_path):
    video = tmp_path / "cut.mp4"
    ffmpeg(
        "-f", "lavfi", "-i", "color=c=0x202020:s=108x192:r=24:d=2",
        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=2",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(video),
    )  # fmt: skip
    song = tmp_path / "song.wav"
    ffmpeg("-f", "lavfi", "-i", "sine=frequency=220:sample_rate=48000:duration=5", str(song))
    band = tmp_path / "band"
    band.mkdir()
    for i in range(12):  # half a second of a white square
        img = Image.new("RGBA", (108, 60), (0, 0, 0, 0))
        img.paste((255, 255, 255, 255), (30, 10, 70, 50))
        img.save(band / f"{i:04d}.png")
    still = tmp_path / "note.png"
    Image.new("RGBA", (40, 40), (255, 214, 64, 255)).save(still)
    return video, song, band, still


def probe(path: pathlib.Path) -> dict:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type",
         "-of", "json", str(path)],
        capture_output=True, text=True, check=True, timeout=60,
    ).stdout  # fmt: skip
    return json.loads(out)


@needs_ffmpeg
def test_end_to_end_the_render_ends_at_the_video_length(media, tmp_path, capsys):
    video, song, band, still = media
    out = tmp_path / "final.mp4"
    argv = ["--video", str(video), "--out", str(out), "--band", f"{band}@0.5,0,20"]
    argv += ["--image", f"{still}@0-60,10,120", "--music", str(song)]
    assert asm.main(argv) == 0
    info = probe(out)
    assert abs(float(info["format"]["duration"]) - 2.0) < 0.15
    assert sorted(s["codec_type"] for s in info["streams"]) == ["audio", "video"]
    assert "song" in capsys.readouterr().out
    frame = tmp_path / "f.png"
    ffmpeg("-ss", "0.75", "-i", str(out), "-frames:v", "1", str(frame))
    assert Image.open(frame).convert("L").getpixel((50, 50)) > 200  # the band's square is on


@needs_ffmpeg
@pytest.mark.parametrize("audio", ["silent", "none"])
def test_end_to_end_a_song_under_a_video_with_no_dialogue(media, tmp_path, capsys, audio):
    """An idle loop or a silent clip plus a song: the song is set to --lufs on its own."""
    _, song, *_ = media
    video = tmp_path / f"{audio}.mp4"
    args = ["-f", "lavfi", "-i", "color=c=0x101010:s=108x192:r=24:d=2"]
    if audio == "silent":
        args += ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono", "-c:a", "aac"]
    ffmpeg(*args, "-t", "2", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(video))
    out = tmp_path / "f.mp4"
    assert asm.main(["--video", str(video), "--out", str(out), "--music", str(song)]) == 0
    assert "no dialogue" in capsys.readouterr().out
    assert sorted(s["codec_type"] for s in probe(out)["streams"]) == ["audio", "video"]


@needs_ffmpeg
def test_end_to_end_a_bad_video_says_why(tmp_path, capsys):
    bad = tmp_path / "bad.mp4"
    bad.write_bytes(b"not a video at all")
    assert asm.main(["--video", str(bad), "--out", str(tmp_path / "o.mp4")]) == 2
    assert "ffprobe cannot read it:" in capsys.readouterr().err


def test_out_may_not_be_a_hard_link_to_an_input(tmp_path, capsys):
    video = tmp_path / "cut.mp4"
    video.write_bytes(b"")
    link = tmp_path / "other-name.mp4"
    link.hardlink_to(video)
    assert asm.main(["--video", str(video), "--out", str(link), "--dry-run"]) == 2
    assert "must not overwrite" in capsys.readouterr().err


@needs_ffmpeg
def test_end_to_end_dry_run_prints_without_running(media, tmp_path, capsys):
    video, *_ = media
    out = tmp_path / "final.mp4"
    assert asm.main(["--video", str(video), "--out", str(out), "--dry-run"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].startswith("dialogue ") and lines[-1].startswith("ffmpeg ")
    assert not out.exists()


@needs_ffmpeg
def test_end_to_end_no_loudnorm_still_sets_the_song_under_the_dialogue(media, tmp_path, capsys):
    video, song, *_ = media
    argv = ["--video", str(video), "--out", str(tmp_path / "f.mp4"), "--music", str(song)]
    assert asm.main([*argv, "--no-loudnorm", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "LU under it" in out and "gain" not in out.splitlines()[0]
    command = out.splitlines()[-1]
    assert "volume=0.00dB,afade" not in command  # the song was measured and turned down
    assert "alimiter" not in command


@pytest.mark.parametrize("fps", ["0", "-24"])
def test_a_band_fps_of_zero_or_less_is_a_usage_error(tmp_path, capsys, fps):
    video = tmp_path / "cut.mp4"
    video.write_bytes(b"")
    argv = ["--video", str(video), "--out", str(tmp_path / "o.mp4"), "--band-fps", fps]
    assert asm.main(argv) == 2
    assert "--band-fps must be above 0" in capsys.readouterr().err


@pytest.mark.parametrize("fmt", [{"duration": "N/A"}, {}, {"duration": "0"}])
def test_a_video_of_unknown_length_is_refused_by_name(monkeypatch, fmt):
    monkeypatch.setattr(asm, "ffprobe", lambda *a: {"format": fmt})
    with pytest.raises(ValueError, match=r"cut\.mkv: ffprobe gives no length"):
        asm.probe_duration(pathlib.Path("cut.mkv"))


def test_the_song_is_measured_alone_unpadded_and_the_dialogue_padded():
    song = asm.measure_cmd(pathlib.Path("song.wav"), 5.0, pad=False)
    voice = asm.measure_cmd(pathlib.Path("cut.mkv"), 5.0)
    assert "first_pts" not in " ".join(song) and "[0:a]loudnorm" in " ".join(song)
    assert "[dlg]loudnorm" in " ".join(voice) and "first_pts=0" in " ".join(voice)


def test_a_missing_ffprobe_is_a_clean_refusal(tmp_path, monkeypatch, capsys):
    video = tmp_path / "cut.mkv"
    video.write_bytes(b"")
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    assert asm.main(["--video", str(video), "--out", str(tmp_path / "o.mp4")]) == 2
    assert "ffprobe" in capsys.readouterr().err


def test_an_ffmpeg_without_alimiter_latency_gets_the_limiter_without_it():
    """alimiter's latency option arrived in FFmpeg 5.1; Ubuntu 22.04's 4.4 refuses it (#537)."""
    old = asm.build(pathlib.Path("cut.mkv"), pathlib.Path("o.mp4"), 5.0, [], 24.0, latency=False)
    graph = old[old.index("-filter_complex") + 1]
    assert "alimiter=limit=0.794:level=false[aout]" in graph and "latency" not in graph


def test_this_ffmpeg_is_asked_whether_its_limiter_compensates(monkeypatch):
    help_text = {"yes": "  latency           <boolean>    ..AF....... compensate delay", "no": ""}
    for answer, want in (("yes", True), ("no", False)):
        done = subprocess.CompletedProcess([], 0, stdout=help_text[answer], stderr="")
        monkeypatch.setattr(asm.subprocess, "run", lambda *a, _d=done, **k: _d)
        assert asm.limiter_compensates() is want


def band_dir(tmp_path, frames: int, meta: dict | None) -> pathlib.Path:
    band = tmp_path / "s1"
    band.mkdir()
    for i in range(frames):
        (band / f"{i:04d}.png").write_bytes(b"")
    if meta is not None:
        (band / "band.json").write_text(json.dumps(meta))
    return band


def test_a_band_takes_its_fps_and_corner_from_band_json(tmp_path):
    band = band_dir(tmp_path, 60, {"fps": 30, "x": 0, "y": 440, "frames": 60})
    got = asm.parse_band(f"{band}@1", None)
    assert (got.end, got.x, got.y, got.fps) == (3.0, 0, 440, 30.0)
    assert asm.parse_band(f"{band}@1,10,20", None).y == 20  # an explicit corner wins
    argv = asm.build(pathlib.Path("v.mkv"), pathlib.Path("o.mp4"), 5.0, [got], 24.0)
    assert (
        argv[argv.index(str(band / "%04d.png")) - 5 : argv.index(str(band / "%04d.png"))][1] == "30"
    )


def test_a_band_fps_flag_that_disagrees_with_band_json_is_refused(tmp_path):
    band = band_dir(tmp_path, 24, {"fps": 30, "x": 0, "y": 0})
    with pytest.raises(ValueError, match=r"band\.json says 30 fps, --band-fps says 24"):
        asm.parse_band(f"{band}@0", 24.0)


@pytest.mark.parametrize(
    "meta", [{"fps": "x", "x": 0, "y": 0}, {"fps": 24}, {"fps": 0, "x": 0, "y": 0}]
)
def test_an_unreadable_band_json_is_refused(tmp_path, meta):
    with pytest.raises(ValueError, match=r"band\.json"):
        asm.parse_band(f"{band_dir(tmp_path, 24, meta)}@0", None)


def test_a_band_without_band_json_keeps_the_old_defaults(tmp_path):
    got = asm.parse_band(f"{band_dir(tmp_path, 48, None)}@0", None)
    assert (got.end, got.x, got.y, got.fps) == (2.0, 0, 0, 24.0)


@pytest.mark.parametrize("flags", [["--no-loudnorm"], []])
def test_ffmpeg_is_asked_about_the_limiter_only_when_one_runs(tmp_path, monkeypatch, capsys, flags):
    """A video with no audio and no song has no limiter: no probe, no 5 ms warning."""
    video = tmp_path / "quiet.mp4"
    video.write_bytes(b"")
    monkeypatch.setattr(asm, "probe_duration", lambda v: 2.0)
    monkeypatch.setattr(asm, "has_audio", lambda v: False)
    monkeypatch.setattr(asm, "limiter_compensates", lambda: pytest.fail("asked ffmpeg"))
    argv = ["--video", str(video), "--out", str(tmp_path / "o.mp4"), "--dry-run", *flags]
    assert asm.main(argv) == 0
    assert "5 ms" not in capsys.readouterr().out
