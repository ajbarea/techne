"""graphe:vids `cut.py`: join takes into one cut, reframe them, and report the silence at each cut.

The golden numbers are Video 09's (2026-12-07): the v2 cut joined S2 and S3 across 1.81 s of
silence, 1.04 s of it a still face before S3's first word, and the v3 recut that fixed it.
The end-to-end cases run real ffmpeg on generated media, as in test_vids_assemble.py.
"""

from __future__ import annotations

import importlib.util
import io
import itertools
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "plugins" / "graphe" / "skills" / "vids" / "scripts" / "cut.py"
_spec = importlib.util.spec_from_file_location("vids_cut", SCRIPT)
assert _spec and _spec.loader
cut = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = cut
_spec.loader.exec_module(cut)

HAVE_FFMPEG = all(shutil.which(t) for t in ("ffmpeg", "ffprobe"))
NO_FFMPEG = os.environ.get("TECHNE_NO_FFMPEG") == "1"
needs_ffmpeg = pytest.mark.skipif(not HAVE_FFMPEG and NO_FFMPEG, reason="no ffmpeg (declared)")
TAKE = (720, 1280)
PROBE = (*TAKE, True, 60.0)


def evaluate(expr: str, n: int) -> float:
    """An ffmpeg expression from eased(), evaluated in Python at frame N."""
    py = expr.replace("if(", "_if(").replace("lt(", "_lt(").replace("clip(", "_clip(")
    env = {
        "_if": lambda c, a, b: a if c else b,
        "_lt": lambda a, b: a < b,
        "_clip": lambda v, lo, hi: min(max(v, lo), hi),
        "in": n,
    }
    return eval(py.replace("in", "in_"), {}, {**env, "in_": n})


def spec_file(tmp_path, clips: list[dict], **top) -> pathlib.Path:
    for c in clips:
        (tmp_path / c["src"]).touch()
    path = tmp_path / "cut.json"
    path.write_text(json.dumps({"fps": 24, "size": [1080, 1920], **top, "clips": clips}))
    return path


def load(tmp_path, clips, **top):
    return cut.load(spec_file(tmp_path, clips, **top), prober=lambda _: PROBE)


# ---------- the spec ----------
def test_times_snap_to_whole_frames(tmp_path):
    _, [c] = load(tmp_path, [{"src": "a.mp4", "in": 0.8333, "out": 11.25}])
    assert (c.first, c.end) == (20, 270)
    assert c.duration == pytest.approx(250 / 24)


@pytest.mark.parametrize(
    "clip, message",
    [
        ({"src": "a.mp4", "in": 2, "out": 2}, "must come after"),
        ({"src": "a.mp4", "in": 3, "out": 1}, "must come after"),
        ({"src": "a.mp4", "in": 0}, "no 'out'"),
        ({"src": "a.mp4", "in": 0, "out": 1, "zoom": 0.9}, "must run from 1 to 10"),
        ({"src": "a.mp4", "in": 0, "out": 1, "zoom": 11}, "must run from 1 to 10"),
        ({"src": "a.mp4", "in": 0, "out": 1, "zoom": 1.1, "at": [100, 0]}, "leaves the 720x1280"),
        ({"src": "a.mp4", "in": 0, "out": 1, "zoom": 1.1, "at": [-1, 0]}, "leaves the 720x1280"),
    ],
)
def test_a_bad_clip_is_refused_by_name(tmp_path, clip, message):
    with pytest.raises(ValueError, match=message):
        load(tmp_path, [{"name": "s3", **clip}])


def test_a_missing_take_is_refused(tmp_path):
    path = tmp_path / "cut.json"
    path.write_text(json.dumps({"clips": [{"src": "gone.mp4", "in": 0, "out": 1}]}))
    with pytest.raises(ValueError, match="not a file"):
        cut.load(path, prober=lambda _: PROBE)


def test_an_odd_output_size_is_refused(tmp_path):
    with pytest.raises(ValueError, match="even"):
        load(tmp_path, [{"src": "a.mp4", "in": 0, "out": 1}], size=[1081, 1920])


def test_a_zoom_crops_to_its_share_of_the_take(tmp_path):
    _, [c] = load(tmp_path, [{"src": "a.mp4", "in": 0, "out": 1, "zoom": 1.044, "at": [29, 17]}])
    assert c.crop == (690, 1226, 29, 17)


def test_a_zoom_with_no_corner_is_centred(tmp_path):
    _, [c] = load(tmp_path, [{"src": "a.mp4", "in": 0, "out": 1, "zoom": 2}])
    assert c.crop == (360, 640, 180, 320)


