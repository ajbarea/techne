"""Composite overlay bands and stills over a Vids export and mix in a song, every input bounded.

Usage:
  python3 assemble.py --video cut.mkv --out final.mp4 \\
      [--band DIR@START[,X,Y]] ... [--image PNG@START-END[,X,Y]] ... \\
      [--band-fps 24] [--music song.wav --music-under 24 --fade 2] [--lufs -14] [--dry-run]

--band         a folder of RGBA frames 0000.png, 0001.png ... (overlay.py output) shown from START s
--band-fps     the rate the bands were drawn at; read from overlay.py's band.json beside the frames
               when there is one (with the band's X,Y), 24 otherwise. The output keeps its own rate
--image        one still shown from START to END s
X,Y            the top-left corner in the video frame (default band.json's, else 0,0)
--music-under  how many LU the song sits under the dialogue, by measured loudness (default 24)
--lufs         the finished loudness (YouTube plays at about -14); peaks are held near -1 dBTP

A looped still never ends on its own, so ffmpeg would encode forever: every still gets an input
duration, every overlay passes the video through when its input ends, and the output stops at the
video's length. Levels come from measurement, not from a fixed dB: the dialogue and the song are
measured first, the song is set --music-under LU below the dialogue, the mix is measured, and one
linear gain plus a peak limiter brings it to --lufs. --no-loudnorm skips that last gain and the
limiter; the song still sits --music-under LU below the dialogue. --dry-run measures the levels
and prints the command without rendering. On Video 09, 18 LU under garbled one word for whisper
and 24 LU kept every word (the shipped cut sat about 27 LU under). Run transcript_gate.py on the
result: it is the check that the words survive the song.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import math
import pathlib
import re
import subprocess
import sys
from dataclasses import dataclass

BAND = re.compile(r"^(?P<path>.+?)@(?P<start>\d+(?:\.\d+)?)(?:,(?P<x>-?\d+),(?P<y>-?\d+))?$")
IMAGE = re.compile(
    r"^(?P<path>.+?)@(?P<start>\d+(?:\.\d+)?)-(?P<end>\d+(?:\.\d+)?)(?:,(?P<x>-?\d+),(?P<y>-?\d+))?$"
)
FRAME = re.compile(r"^\d{4}\.png$")
TIMEOUT = 3600
HERE = pathlib.Path(__file__).resolve().parent


def _sibling(name: str):
    spec = importlib.util.spec_from_file_location(f"vids_{name}", HERE / f"{name}.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # a dataclass looks its module up here
    spec.loader.exec_module(module)
    return module


@dataclass
class Layer:
    path: pathlib.Path
    start: float
    end: float  # for a band, start + its frame count / fps
    x: int
    y: int
    still: bool
    fps: float = 0.0  # a band's frame rate


def ffprobe(video: pathlib.Path, *args: str) -> dict:
    done = subprocess.run(
        ["ffprobe", "-v", "error", *args, "-of", "json", str(video)],
        capture_output=True,
        text=True,
        timeout=60,
    )
    if done.returncode:
        reason = (done.stderr.strip().splitlines() or ["no reason given"])[0]
        raise ValueError(f"{video}: ffprobe cannot read it: {reason}")
    return json.loads(done.stdout)


def probe_duration(video: pathlib.Path) -> float:
    """VIDEO's length in seconds; the output's -t bound, so an unknown length is refused."""
    value = ffprobe(video, "-show_entries", "format=duration").get("format", {}).get("duration")
    seconds = float(value) if CUT._is_number_text(value) else 0.0
    if seconds <= 0:
        raise ValueError(f"{video}: ffprobe gives no length ({value}); remux it with ffmpeg first")
    return seconds


def has_audio(video: pathlib.Path) -> bool:
    return bool(ffprobe(video, "-select_streams", "a", "-show_entries", "stream=index")["streams"])


def band_frames(folder: pathlib.Path) -> int:
    """How many frames the band holds; they must run 0000.png, 0001.png ... with no gap."""
    names = sorted(p.name for p in folder.iterdir() if FRAME.match(p.name))
    if not names:
        raise ValueError(f"{folder}: no 0000.png frames")
    if names[-1] != f"{len(names) - 1:04d}.png":
        raise ValueError(f"{folder}: frames do not run 0000.png to {len(names) - 1:04d}.png")
    return len(names)


def band_meta(folder: pathlib.Path) -> dict:
    """The fps and corner overlay.py wrote beside the band's frames, or {} for a band without."""
    path = folder / "band.json"
    if not path.is_file():
        return {}
    try:
        meta = json.loads(path.read_text(encoding="utf-8"))
        fps, x, y = float(meta["fps"]), int(meta["x"]), int(meta["y"])
    except (ValueError, KeyError, TypeError) as err:
        raise ValueError(f"--band {folder}: band.json is unreadable ({err})") from None
    if not 0 < fps <= 240:
        raise ValueError(f"--band {folder}: band.json gives fps {fps:g}")
    return {"fps": fps, "x": x, "y": y}


