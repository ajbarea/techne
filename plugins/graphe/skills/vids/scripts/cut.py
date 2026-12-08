"""Join takes into one cut: trim and reframe each take, and report the silence at each cut.

Usage:
  python3 cut.py cut.json OUT.mp4 [--dry-run]
  python3 cut.py --report cut.json

cut.json (paths relative to it; times in the take's own seconds, snapped to its frames):
  {"fps": 24, "size": [1080, 1920],
   "clips": [{"name": "s1", "src": "s1.mp4", "in": 0, "out": 9.875},
             {"name": "s3", "src": "s3.mp4", "in": 0.833, "out": 10.833,
              "zoom": 1.044, "at": [29, 17]}]}

zoom   punch in by this factor (1 or more): the take is cropped to 1/zoom of its size, then scaled
       to `size`
at     the crop's top-left corner in the take's pixels (default: centred)
moves  a reframe that changes during the clip: [{"t": 8.6, "zoom": 1.044, "at": [29, 17]},
       {"t": 10.2, "zoom": 1}] in the take's seconds, eased between keys and held outside them.
       Use it to match one cut's framing and ease back for the next, under a motion that hides it.

Before rendering it prints, for each cut, the tail (silence after the last word of the outgoing
take) and the lead (silence before the first word of the incoming one), and flags a lead over
--max-lead (a still face before the first word) and a gap over --max-gap (dead air, which only an
action on screen excuses). Then each scene's start and duration in the cut, the numbers an overlay
spec's `offset` and `duration` take. --report prints this and renders nothing. A cut that joins
the takes with no reframing at all still re-encodes, so the frames are cut exactly.
"""

from __future__ import annotations

import argparse
import array
import importlib.util
import itertools
import json
import math
import pathlib
import subprocess
import sys
from dataclasses import dataclass

HERE = pathlib.Path(__file__).resolve().parent
TIMEOUT = 3600
RATE = 16000  # the rate the speech envelope is measured at
WINDOW = 160  # 10 ms
MIN_RUN = 5  # 50 ms above the threshold counts as speech; a click is shorter
FADE = 0.01  # a 10 ms fade at each join, so a cut never clicks
MOVE_SCALE = 4  # a moving reframe works on the take upscaled this much