def test_no_zoom_means_no_crop(tmp_path):
    _, [c] = load(tmp_path, [{"src": "a.mp4", "in": 0, "out": 1}])
    assert c.crop is None and c.moves is None


# ---------- moves: a reframe that eases ----------
V09_S3 = {
    "src": "s3.mp4",
    "in": 0.8333,
    "out": 11.25,
    "moves": [{"t": 8.6, "zoom": 1.044, "at": [29, 17]}, {"t": 10.2, "zoom": 1}],
}


def test_moves_become_keys_in_clip_frames(tmp_path):
    _, [c] = load(tmp_path, [V09_S3])
    assert [(n, z) for n, z, _, _ in c.moves] == [(186, 1.044), (225, 1.0)]
    assert c.moves[1][2:] == (0.0, 0.0)  # zoom 1 with no corner: the whole take


def test_the_ease_holds_before_and_after_and_moves_smoothly_between():
    expr = cut.eased([(10, 1.044), (50, 1.0)])
    assert evaluate(expr, 0) == pytest.approx(1.044)
    assert evaluate(expr, 10) == pytest.approx(1.044)
    assert evaluate(expr, 30) == pytest.approx(1.022)  # halfway
    assert evaluate(expr, 50) == pytest.approx(1.0)
    assert evaluate(expr, 99) == pytest.approx(1.0)
    values = [evaluate(expr, n) for n in range(10, 51)]
    assert all(a >= b for a, b in itertools.pairwise(values))
    # smoothstep starts and ends at rest: the first and last steps are the smallest
    steps = [a - b for a, b in itertools.pairwise(values)]
    assert steps[0] < steps[len(steps) // 2] and steps[-1] < steps[len(steps) // 2]


def test_three_keys_chain():
    expr = cut.eased([(0, 1.0), (10, 1.2), (20, 1.1)])
    assert [round(evaluate(expr, n), 3) for n in (0, 10, 20, 30)] == [1.0, 1.2, 1.1, 1.1]


@pytest.mark.parametrize(
    "moves, message",
    [
        ([{"t": 8.6, "zoom": 1.044}], "two keys"),
        ([{"t": 9, "zoom": 1.1}, {"t": 8.6, "zoom": 1}], "rise"),
        ([{"t": 0.2, "zoom": 1.1}, {"t": 9, "zoom": 1}], "inside the clip"),
        ([{"t": 8.6, "zoom": 1.1, "at": [80, 0]}, {"t": 9, "zoom": 1}], "outside the 720x1280"),
        ([{"zoom": 1.1}, {"t": 9, "zoom": 1}], "no 't'"),
    ],
)
def test_bad_moves_are_refused(tmp_path, moves, message):
    with pytest.raises(ValueError, match=message):
        load(tmp_path, [{**V09_S3, "moves": moves}])


def test_moves_and_a_fixed_zoom_are_not_mixed(tmp_path):
    with pytest.raises(ValueError, match="not both"):
        load(tmp_path, [{**V09_S3, "zoom": 1.1}])


def test_a_moving_clip_renders_through_zoompan_on_an_upscale(tmp_path):
    meta, clips = load(tmp_path, [V09_S3, {"src": "s4.mp4", "in": 1.0417, "out": 11.2083}])
    graph = cut.build(clips, meta, tmp_path / "out.mkv")
    graph = graph[graph.index("-filter_complex") + 1]
    assert "scale=3240:5760:flags=lanczos,zoompan=" in graph
    assert ":d=1:s=1080x1920:fps=24" in graph
    assert (
        "[1:v]fps=24:start_time=0,trim=start=1.041667:end=11.208333,setpts=PTS-STARTPTS,scale=1080:1920"
        in graph
    )


def test_a_take_of_another_shape_is_refused(tmp_path):
    for c in ("a.mp4",):
        (tmp_path / c).touch()
    path = spec_file(tmp_path, [{"src": "a.mp4", "in": 0, "out": 1}])
    with pytest.raises(ValueError, match="stretched"):
        cut.load(path, prober=lambda _: (1920, 1080, True, 60.0))


def test_an_out_past_the_takes_end_is_refused(tmp_path):
    path = spec_file(tmp_path, [{"name": "s3", "src": "a.mp4", "in": 0, "out": 5}])
    with pytest.raises(ValueError, match="past the take's end"):
        cut.load(path, prober=lambda _: (*TAKE, True, 3.0))


def test_an_out_on_the_takes_last_frame_is_kept(tmp_path):
    path = spec_file(tmp_path, [{"src": "a.mp4", "in": 0, "out": 12.032}])
    _, [c] = cut.load(path, prober=lambda _: (*TAKE, True, 12.032))
    assert c.end == 289


def test_a_still_face_is_flagged_after_a_take_with_no_speech():
    a = cut.Clip("broll", pathlib.Path("a"), 0, 48, 24.0, None)
    b = cut.Clip("s2", pathlib.Path("b"), 0, 48, 24.0, None)
    lines = cut.report([a, b], cut.joins([a, b], [None, (0.9, 1.8)]), 0.3, 0.6)
    assert "no speech on one side" in lines[-1] and "still face" in lines[-1]


def test_a_take_with_no_audio_gets_silence_of_its_length(tmp_path):
    path = spec_file(tmp_path, [{"src": "a.mp4", "in": 0, "out": 2}])
    meta, clips = cut.load(path, prober=lambda _: (*TAKE, False, 60.0))
    graph = cut.build(clips, meta, tmp_path / "out.mkv")
    graph = graph[graph.index("-filter_complex") + 1]
    assert "anullsrc=r=48000:cl=stereo,atrim=duration=2.000000" in graph
    assert "[0:a]" not in graph


# ---------- the silence at each cut ----------
def levels(*spans: tuple[float, float], length: float = 3.0) -> list[float]:
    """An envelope at -60 dBFS with speech (-15) over each (start, end) span."""
    out = [-60.0] * round(length / cut.STEP)
    for a, b in spans:
        for i in range(round(a / cut.STEP), round(b / cut.STEP)):
            out[i] = -15.0
    return out


def test_a_click_is_not_speech():
    env = levels((1.0, 2.0))
    env[250:253] = [-20.0] * 3  # 30 ms
    assert cut.speech_span(env, -45) == pytest.approx((1.0, 2.0))


def test_silence_has_no_speech_span():
    assert cut.speech_span(levels(), -45) is None


def test_v2s_cut_two_is_flagged_and_v3s_is_not():
    # S2 ends speaking 0.77 s before its out; S3 starts speaking 1.04 s after its in
    s2 = cut.Clip("s2", pathlib.Path("s2"), 0, 235, 24.0, None)
    s3 = cut.Clip("s3", pathlib.Path("s3"), 0, 274, 24.0, None)
    v2 = cut.joins([s2, s3], [(0.1, 235 / 24 - 0.77), (1.04, 9.0)])
    [line] = [x for x in cut.report([s2, s3], v2, 0.3, 1.0) if "|" in x]
    assert "gap 1.81 s" in line and "still face" in line and "dead air" in line
    v3 = cut.joins([s2, s3], [(0.1, 235 / 24 - 0.23), (0.21, 9.0)])
    [line] = [x for x in cut.report([s2, s3], v3, 0.3, 1.0) if "|" in x]
    assert "gap 0.44 s" in line and "CHECK" not in line


def test_the_report_gives_each_scenes_start_and_length():
    a = cut.Clip("s1", pathlib.Path("a"), 0, 228, 24.0, None)
    b = cut.Clip("s2", pathlib.Path("b"), 0, 222, 24.0, None)
    lines = cut.report([a, b], [], 0.3, 1.0)
    assert lines[0].startswith("s1: starts 0.000 s, lasts 9.500 s")
    assert lines[1].startswith("s2: starts 9.500 s, lasts 9.250 s")
    assert lines[2] == "cut: 18.750 s"


# ---------- word starts moved out of silence (transcript_gate --words-out) ----------
def test_a_start_whisper_stretched_into_silence_moves_to_the_speech():
    env = levels((0.5, 0.9), (1.6, 2.4))
    words = [
        {"word": "Then", "start": 1.0, "end": 1.9},  # stretched back over the pause
        {"word": "a", "start": 2.0, "end": 2.2},
    ]
    out = cut.snap_starts(words, env, -45)
    assert out[0]["start"] == pytest.approx(1.6)
    assert out[1] == words[1]


def test_a_start_inside_speech_stays():
    words = [{"word": "So", "start": 0.6, "end": 0.8}]
    assert cut.snap_starts(words, levels((0.5, 0.9)), -45) == words


def test_a_word_that_starts_in_speech_and_spans_a_pause_stays():
    # Video 09's 'and' (0.66 s) is said, then held over a breath; its start is right
    words = [{"word": "and", "start": 0.6, "end": 1.9}]
    assert cut.snap_starts(words, levels((0.5, 0.9), (1.6, 2.4)), -45) == words


def test_a_word_with_no_speech_inside_it_stays():
    # whisper's 'The' lands in a pause before the speech it names; moving it is guesswork
    words = [{"word": "The", "start": 1.0, "end": 1.4}]
    assert cut.snap_starts(words, levels((2.0, 2.5)), -45) == words


def test_under_music_nothing_moves():
    words = [{"word": "Then", "start": 1.0, "end": 1.9}]
    assert cut.snap_starts(words, [-30.0] * 300, -45) == words


# ---------- end to end with real ffmpeg ----------
def ffmpeg(*args: str) -> None:
    subprocess.run(["ffmpeg", "-nostdin", "-y", "-v", "error", *args], check=True, timeout=120)


def take(path: pathlib.Path, speech: tuple[float, float], length: float = 3.0) -> None:
    """A 72x128 take with a tone from SPEECH[0] to SPEECH[1] s and silence around it."""
    a, b = speech
    ffmpeg(
        *("-f", "lavfi", "-i", f"testsrc2=s=72x128:r=24:d={length}"),
        *("-f", "lavfi", "-i", f"sine=frequency=300:sample_rate=48000:duration={length}"),
        *("-af", f"volume=enable='not(between(t,{a},{b}))':volume=0"),
        *("-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(path)),
    )


@needs_ffmpeg
def test_end_to_end_cut_has_the_right_length_and_reports_the_gap(tmp_path, capsys):
    take(tmp_path / "a.mp4", (0.2, 1.5))
    take(tmp_path / "b.mp4", (1.2, 2.5))
    spec = tmp_path / "cut.json"
    spec.write_text(
        json.dumps(
            {
                "fps": 24,
                "size": [72, 128],
                "clips": [
                    {"name": "a", "src": "a.mp4", "in": 0, "out": 2.0},
                    {
                        "name": "b",
                        "src": "b.mp4",
                        "in": 0.5,
                        "out": 3.0,
                        "moves": [{"t": 1.0, "zoom": 1.5}, {"t": 2.0, "zoom": 1}],
                    },
                ],
            }
        )
    )
    out = tmp_path / "cut.mkv"
    assert cut.main([str(spec), str(out)]) == 0
    printed = capsys.readouterr().out
    gap = re.search(r"a \| b: tail ([\d.]+) s \+ lead ([\d.]+) s", printed)
    assert gap and float(gap[1]) == pytest.approx(0.5, abs=0.05)
    assert float(gap[2]) == pytest.approx(0.7, abs=0.05)
    assert "still face" in printed
    frames = subprocess.run(
        [
            *("ffprobe", "-v", "error", "-count_frames", "-select_streams", "v"),
            *("-show_entries", "stream=nb_read_frames,width,height", "-of", "json", str(out)),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    stream = json.loads(frames.stdout)["streams"][0]
    assert int(stream["nb_read_frames"]) == 48 + 60
    assert (stream["width"], stream["height"]) == (72, 128)


def test_the_output_never_overwrites_a_take(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(cut, "probe", lambda _: PROBE)
    spec = spec_file(tmp_path, [{"src": "a.mp4", "in": 0, "out": 1}])
    assert cut.main([str(spec), str(tmp_path / "a.mp4")]) == 2
    assert "must not overwrite" in capsys.readouterr().err


def test_report_or_out_is_required(tmp_path, capsys):
    spec = spec_file(tmp_path, [{"src": "a.mp4", "in": 0, "out": 1}])
    assert cut.main([str(spec)]) == 2


def render(tmp_path, clips: list[dict], name: str = "cut") -> pathlib.Path:
    spec = tmp_path / f"{name}.json"
    spec.write_text(json.dumps({"fps": 24, "size": [72, 128], "clips": clips}))
    out = tmp_path / f"{name}.mkv"
    assert cut.main([str(spec), str(out)]) == 0
    return out


def stream_info(path: pathlib.Path, kind: str) -> dict:
    done = subprocess.run(
        [
            *("ffprobe", "-v", "error", "-count_frames", "-select_streams", kind),
            *("-show_entries", "stream=nb_read_frames,duration", "-of", "json", str(path)),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(done.stdout)["streams"][0]


@needs_ffmpeg
def test_a_30_fps_take_with_moves_keeps_its_length_and_sync(tmp_path):
    """zoompan writes one frame per input frame; the take is resampled to 24 fps first."""
    ffmpeg(
        *("-f", "lavfi", "-i", "testsrc2=s=72x128:r=30:d=3"),
        *("-f", "lavfi", "-i", "sine=frequency=300:sample_rate=48000:duration=3"),
        *("-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest"),
        str(tmp_path / "t30.mp4"),
    )
    moves = [{"t": 0.5, "zoom": 1.5}, {"t": 1.5, "zoom": 1}]
    out = render(tmp_path, [{"src": "t30.mp4", "in": 0.5, "out": 2.5, "moves": moves}])
    assert int(stream_info(out, "v")["nb_read_frames"]) == 48


@needs_ffmpeg
def test_a_take_with_no_audio_is_cut_and_reported(tmp_path, capsys):
    take(tmp_path / "a.mp4", (0.2, 1.5))
    ffmpeg(
        *("-f", "lavfi", "-i", "testsrc2=s=72x128:r=24:d=3"),
        *("-c:v", "libx264", "-pix_fmt", "yuv420p", str(tmp_path / "quiet.mp4")),
    )
    out = render(
        tmp_path,
        [
            {"name": "a", "src": "a.mp4", "in": 0, "out": 2},
            {"name": "b", "src": "quiet.mp4", "in": 0, "out": 1},
        ],
    )
    assert "a | b: no speech on one side" in capsys.readouterr().out
    assert int(stream_info(out, "v")["nb_read_frames"]) == 72


def frame_png(video: pathlib.Path, n: int, dest: pathlib.Path) -> bytes:
    ffmpeg("-i", str(video), "-vf", f"select=eq(n\\,{n})", "-frames:v", "1", str(dest))
    return dest.read_bytes()


@needs_ffmpeg
def test_a_move_key_lands_on_its_own_frame(tmp_path):
    """zoompan counts its input from 0: a key at frame 1 changes frame 1, not frame 0."""
    take(tmp_path / "a.mp4", (0.2, 1.5))
    plain = render(tmp_path, [{"src": "a.mp4", "in": 0, "out": 1, "zoom": 1}], "plain")
    held = [{"t": 0, "zoom": 1}, {"t": 1 / 24, "zoom": 1}, {"t": 2 / 24, "zoom": 2}]
    moved = render(tmp_path, [{"src": "a.mp4", "in": 0, "out": 1, "moves": held}], "moved")

    def diff(n: int) -> float:
        from PIL import Image, ImageChops, ImageStat  # ty: ignore[import-not-found]

        a = Image.open(io.BytesIO(frame_png(plain, n, tmp_path / f"p{n}.png"))).convert("L")
        b = Image.open(io.BytesIO(frame_png(moved, n, tmp_path / f"m{n}.png"))).convert("L")
        return ImageStat.Stat(ImageChops.difference(a, b)).mean[0]

    assert diff(1) < 4 < diff(2)


@needs_ffmpeg
def test_a_failed_render_leaves_no_partial_output(tmp_path, monkeypatch):
    take(tmp_path / "a.mp4", (0.2, 1.5))
    spec = tmp_path / "cut.json"
    spec.write_text(
        json.dumps({"fps": 24, "size": [72, 128], "clips": [{"src": "a.mp4", "in": 0, "out": 1}]})
    )
    out = tmp_path / "cut.mkv"
    real = cut.build
    monkeypatch.setattr(
        cut, "build", lambda *a: [*real(*a)[:-1], "-f", "nonexistent-muxer", str(out)]
    )
    out.write_bytes(b"old")
    assert cut.main([str(spec), str(out)]) == 1
    assert not out.exists()


@needs_ffmpeg
def test_a_take_whose_video_starts_late_stays_in_sync(tmp_path):
    """The video is cut by time, as the audio is: a frame count would start from the late
    first frame and land 0.5 s after the audio."""
    ffmpeg(
        *("-f", "lavfi", "-i", "testsrc2=s=72x128:r=24:d=3"),
        *("-f", "lavfi", "-i", "sine=frequency=300:sample_rate=48000:duration=3.5"),
        *("-filter_complex", "[0:v]setpts=PTS+0.5/TB[v]", "-map", "[v]", "-map", "1:a"),
        *("-fps_mode", "passthrough", "-c:v", "libx264", "-pix_fmt", "yuv420p"),
        str(tmp_path / "late.mp4"),
    )
    ffmpeg(
        *("-ss", "1", "-i", str(tmp_path / "late.mp4"), "-frames:v", "1"),
        str(tmp_path / "want.png"),
    )
    out = render(tmp_path, [{"src": "late.mp4", "in": 1, "out": 2}])
    ffmpeg("-i", str(out), "-frames:v", "1", str(tmp_path / "got.png"))
    from PIL import Image, ImageChops, ImageStat  # ty: ignore[import-not-found]

    want = Image.open(tmp_path / "want.png").convert("L")
    got = Image.open(tmp_path / "got.png").convert("L")
    assert ImageStat.Stat(ImageChops.difference(want, got)).mean[0] < 4


@needs_ffmpeg
def test_the_end_check_reads_a_late_videos_own_clock(tmp_path):
    """A video that starts 0.5 s in and lasts 3 s ends at 3.5 s on the take's clock."""
    ffmpeg(
        *("-f", "lavfi", "-i", "testsrc2=s=72x128:r=24:d=3"),
        *("-f", "lavfi", "-i", "sine=frequency=300:sample_rate=48000:duration=3.5"),
        *("-filter_complex", "[0:v]setpts=PTS+0.5/TB[v]", "-map", "[v]", "-map", "1:a"),
        *("-fps_mode", "passthrough", "-c:v", "libx264", "-pix_fmt", "yuv420p"),
        str(tmp_path / "late.mp4"),
    )
    w, h, audio, length = cut.probe(tmp_path / "late.mp4")
    assert (w, h, audio) == (72, 128, True) and length == pytest.approx(3.5, abs=0.05)


@needs_ffmpeg
def test_the_end_check_counts_from_the_files_own_start(tmp_path):
    """A file whose clock starts at 2 s still holds only 3 s of video."""
    ffmpeg(
        *("-f", "lavfi", "-i", "testsrc2=s=72x128:r=24:d=3"),
        *("-output_ts_offset", "2", "-c:v", "libx264", "-pix_fmt", "yuv420p"),
        str(tmp_path / "off.mp4"),
    )
    assert cut.probe(tmp_path / "off.mp4")[3] == pytest.approx(3.0, abs=0.06)


@needs_ffmpeg
def test_a_late_video_cut_from_zero_keeps_its_offset(tmp_path):
    """Video 0.5 s late, cut from 0: the first picture is held to 0.5 s, not pulled onto 0."""
    ffmpeg(
        *("-f", "lavfi", "-i", "testsrc2=s=72x128:r=24:d=3"),
        *("-f", "lavfi", "-i", "sine=frequency=300:sample_rate=48000:duration=3.5"),
        *("-filter_complex", "[0:v]setpts=PTS+0.5/TB[v]", "-map", "[v]", "-map", "1:a"),
        *("-fps_mode", "passthrough", "-c:v", "libx264", "-pix_fmt", "yuv420p"),
        str(tmp_path / "late.mp4"),
    )
    ffmpeg(
        "-ss", "1.5", "-i", str(tmp_path / "late.mp4"), "-frames:v", "1", str(tmp_path / "want.png")
    )
    out = render(tmp_path, [{"src": "late.mp4", "in": 0, "out": 3.5}])
    ffmpeg("-ss", "1.5", "-i", str(out), "-frames:v", "1", str(tmp_path / "got.png"))
    from PIL import Image, ImageChops, ImageStat  # ty: ignore[import-not-found]

    want = Image.open(tmp_path / "want.png").convert("L")
    got = Image.open(tmp_path / "got.png").convert("L")
    assert ImageStat.Stat(ImageChops.difference(want, got)).mean[0] < 4


def late_audio_take(path: pathlib.Path) -> None:
    """A 3 s take whose audio stream starts 0.5 s late, with a tone 0.5 to 1.0 s into the audio,
    so the tone plays 1.0 to 1.5 s on the take's clock."""
    ffmpeg(
        *("-f", "lavfi", "-i", "testsrc2=s=72x128:r=24:d=3"),
        *("-f", "lavfi", "-i", "sine=frequency=300:sample_rate=48000:duration=2.5"),
        *("-filter_complex", "[1:a]volume=enable='not(between(t,0.5,1.0))':volume=0[a]"),
        *("-map", "0:v", "-map", "[a]", "-c:v", "libx264", "-pix_fmt", "yuv420p"),
        *("-c:a", "pcm_s16le", str(path.with_suffix(".tmp.mkv"))),
    )
    ffmpeg(
        *("-i", str(path.with_suffix(".tmp.mkv")), "-itsoffset", "0.5"),
        *("-i", str(path.with_suffix(".tmp.mkv")), "-map", "0:v", "-map", "1:a"),
        *("-c:v", "copy", "-c:a", "aac", str(path)),
    )


@needs_ffmpeg
def test_the_report_reads_a_late_audio_on_the_takes_clock(tmp_path):
    """The envelope pads a late first sample: speech heard from the audio's own start would
    land 0.5 s early in the lead and tail."""
    late_audio_take(tmp_path / "late.mp4")
    span = cut.speech_span(cut.envelope(tmp_path / "late.mp4", 0, 3), cut.SPEECH_DB)
    assert span and span[0] == pytest.approx(1.0, abs=0.05)
    assert span[1] == pytest.approx(1.5, abs=0.05)


@needs_ffmpeg
def test_a_late_audio_cut_from_zero_keeps_its_offset(tmp_path):
    """The audio twin of the late video: the cut's tone starts at 1.0 s, not 0.5 s."""
    late_audio_take(tmp_path / "late.mp4")
    out = render(tmp_path, [{"src": "late.mp4", "in": 0, "out": 3}])
    span = cut.speech_span(cut.envelope(out, 0, 3), cut.SPEECH_DB)
    assert span and span[0] == pytest.approx(1.0, abs=0.05)


@needs_ffmpeg
def test_a_late_audio_cut_from_inside_stays_in_sync(tmp_path):
    late_audio_take(tmp_path / "late.mp4")
    out = render(tmp_path, [{"src": "late.mp4", "in": 0.25, "out": 2.5}])
    span = cut.speech_span(cut.envelope(out, 0, 2.25), cut.SPEECH_DB)
    assert span and span[0] == pytest.approx(0.75, abs=0.05)


@pytest.mark.parametrize(
    "clip, message",
    [
        ({"src": "a.mp4", "in": 0, "out": 1, "zoom": 1.1, "at": ["a", 0]}, "at's x must be"),
        ({"src": "a.mp4", "in": 0, "out": 1, "zoom": 1.1, "at": 5}, "at must be [x, y]"),
        ({"src": "a.mp4", "in": 0, "out": 1, "zoom": 1.1, "at": [1, 2, 3]}, "at must be [x, y]"),
        ({"src": "a.mp4", "in": 0, "out": 1, "zoom": 1.1, "at": list(range(500))}, "...]"[:3]),
        ({"src": "a.mp4", "in": 0, "out": 1, "zoom": None}, "zoom must be a number"),
        ({"src": "a.mp4", "in": "x", "out": 1}, "in must be a number"),
        ({"src": "a.mp4", "in": 0, "out": True}, "out must be a number"),
        (
            {"src": "a.mp4", "in": 0, "out": 1, "moves": [{"t": 0, "at": [0, "y"]}, {"t": 1}]},
            "at's y must be",
        ),
        ({"src": "a.mp4", "in": 0, "out": 1, "moves": [{"t": "0"}, {"t": 1}]}, "t must be"),
        ({"src": "a.mp4", "in": 0, "out": 10**400}, "out must be a number"),
        ({"src": "a.mp4", "in": 0, "out": 1, "moves": 5}, "moves must be a list"),
        ({"src": "a.mp4", "in": 0, "out": 1, "moves": [3, 4]}, "each move must be an object"),
        ({"src": 7, "in": 0, "out": 1}, "src must be a file name"),
    ],
)
def test_a_value_of_the_wrong_type_is_refused_by_name(tmp_path, capsys, monkeypatch, clip, message):
    monkeypatch.setattr(cut, "probe", lambda _: PROBE)
    path = tmp_path / "cut.json"
    path.write_text(
        json.dumps({"fps": 24, "size": [1080, 1920], "clips": [{"name": "s1", **clip}]})
    )
    if isinstance(clip["src"], str):
        (tmp_path / clip["src"]).touch()
    spec = path
    assert cut.main([str(spec), "--report"]) == 2
    err = capsys.readouterr().err
    assert "s1: " in err and message in err


def test_an_out_that_is_a_folder_is_refused_before_rendering(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(cut, "probe", lambda _: PROBE)
    monkeypatch.setattr(cut, "envelope", lambda *a: pytest.fail("measured before refusing"))
    spec = spec_file(tmp_path, [{"src": "a.mp4", "in": 0, "out": 1}])
    (tmp_path / "out").mkdir()
    assert cut.main([str(spec), str(tmp_path / "out")]) == 2
    assert "is a folder" in capsys.readouterr().err


@pytest.mark.parametrize("duration", ["N/A", "abc", None])
def test_a_take_whose_length_is_unknown_skips_the_end_check(monkeypatch, duration):
    """ffprobe can print N/A for a format's duration; that is an unknown length, not a crash."""
    fmt = {} if duration is None else {"duration": duration}
    found = {"streams": [{"codec_type": "video", "width": 72, "height": 128}], "format": fmt}
    done = subprocess.CompletedProcess([], 0, stdout=json.dumps(found), stderr="")
    monkeypatch.setattr(cut.subprocess, "run", lambda *a, **k: done)
    assert cut.probe(pathlib.Path("x.mp4")) == (72, 128, False, float("inf"))


@pytest.mark.parametrize(
    "spec, message",
    [
        ([1, 2], "must be a JSON object"),
        ({"size": [1080, "a"], "clips": [{}]}, "size must be a number"),
        ({"size": 5, "clips": [{}]}, "two even numbers"),
        ({"size": [1080, 1919], "clips": [{}]}, "two even numbers"),
        ({"clips": {"a": 1}}, "no clips"),
        ({"clips": ["a.mp4"]}, "clip 1 must be an object"),
        ({"fps": 1e308, "clips": [{}]}, "fps must run from 1 to 240"),
        ({"fps": 0.001, "clips": [{}]}, "fps must run from 1 to 240"),
        ({"size": "x" * 1000, "clips": [{}]}, "..."),
        ({"size": [1080, 1919], "clips": [{}]}, "size [1080, 1919]"),
    ],
)
def test_a_spec_of_the_wrong_shape_is_refused(tmp_path, capsys, spec, message):
    path = tmp_path / "cut.json"
    path.write_text(json.dumps(spec))
    assert cut.main([str(path), "--report"]) == 2
    assert message in capsys.readouterr().err


@needs_ffmpeg
def test_assemble_mixes_a_late_audio_on_the_videos_clock(tmp_path):
    """assemble.py pads the dialogue from the video's 0, as cut.py does: unpadded, amix starts the
    mix at the dialogue's first sample and the song lands 0.5 s late."""
    late_audio_take(tmp_path / "late.mp4")
    ffmpeg(
        *("-f", "lavfi", "-i", "sine=frequency=500:sample_rate=48000:duration=3"),
        *("-af", "volume=enable='not(between(t,0.1,0.3))':volume=0", str(tmp_path / "song.wav")),
    )
    asm = cut._sibling("assemble")
    out = tmp_path / "final.mp4"
    argv = ["--video", str(tmp_path / "late.mp4"), "--out", str(out), "--no-loudnorm"]
    assert asm.main([*argv, "--music", str(tmp_path / "song.wav"), "--music-under", "0"]) == 0
    runs = cut.speech_runs(cut.envelope(out, 0, 3), cut.SPEECH_DB)
    assert [round(a * cut.STEP, 1) for a, _ in runs] == [0.1, 1.0]


@needs_ffmpeg
def test_the_gates_audio_counts_from_the_medias_zero(tmp_path):
    """transcript_gate.py's word stamps share cut.py's clock, so captions meet the words."""
    np = pytest.importorskip("numpy")
    late_audio_take(tmp_path / "late.mp4")
    audio = cut._sibling("transcript_gate").decode(tmp_path / "late.mp4")
    first = int(np.argmax(np.abs(audio) > 0.05))
    assert first / 16000 == pytest.approx(1.0, abs=0.05)


def test_a_time_too_large_for_the_frame_count_is_refused(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(cut, "probe", lambda _: PROBE)
    spec = spec_file(tmp_path, [{"src": "a.mp4", "in": 0, "out": 1e307}])
    assert cut.main([str(spec), "--report"]) == 2
    assert "too large" in capsys.readouterr().err


def test_a_zoom_too_deep_for_the_take_is_refused():
    with pytest.raises(ValueError, match="too few pixels"):  # no even crop near 7x13 keeps 9:16
        cut.crop_box((72, 128), 10, None, "s1", (72, 128))
    assert cut.crop_box((72, 128), 4.5, None, "s1", (72, 128))[:2] == (
        18,
        32,
    )  # 16x28 would stretch
    assert cut.crop_box((720, 1280), 10, None, "s1", (1080, 1920)) == (72, 128, 324, 576)


def test_a_clip_whose_name_is_not_text_is_numbered(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(cut, "probe", lambda _: PROBE)
    spec = spec_file(tmp_path, [{"name": None, "src": "a.mp4", "in": 2, "out": 1}])
    assert cut.main([str(spec), "--report"]) == 2
    assert capsys.readouterr().err.startswith("clip 1: out")


@pytest.mark.parametrize(
    "take, out, zoom",
    [
        ((1080, 1920), (1080, 1920), 7.77),
        ((1088, 1920), (1080, 1920), 2.18),
        ((720, 1280), (1080, 1920), 5.18),
        ((1280, 720), (1280, 720), 8.9),
        ((1280, 720), (1920, 1080), 9.9),
    ],
)
def test_rounding_a_crop_to_even_pixels_never_refuses_it(take, out, zoom):
    """Rounding each side to even on its own put 138x248 1.1% and 144x80 1.25% off the output's
    shape, refusing zooms 7.77 and 8.9 while accepting 10; the least-stretch even pair is kept."""
    w, h, _, _ = cut.crop_box(take, zoom, None, "s1", out)
    assert w % 2 == h % 2 == 0 and abs(w - take[0] / zoom) <= 3
    assert abs((w / h) / (out[0] / out[1]) - 1) <= cut.ASPECT_TOLERANCE