def parse_band(arg: str, fps: float | None) -> Layer:
    """A band from DIR@START[,X,Y]. Its fps and corner come from overlay.py's band.json; an
    explicit X,Y wins, and a --band-fps that disagrees with band.json is refused."""
    m = BAND.match(arg)
    if not m:
        raise ValueError(f"--band wants DIR@START[,X,Y], got '{arg}'")
    folder = pathlib.Path(m["path"])
    if not folder.is_dir():
        raise ValueError(f"--band {folder}: not a folder")
    meta = band_meta(folder)
    if fps is not None and meta and abs(meta["fps"] - fps) > 1e-9:
        raise ValueError(
            f"--band {folder}: band.json says {meta['fps']:g} fps, --band-fps says {fps:g}"
        )
    rate = meta.get("fps") or fps or 24.0
    x = int(m["x"]) if m["x"] is not None else meta.get("x", 0)
    y = int(m["y"]) if m["y"] is not None else meta.get("y", 0)
    start = float(m["start"])
    return Layer(folder, start, start + band_frames(folder) / rate, x, y, False, rate)


def parse_image(arg: str) -> Layer:
    m = IMAGE.match(arg)
    if not m:
        raise ValueError(f"--image wants PNG@START-END[,X,Y], got '{arg}'")
    path = pathlib.Path(m["path"])
    if not path.is_file():
        raise ValueError(f"--image {path}: no such file")
    start, end = float(m["start"]), float(m["end"])
    if end <= start:
        raise ValueError(f"--image {path}: END must be after START")
    return Layer(path, start, end, int(m["x"] or 0), int(m["y"] or 0), True)


#: The dialogue on the video's clock, padded as cut.py pads a take, so it meets the song and the
#: bands where they are timed.
CUT = _sibling("cut")
DIALOGUE = f"[0:a]{CUT.LATE_AUDIO_PAD}[dlg]"


def song_graph(
    song_input: int, duration: float, song_db: float, fade: float, dialogue: bool = True
) -> list[str]:
    """Filters that turn the song (input SONG_INPUT) by SONG_DB and mix it under the dialogue,
    or, for a video with no audio stream, make it the whole soundtrack, as [mix]."""
    fade_start = max(duration - fade, 0)
    shaped = (
        f"[{song_input}:a]volume={song_db:.2f}dB,afade=t=out:st={fade_start:.3f}:d={fade:g},"
        f"atrim=0:{duration:.3f}"
    )
    if not dialogue:
        return [f"{shaped}[mix]"]
    # normalize=0: amix otherwise halves each input, lowering the dialogue with the song
    return [f"{shaped}[song]", DIALOGUE, "[dlg][song]amix=inputs=2:duration=first:normalize=0[mix]"]


def measure_cmd(
    video: pathlib.Path,
    duration: float,
    music: pathlib.Path | None = None,
    song_db: float = 0.0,
    fade: float = 2.0,
    dialogue: bool = True,
    pad: bool = True,
) -> list[str]:
    """A loudness pass over VIDEO's audio (or the mix, with MUSIC): loudnorm JSON on stderr.
    Audio only, so it takes seconds. PAD reads it as the mix reads the dialogue (from the video's
    0); a song measured alone goes unpadded, as the mix plays it."""
    cmd = ["ffmpeg", "-nostdin", "-hide_banner", "-t", f"{duration:.3f}", "-i", str(video)]
    graph = [DIALOGUE] if pad and not music else []
    if music:
        cmd += ["-t", f"{duration:.3f}", "-i", str(music)]
        graph = song_graph(1, duration, song_db, fade, dialogue)
    source = "[mix]" if music else "[dlg]" if pad else "[0:a]"
    graph.append(f"{source}loudnorm=print_format=json[aout]")
    return [*cmd, "-filter_complex", ";".join(graph), "-map", "[aout]", "-vn", "-f", "null", "-"]


