"""Composite overlay bands and stills over a Vids export and mix in a song, every input bounded.

Usage:
  python3 assemble.py --video cut.mp4 --out final.mp4 \\
      [--band DIR@START[,X,Y]] ... [--image PNG@START-END[,X,Y]] ... \\
      [--band-fps 24] [--music song.wav --music-under 24 --fade 2] [--lufs -14] [--dry-run]

--band         a folder of RGBA frames 0000.png, 0001.png ... (overlay.py output) shown from START s
--band-fps     the rate the bands were drawn at (overlay.py's fps); the output keeps the video's
--image        one still shown from START to END s
X,Y            the top-left corner in the video frame (default 0,0)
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


@dataclass
class Layer:
    path: pathlib.Path
    start: float
    end: float  # for a band, start + its frame count / fps
    x: int
    y: int
    still: bool


def probe_duration(video: pathlib.Path) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", str(video)],
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    ).stdout
    return float(json.loads(out)["format"]["duration"])


def band_frames(folder: pathlib.Path) -> int:
    """How many frames the band holds; they must run 0000.png, 0001.png ... with no gap."""
    names = sorted(p.name for p in folder.iterdir() if FRAME.match(p.name))
    if not names:
        raise ValueError(f"{folder}: no 0000.png frames")
    if names[-1] != f"{len(names) - 1:04d}.png":
        raise ValueError(f"{folder}: frames do not run 0000.png to {len(names) - 1:04d}.png")
    return len(names)


def parse_band(arg: str, fps: float) -> Layer:
    m = BAND.match(arg)
    if not m:
        raise ValueError(f"--band wants DIR@START[,X,Y], got '{arg}'")
    folder = pathlib.Path(m["path"])
    if not folder.is_dir():
        raise ValueError(f"--band {folder}: not a folder")
    start = float(m["start"])
    return Layer(
        folder, start, start + band_frames(folder) / fps, int(m["x"] or 0), int(m["y"] or 0), False
    )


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


def song_graph(video_inputs: int, duration: float, song_db: float, fade: float) -> list[str]:
    """Filters that turn the song (input VIDEO_INPUTS) by SONG_DB and mix it under the dialogue."""
    fade_start = max(duration - fade, 0)
    return [
        f"[{video_inputs}:a]volume={song_db:.2f}dB,afade=t=out:st={fade_start:.3f}:d={fade:g},"
        f"atrim=0:{duration:.3f}[song]",
        # normalize=0: amix otherwise halves each input, lowering the dialogue with the song
        "[0:a][song]amix=inputs=2:duration=first:normalize=0[mix]",
    ]


def measure_cmd(
    video: pathlib.Path,
    duration: float,
    music: pathlib.Path | None = None,
    song_db: float = 0.0,
    fade: float = 2.0,
) -> list[str]:
    """A loudness pass over VIDEO's audio (or the mix, with MUSIC): loudnorm JSON on stderr.
    Audio only, so it takes seconds."""
    cmd = ["ffmpeg", "-nostdin", "-hide_banner", "-t", f"{duration:.3f}", "-i", str(video)]
    graph = []
    if music:
        cmd += ["-t", f"{duration:.3f}", "-i", str(music)]
        graph = song_graph(1, duration, song_db, fade)
    source = "[mix]" if music else "[0:a]"
    graph.append(f"{source}loudnorm=print_format=json[aout]")
    return [*cmd, "-filter_complex", ";".join(graph), "-map", "[aout]", "-vn", "-f", "null", "-"]


def measure(cmd: list[str]) -> dict:
    done = subprocess.run(cmd, capture_output=True, text=True, timeout=TIMEOUT)
    if done.returncode:
        raise ValueError(f"loudness pass failed: {done.stderr.strip()[-400:]}")
    return parse_loudnorm(done.stderr)


def parse_loudnorm(stderr: str) -> dict:
    blocks = re.findall(r"\{[^{}]*\}", stderr)
    if not blocks:
        raise ValueError("ffmpeg printed no loudness measurement")
    measured = json.loads(blocks[-1])
    if not math.isfinite(float(measured["input_i"])) or float(measured["input_i"]) < -70:
        raise ValueError("the audio is silent; nothing to measure")
    return measured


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
) -> list[str]:
    """The ffmpeg command; every input and the output are bounded in time."""
    cmd = ["ffmpeg", "-nostdin", "-y", "-v", "error", "-i", str(video)]
    for layer in layers:
        if layer.still:
            cmd += ["-loop", "1", "-t", f"{layer.end - layer.start:.3f}", "-i", str(layer.path)]
        else:
            frames = str(layer.path / "%04d.png")
            cmd += ["-framerate", f"{fps:g}", "-start_number", "0", "-i", frames]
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
        graph += song_graph(len(layers) + 1, duration, song_db, fade)
    # a lookahead limiter holds sample peaks at -2 dBFS (0.794; about -1 dBTP after AAC)
    limiter = ",alimiter=limit=0.794:level=false:latency=true" if limit else ""
    graph.append(f"[{'mix' if music else '0:a'}]volume={gain_db:.2f}dB{limiter}[aout]")
    cmd += ["-filter_complex", ";".join(graph), "-map", "[vout]", "-map", "[aout]"]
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
    ap.add_argument("--band-fps", type=float, default=24.0)
    ap.add_argument("--music", type=pathlib.Path)
    ap.add_argument("--music-under", type=float, default=24.0)
    ap.add_argument("--fade", type=float, default=2.0)
    ap.add_argument("--lufs", type=float, default=-14.0)
    ap.add_argument("--no-loudnorm", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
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
        out = args.out.resolve()
        if any(out == p.resolve() or out.is_relative_to(p.resolve()) for p in inputs):
            raise ValueError(
                "--out must not overwrite or sit inside an input (video, song, band, still)"
            )
        duration = probe_duration(args.video)
        song_db = gain = 0.0
        if args.music or not args.no_loudnorm:
            # the song's level is always measured, so --music-under holds with --no-loudnorm too
            voice = float(measure(measure_cmd(args.video, duration))["input_i"])
            mixed = voice
            if args.music:
                song = float(measure(measure_cmd(args.music, duration))["input_i"])
                song_db = voice - args.music_under - song
                if not args.no_loudnorm:
                    mix_pass = measure_cmd(args.video, duration, args.music, song_db, args.fade)
                    mixed = float(measure(mix_pass)["input_i"])
            gain = 0.0 if args.no_loudnorm else args.lufs - mixed
            report = f"dialogue {voice:.1f} LUFS"
            if args.music:
                report += f"; song {song_db:+.1f} dB to sit {args.music_under:g} LU under it"
            if not args.no_loudnorm:
                report += f"; mix {mixed:.1f} LUFS, gain {gain:+.1f} dB"
            print(report)
        cmd = build(
            args.video,
            args.out,
            duration,
            layers,
            args.band_fps,
            args.music,
            song_db,
            args.fade,
            gain,
            limit=not args.no_loudnorm,
        )
    except (ValueError, KeyError, subprocess.CalledProcessError, subprocess.TimeoutExpired) as err:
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
        print(f"ffmpeg (pid {proc.pid}) ran past {TIMEOUT} s and was stopped", file=sys.stderr)
        return 1
    if code:
        print(f"ffmpeg exited {code}", file=sys.stderr)
        return 1
    song = ", song mixed" if args.music else ""
    print(f"{args.out}: {duration:.2f} s, {len(layers)} overlays{song}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