def _sibling(name: str):
    spec = importlib.util.spec_from_file_location(f"vids_{name}", HERE / f"{name}.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@dataclass
class Clip:
    name: str
    src: pathlib.Path
    first: int  # first frame kept
    end: int  # the frame after the last one kept
    fps: float
    crop: tuple[int, int, int, int] | None  # w, h, x, y in the take's pixels
    moves: list[tuple[int, float, float, float]] | None = None  # (frame in the clip, zoom, x, y)

    @property
    def t_in(self) -> float:
        return self.first / self.fps

    @property
    def t_out(self) -> float:
        return self.end / self.fps

    @property
    def duration(self) -> float:
        return (self.end - self.first) / self.fps


def probe_size(video: pathlib.Path) -> tuple[int, int]:
    done = subprocess.run(
        [
            *("ffprobe", "-v", "error", "-select_streams", "v:0"),
            *("-show_entries", "stream=width,height", "-of", "json", str(video)),
        ],
        capture_output=True,
        text=True,
        timeout=60,
    )
    if done.returncode:
        raise ValueError(f"{video}: ffprobe cannot read it")
    stream = json.loads(done.stdout)["streams"][0]
    return int(stream["width"]), int(stream["height"])


def even(n: float) -> int:
    return max(2, round(n / 2) * 2)


def crop_box(
    src_size: tuple[int, int], zoom: float, at: list[float] | None, name: str
) -> tuple[int, int, int, int] | None:
    """The crop (w, h, x, y) that punches in by ZOOM with its corner at AT, or None for no zoom."""
    if zoom < 1:
        raise ValueError(f"{name}: zoom {zoom} is below 1; a take cannot be zoomed out")
    sw, sh = src_size
    if zoom == 1 and at is None:
        return None
    w, h = min(even(sw / zoom), sw), min(even(sh / zoom), sh)
    x, y = ((sw - w) / 2, (sh - h) / 2) if at is None else at
    x, y = round(x), round(y)
    if not (0 <= x <= sw - w and 0 <= y <= sh - h):
        raise ValueError(
            f"{name}: a {w}x{h} crop at ({x}, {y}) leaves the {sw}x{sh} take; "
            f"x runs 0 to {sw - w}, y 0 to {sh - h}"
        )
    return w, h, x, y


def key_moves(
    c: dict, src_size: tuple[int, int], fps: float, first: int, end: int, name: str
) -> list[tuple[int, float, float, float]]:
    """The clip's reframe keys as (frame in the clip, zoom, x, y), each inside the take. Ease and
    hold keep every frame between two valid keys inside it: x and zoom move by the same eased
    fraction, and the room a crop has, w * (1 - 1/zoom), is concave in zoom."""
    keys, last = [], -1
    for k in c["moves"]:
        if "t" not in k:
            raise ValueError(f"{name}: a move has no 't'")
        n = round(float(k["t"]) * fps) - first
        if not 0 <= n <= end - first or n <= last:
            raise ValueError(f"{name}: move times must rise and fall inside the clip ({k['t']})")
        zoom = float(k.get("zoom", 1))
        if zoom < 1:
            raise ValueError(f"{name}: zoom {zoom} is below 1; a take cannot be zoomed out")
        sw, sh = src_size
        w, h = sw / zoom, sh / zoom
        x, y = ((sw - w) / 2, (sh - h) / 2) if k.get("at") is None else map(float, k["at"])
        if not (0 <= x <= sw - w + 0.5 and 0 <= y <= sh - h + 0.5):
            raise ValueError(
                f"{name}: the move at {k['t']} s puts a {w:.0f}x{h:.0f} crop at ({x:.0f}, {y:.0f}),"
                f" outside the {sw}x{sh} take"
            )
        keys.append((n, zoom, x, y))
        last = n
    if len(keys) < 2:
        raise ValueError(f"{name}: moves needs two keys or more (use zoom and at for one)")
    return keys


def eased(keys: list[tuple[int, float]], var: str = "in") -> str:
    """An ffmpeg expression in VAR that holds the first value, eases (smoothstep) from key to key,
    and holds the last."""
    expr = f"{keys[-1][1]:.6f}"
    for (n0, v0), (n1, v1) in reversed(list(itertools.pairwise(keys))):
        u = f"clip(({var}-{n0})/{n1 - n0},0,1)"
        expr = f"if(lt({var},{n1}),{v0:.6f}+({v1 - v0:.6f})*{u}*{u}*(3-2*{u}),{expr})"
    return expr


def load(spec_path: pathlib.Path, sizer=None) -> tuple[dict, list[Clip]]:
    sizer = sizer or probe_size
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    fps = float(spec.get("fps", 24))
    if fps <= 0:
        raise ValueError("fps must be above 0")
    size = spec.get("size", [1080, 1920])
    if len(size) != 2 or min(size) <= 0 or any(int(v) % 2 for v in size):
        raise ValueError(f"size {size}: two even numbers above 0")
    if not spec.get("clips"):
        raise ValueError("no clips")
    clips = []
    for i, c in enumerate(spec["clips"]):
        name = str(c.get("name", f"clip {i + 1}"))
        for key in ("src", "in", "out"):
            if key not in c:
                raise ValueError(f"{name}: no '{key}'")
        src = (spec_path.parent / c["src"]).resolve()
        if not src.is_file():
            raise ValueError(f"{name}: {src} is not a file")
        first, end = round(float(c["in"]) * fps), round(float(c["out"]) * fps)
        if first < 0 or end <= first:
            raise ValueError(f"{name}: out ({c['out']}) must come after in ({c['in']})")
        if "moves" in c:
            if "zoom" in c or "at" in c:
                raise ValueError(f"{name}: give zoom and at, or moves, not both")
            moves = key_moves(c, sizer(src), fps, first, end, name)
            clips.append(Clip(name, src, first, end, fps, None, moves))
            continue
        crop = crop_box(sizer(src), float(c.get("zoom", 1)), c.get("at"), name)
        clips.append(Clip(name, src, first, end, fps, crop))
    return {"fps": fps, "size": [int(v) for v in size]}, clips


def envelope(media: pathlib.Path, start: float, end: float) -> list[float]:
    """The take's level in dBFS for each 10 ms from START to END s (empty when it has no audio)."""
    done = subprocess.run(
        [
            *(
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-ss",
                f"{start:.4f}",
                "-t",
                f"{end - start:.4f}",
            ),
            *("-i", str(media), "-vn", "-ac", "1", "-ar", str(RATE), "-f", "s16le", "-"),
        ],
        capture_output=True,
        timeout=600,
    )
    if done.returncode:
        raise ValueError(f"{media}: ffmpeg cannot read its audio")
    samples = array.array("h")
    samples.frombytes(done.stdout[: len(done.stdout) // 2 * 2])
    if sys.byteorder == "big":
        samples.byteswap()
    out = []
    for i in range(0, len(samples) - WINDOW + 1, WINDOW):
        power = sum(s * s for s in samples[i : i + WINDOW]) / WINDOW
        out.append(10 * math.log10(power / 32768**2 + 1e-12))
    return out


STEP = WINDOW / RATE  # seconds per envelope window


def speech_runs(levels: list[float], threshold: float) -> list[tuple[int, int]]:
    """Speech as (first, end) window indexes: runs of MIN_RUN windows or more above THRESHOLD."""
    runs, start = [], None
    for i, db in enumerate([*levels, -200.0]):
        if db > threshold and start is None:
            start = i
        elif db <= threshold and start is not None:
            if i - start >= MIN_RUN:
                runs.append((start, i))
            start = None
    return runs


def speech_span(levels: list[float], threshold: float) -> tuple[float, float] | None:
    """The first and last moments (s) of speech."""
    runs = speech_runs(levels, threshold)
    return (runs[0][0] * STEP, runs[-1][1] * STEP) if runs else None


def snap_starts(words: list[dict], levels: list[float], threshold: float) -> list[dict]:
    """Word stamps whose start lies in silence moved to where the speech starts. Whisper often
    stretches the first word after a pause back into it (Video 09 lit 'Then' 0.46 s early)."""
    runs = speech_runs(levels, threshold)
    out = []
    for w in words:
        i0, i1 = round(w["start"] / STEP), round(w["end"] / STEP)
        if runs and not any(a <= i0 < b for a, b in runs):
            nxt = next((a for a, _ in runs if i0 < a < i1), None)
            if nxt is not None and nxt * STEP < w["end"] - 0.05:
                w = {**w, "start": round(nxt * STEP, 3)}
        out.append(w)
    return out


@dataclass
class Join:
    left: str
    right: str
    tail: float | None  # silence after the outgoing take's last word
    lead: float | None  # silence before the incoming take's first word

    @property
    def gap(self) -> float | None:
        if self.tail is None or self.lead is None:
            return None
        return self.tail + self.lead


def joins(clips: list[Clip], spans: list[tuple[float, float] | None]) -> list[Join]:
    out = []
    for k in range(len(clips) - 1):
        a, b = clips[k], clips[k + 1]
        sa, sb = spans[k], spans[k + 1]
        tail = a.duration - sa[1] if sa else None
        lead = sb[0] if sb else None
        out.append(Join(a.name, b.name, tail, lead))
    return out


def report(clips: list[Clip], found: list[Join], max_lead: float, max_gap: float) -> list[str]:
    lines, start = [], 0.0
    for c in clips:
        zoom = (
            f", zoom crop {c.crop[0]}x{c.crop[1]} at ({c.crop[2]}, {c.crop[3]})" if c.crop else ""
        )
        if c.moves:
            zoom = ", moves " + " -> ".join(
                f"{z:g}x at {(c.first + n) / c.fps:.2f} s" for n, z, _, _ in c.moves
            )
        lines.append(
            f"{c.name}: starts {start:.3f} s, lasts {c.duration:.3f} s "
            f"(take {c.t_in:.3f} to {c.t_out:.3f}{zoom})"
        )
        start += c.duration
    lines.append(f"cut: {start:.3f} s")
    for j in found:
        if j.gap is None:
            lines.append(f"{j.left} | {j.right}: no speech on one side")
            continue
        flags = []
        if j.lead > max_lead:
            flags.append(f"lead over {max_lead:g} s: a still face before the first word")
        if j.gap > max_gap:
            flags.append(f"gap over {max_gap:g} s: dead air unless an action fills it")
        lines.append(
            f"{j.left} | {j.right}: tail {j.tail:.2f} s + lead {j.lead:.2f} s = gap {j.gap:.2f} s"
            + (f"  CHECK: {'; '.join(flags)}" if flags else "")
        )
    return lines


def build(clips: list[Clip], meta: dict, out: pathlib.Path) -> list[str]:
    fps, (w, h) = meta["fps"], meta["size"]
    cmd = ["ffmpeg", "-nostdin", "-y", "-v", "error"]
    for c in clips:
        cmd += ["-i", str(c.src)]
    graph, pads = [], []
    for i, c in enumerate(clips):
        trim = f"[{i}:v]trim=start={c.t_in:.6f}:end={c.t_out:.6f},setpts=PTS-STARTPTS,"
        if c.moves:
            # zoompan crops at whole pixels; on a 4x upscale a step is a quarter of a take pixel,
            # so a slow ease does not shimmer
            z = eased([(n, zm) for n, zm, _, _ in c.moves])
            x = eased([(n, MOVE_SCALE * xv) for n, _, xv, _ in c.moves])
            y = eased([(n, MOVE_SCALE * yv) for n, _, _, yv in c.moves])
            graph.append(
                f"{trim}scale=iw*{MOVE_SCALE}:ih*{MOVE_SCALE}:flags=lanczos,"
                f"zoompan=z='{z}':x='{x}':y='{y}':d=1:s={w}x{h}:fps={fps:g},setsar=1[v{i}]"
            )
        else:
            crop = f"crop={c.crop[0]}:{c.crop[1]}:{c.crop[2]}:{c.crop[3]}," if c.crop else ""
            graph.append(f"{trim}{crop}scale={w}:{h}:flags=lanczos,setsar=1,fps={fps:g}[v{i}]")
        fade_out = max(c.duration - FADE, 0)
        graph.append(
            f"[{i}:a]atrim=start={c.t_in:.6f}:end={c.t_out:.6f},asetpts=PTS-STARTPTS,"
            f"aresample=48000,afade=t=in:d={FADE:g},afade=t=out:st={fade_out:.6f}:d={FADE:g}[a{i}]"
        )
        pads.append(f"[v{i}][a{i}]")
    graph.append(f"{''.join(pads)}concat=n={len(clips)}:v=1:a=1[v][a]")
    total = sum(c.duration for c in clips)
    audio = (
        ["-c:a", "pcm_s16le"] if out.suffix.lower() == ".mkv" else ["-c:a", "aac", "-b:a", "192k"]
    )
    return [
        *cmd,
        "-filter_complex",
        ";".join(graph),
        "-map",
        "[v]",
        "-map",
        "[a]",
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "18",
        "-pix_fmt",
        "yuv420p",
        *audio,
        "-ar",
        "48000",
        "-movflags",
        "+faststart",
        "-t",
        f"{total:.6f}",
        str(out),
    ]


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="cut.py", description=__doc__.splitlines()[0])
    ap.add_argument("spec", type=pathlib.Path)
    ap.add_argument("out", type=pathlib.Path, nargs="?")
    ap.add_argument("--report", action="store_true", help="print the report and render nothing")
    ap.add_argument("--dry-run", action="store_true", help="print the ffmpeg command too")
    ap.add_argument("--speech-db", type=float, default=-45.0, help="speech threshold, dBFS")
    ap.add_argument("--max-lead", type=float, default=0.3)
    ap.add_argument("--max-gap", type=float, default=0.6)
    args = ap.parse_args(argv)
    if not args.report and not args.out:
        print("give OUT, or --report", file=sys.stderr)
        return 2
    try:
        meta, clips = load(args.spec)
        if args.out and _sibling("outpath").overwrites(
            args.out, [args.spec, *(c.src for c in clips)]
        ):
            raise ValueError("OUT must not overwrite the spec or a take")
        spans = [speech_span(envelope(c.src, c.t_in, c.t_out), args.speech_db) for c in clips]
        print("\n".join(report(clips, joins(clips, spans), args.max_lead, args.max_gap)))
        if args.report:
            return 0
        cmd = build(clips, meta, args.out)
    except (OSError, ValueError, KeyError, subprocess.TimeoutExpired) as err:
        print(err, file=sys.stderr)
        return 2
    if args.dry_run:
        print(" ".join(cmd))
        return 0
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
    print(f"{args.out}: {len(clips)} clips")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