def loudness(cmd: list[str]) -> float | None:
    """Integrated loudness in LUFS from a measure_cmd pass, or None when the audio is silent."""
    done = subprocess.run(cmd, capture_output=True, text=True, timeout=TIMEOUT)
    if done.returncode:
        raise ValueError(f"loudness pass failed: {done.stderr.strip()[-400:]}")
    return parse_loudnorm(done.stderr)


def parse_loudnorm(stderr: str) -> float | None:
    blocks = re.findall(r"\{[^{}]*\}", stderr)
    if not blocks:
        raise ValueError("ffmpeg printed no loudness measurement")
    value = float(json.loads(blocks[-1])["input_i"])
    return value if math.isfinite(value) and value >= -70 else None


def limiter_compensates() -> bool:
    """Whether this ffmpeg's alimiter has `latency` (FFmpeg 5.1, 2022; Ubuntu 22.04 ships 4.4),
    which takes back the lookahead's delay (5 ms by default, well inside lip-sync tolerance)."""
    done = subprocess.run(
        ["ffmpeg", "-hide_banner", "-h", "filter=alimiter"],
        capture_output=True,
        text=True,
        timeout=60,
    )
    return re.search(r"^\s*latency\b", done.stdout, re.M) is not None


def build(
    video: pathlib.Path,
    out: pathlib.Path,
    duration: float,
    layers: list[Layer],
    fps: float,
    music: pathlib.Path | None = None,
    song_db: float = 0.0,
    fade: float = 2.0,
    gain_db: float = 0.0,
    limit: bool = True,
    dialogue: bool = True,
    latency: bool = True,
) -> list[str]:
    """The ffmpeg command; every input and the output are bounded in time."""
    cmd = ["ffmpeg", "-nostdin", "-y", "-v", "error", "-i", str(video)]
    for layer in layers:
        if layer.still:
            cmd += ["-loop", "1", "-t", f"{layer.end - layer.start:.3f}", "-i", str(layer.path)]
        else:
            frames = str(layer.path / "%04d.png")
            cmd += ["-framerate", f"{layer.fps or fps:g}", "-start_number", "0", "-i", frames]
    if music:
        cmd += ["-t", f"{duration:.3f}", "-i", str(music)]
    graph, last = [], "0:v"
    for i, layer in enumerate(layers, 1):
        graph.append(f"[{i}:v]format=rgba,setpts=PTS-STARTPTS+{layer.start:.3f}/TB[l{i}]")
        graph.append(
            f"[{last}][l{i}]overlay=x={layer.x}:y={layer.y}:eof_action=pass"
            f":enable='between(t,{layer.start:.3f},{layer.end:.3f})'[v{i}]"
        )
        last = f"v{i}"
    graph.append(f"[{last}]format=yuv420p[vout]")
    if music:
        graph += song_graph(len(layers) + 1, duration, song_db, fade, dialogue)
    maps = ["-map", "[vout]"]
    if music or dialogue:
        # a lookahead limiter holds sample peaks at -2 dBFS (0.794; about -1 dBTP after AAC)
        lag = ":latency=true" if latency else ""
        limiter = f",alimiter=limit=0.794:level=false{lag}" if limit else ""
        if not music:
            graph.append(DIALOGUE)
        graph.append(f"[{'mix' if music else 'dlg'}]volume={gain_db:.2f}dB{limiter}[aout]")
        maps += ["-map", "[aout]"]
    cmd += ["-filter_complex", ";".join(graph), *maps]
    # no -r: the output keeps the source video's frame rate (a Vids download is 30 fps, a raw
    # take 24); FPS is only the rate the band frames were drawn at
    cmd += ["-c:v", "libx264", "-preset", "medium", "-crf", "18"]
    cmd += ["-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-movflags", "+faststart"]
    cmd += ["-t", f"{duration:.3f}", str(out)]
    unbounded = unbounded_inputs(cmd)
    if unbounded:
        raise ValueError(f"unbounded inputs: {unbounded}")
    return cmd


def unbounded_inputs(cmd: list[str]) -> list[str]:
    """Inputs that could run forever (a -loop 1 still with no -t), plus 'output' when the output
    has no -t of its own."""
    found, opts = [], []
    i = 1
    while i < len(cmd):
        if cmd[i] == "-i":
            if "-loop" in opts and "-t" not in opts:
                found.append(cmd[i + 1])
            opts, i = [], i + 2
            continue
        opts.append(cmd[i])
        i += 1
    if "-t" not in opts:  # what follows the last input applies to the output
        found.append("output")
    return found


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="assemble.py", description=__doc__.splitlines()[0])
    ap.add_argument("--video", type=pathlib.Path, required=True)
    ap.add_argument("--out", type=pathlib.Path, required=True)
    ap.add_argument("--band", action="append", default=[])
    ap.add_argument("--image", action="append", default=[])
    ap.add_argument("--band-fps", type=float)
    ap.add_argument("--music", type=pathlib.Path)
    ap.add_argument("--music-under", type=float, default=24.0)
    ap.add_argument("--fade", type=float, default=2.0)
    ap.add_argument("--lufs", type=float, default=-14.0)
    ap.add_argument("--no-loudnorm", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    if args.band_fps is not None and args.band_fps <= 0:
        print("--band-fps must be above 0", file=sys.stderr)
        return 2
    if not args.video.is_file():
        print(f"{args.video}: no such file", file=sys.stderr)
        return 2
    if args.music and not args.music.is_file():
        print(f"{args.music}: no such file", file=sys.stderr)
        return 2
    try:
        layers = [parse_band(b, args.band_fps) for b in args.band]
        layers += [parse_image(i) for i in args.image]
        inputs = [args.video, *([args.music] if args.music else []), *(lay.path for lay in layers)]
        why = _sibling("outpath").refusal(args.out, inputs)
        if why:
            raise ValueError(f"--out {args.out} {why}")
        duration = probe_duration(args.video)
        dialogue = has_audio(args.video)
        song_db = gain = 0.0
        if args.music or not args.no_loudnorm:
            # the song's level is always measured, so --music-under holds with --no-loudnorm too
            voice = loudness(measure_cmd(args.video, duration)) if dialogue else None
            mixed = voice
            report = f"dialogue {voice:.1f} LUFS" if voice is not None else "no dialogue"
            if args.music:
                song = loudness(measure_cmd(args.music, duration, pad=False))
                if song is None:
                    raise ValueError(f"{args.music}: the song is silent")
                # with no dialogue to sit under, the song itself is set to --lufs
                target = voice - args.music_under if voice is not None else args.lufs
                song_db = target - song
                under = f", {args.music_under:g} LU under it" if voice is not None else ""
                report += f"; song {song_db:+.1f} dB to {target:.1f} LUFS{under}"
                if not args.no_loudnorm:
                    mix_pass = measure_cmd(
                        args.video, duration, args.music, song_db, args.fade, dialogue
                    )
                    mixed = loudness(mix_pass)
            if not args.no_loudnorm and mixed is not None:
                gain = args.lufs - mixed
                report += f"; mix {mixed:.1f} LUFS, gain {gain:+.1f} dB"
            print(report)
        limiting = not args.no_loudnorm and bool(args.music or dialogue)
        cmd = build(
            args.video,
            args.out,
            duration,
            layers,
            args.band_fps or 24.0,
            args.music,
            song_db,
            args.fade,
            gain,
            limit=not args.no_loudnorm,
            dialogue=dialogue,
            latency=not limiting or limiter_compensates(),
        )
        if limiting and "latency=true" not in " ".join(cmd):
            print("ffmpeg before 5.1: the limiter delays the audio 5 ms (no alimiter latency)")
    except (
        OSError,
        ValueError,
        KeyError,
        subprocess.CalledProcessError,
        subprocess.TimeoutExpired,
    ) as err:
        print(err, file=sys.stderr)
        return 2
    if args.dry_run:
        print(" ".join(cmd))
        return 0
    # ffmpeg runs as our child with a timeout, so a stuck run is stopped by PID; never pkill -f
    # by a file name, which also matches (and kills) the shell that holds that name.
    proc = subprocess.Popen(cmd)
    try:
        code = proc.wait(timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()
        args.out.unlink(missing_ok=True)
        print(f"ffmpeg (pid {proc.pid}) ran past {TIMEOUT} s and was stopped", file=sys.stderr)
        return 1
    if code:
        args.out.unlink(missing_ok=True)  # a partial render must not pass for a finished one
        print(f"ffmpeg exited {code}", file=sys.stderr)
        return 1
    song = ", song mixed" if args.music else ""
    print(f"{args.out}: {duration:.2f} s, {len(layers)} overlays{song}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
