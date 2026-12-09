"""Render animated overlays for a Vids export as RGBA PNG bands, one folder of frames per scene.

Usage (uv run --no-project --python '>=3.10' --with pillow --with fonttools python3 ...):
  overlay.py SPEC.json OUT_DIR [SCENE ...]
  overlay.py --check SPEC.json

SPEC.json is a timeline: fonts, the band's size and place in the frame, and per scene its items
(pill, note, stamp, meter, counter) and word captions. Times are scene seconds, read from
whisper word stamps (transcript_gate.py --words-out). Before drawing a frame it refuses a
character the font has no glyph for, an item below the Shorts safe line, and bad timing.
The spec format is in ../references/overlay-spec.md; assemble.py composites the bands.
"""

from __future__ import annotations

import functools
import io
import itertools
import json
import math
import pathlib
import random
import re
import sys
from dataclasses import dataclass, field

from PIL import Image, ImageDraw, ImageFilter, ImageFont  # ty: ignore[import-not-found]

GREEN, AMBER, RED = (86, 204, 128), (255, 190, 60), (236, 72, 60)
REQUIRED = {
    "pill": ("text",),
    "stamp": ("text",),
    "note": ("lines",),
    "counter": ("from", "to"),
    "meter": (),
}
DEFAULTS = {
    "pill": {"size": 64, "weight": 700, "bg": "#101014c8", "fg": "#ffffff"},
    "note": {"size": 78, "bg": "#ffd640", "fg": "#181614"},
    "stamp": {"size": 120, "weight": 900, "fg": "#e22c2ceb"},
    "counter": {"size": 72, "weight": 700, "bg": "#101014c8", "fg": "#ffffff"},
    "meter": {"cells": 20},
}
MOTIONS = ("pop", "slap", "slam", "fade", "none")
#: Frames are named 0000.png to 9999.png, as assemble.py reads them.
MAX_FRAMES = 9999
#: A phrase appears this long before its first word is said.
LEAD = 0.05
CAPTION = {"size": 62, "weight": 800, "max_words": 5, "gap": 0.07, "hold": 0.25}
#: Shorts cover about the bottom 600 px of a 1920 px frame (channel row, title, buttons).
SAFE_BOTTOM = 600
BAND_META = "band.json"  # beside each scene's frames: its fps and where it sits in the frame
#: A crumbled meter cell falls CRUMBLE_G / 2 * dt^2 px and fades out over CRUMBLE_FADE s, inside
#: CRUMBLE_ROOM px of sprite under the track.
CRUMBLE_G, CRUMBLE_FADE, CRUMBLE_ROOM = 2600, 0.7, 400


class SpecError(ValueError):
    """The spec cannot render as written; the message says where and why."""


def color(value: str | list | tuple) -> tuple[int, int, int, int]:
    """An RGBA tuple from '#rrggbb', '#rrggbbaa' or a list of 3 or 4 numbers 0..255."""
    if isinstance(value, (list, tuple)):
        parts = [int(v) for v in value]
        if len(parts) not in (3, 4) or not all(0 <= v <= 255 for v in parts):
            raise SpecError(f"colour {list(value)} is not 3 or 4 numbers from 0 to 255")
    else:
        m = re.fullmatch(r"#([0-9a-fA-F]{6})([0-9a-fA-F]{2})?", str(value))
        if not m:
            raise SpecError(f"colour '{value}' is not #rrggbb or #rrggbbaa")
        hexes = m.group(1) + (m.group(2) or "ff")
        parts = [int(hexes[i : i + 2], 16) for i in (0, 2, 4, 6)]
    r, g, b, *a = parts
    return r, g, b, a[0] if a else 255


def clamp(x: float, a: float = 0.0, b: float = 1.0) -> float:
    return max(a, min(b, x))


def ease_out_back(x: float, s: float = 1.70158) -> float:
    x = clamp(x) - 1
    return 1 + (s + 1) * x**3 + s * x**2


def ease_out_cubic(x: float) -> float:
    return 1 - (1 - clamp(x)) ** 3


def lerp(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(len(a)))


def ramp(t: float):
    """Green to amber to red as t goes 0 to 1."""
    return lerp(GREEN, AMBER, t / 0.5) if t < 0.5 else lerp(AMBER, RED, (t - 0.5) / 0.5)


# ---------- fonts ----------
@functools.cache
def cmap(path: str) -> frozenset[int]:
    from fontTools.ttLib import TTFont  # ty: ignore[import-not-found]

    with TTFont(path, lazy=True) as font:
        return frozenset(font.getBestCmap() or {})


def missing_glyphs(path: str, text: str) -> list[str]:
    """Characters in TEXT that the font at PATH maps to no glyph (they would draw as boxes)."""
    have = cmap(path)
    return sorted({ch for ch in text if not ch.isspace() and ord(ch) not in have})


@functools.cache
def font(path: str, size: int, weight: int | None = None) -> ImageFont.FreeTypeFont:
    f = ImageFont.truetype(path, size)
    if weight is not None:
        try:
            axes = f.get_variation_axes()
        except OSError:  # not a variable font: its one weight is what it draws
            return f
        values = [a["default"] for a in axes]
        for i, axis in enumerate(axes):
            name = axis.get("name", b"")
            if (name.decode() if isinstance(name, bytes) else str(name)).lower() == "weight":
                values[i] = clamp(weight, axis["minimum"], axis["maximum"])
        f.set_variation_by_axes(values)
    return f


# ---------- sprites ----------
def shadowed(img: Image.Image, blur=10, offset=(0, 8), alpha=110) -> Image.Image:
    pad = blur * 3
    out = Image.new("RGBA", (img.width + 2 * pad, img.height + 2 * pad), (0, 0, 0, 0))
    sh = Image.new("RGBA", img.size, (0, 0, 0, 255))
    sh.putalpha(img.getchannel("A").point(lambda v: v * alpha // 255))
    out.alpha_composite(sh, (pad + offset[0], pad + offset[1]))
    out = out.filter(ImageFilter.GaussianBlur(blur))
    out.alpha_composite(img, (pad, pad))
    return out


_PROBE = ImageDraw.Draw(Image.new("RGBA", (1, 1)))


ICONS = ("sparkle",)


def pill(text: str, f, bg, fg, padx=44, pady=26, min_w=0, icon=None, icon_fg=None) -> Image.Image:
    """A rounded label; ICON draws a shape after the text, since a font may lack the glyph."""
    label = text + "      " if icon else text
    left, top, right, bottom = _PROBE.textbbox((0, 0), label, font=f)
    w, h = max(right - left + 2 * padx, min_w), bottom - top + 2 * pady
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    dr = ImageDraw.Draw(img)
    dr.rounded_rectangle([0, 0, w - 1, h - 1], radius=h // 2, fill=bg)
    dr.text(((w - (right - left)) // 2 - left, pady - top), label, font=f, fill=fg)
    if icon == "sparkle":  # four-point star
        cx, cy, r = w - padx - 26, h // 2 - 4, 24
        points = []
        for k in range(8):
            ang = math.pi / 4 * k - math.pi / 2
            rad = r if k % 2 == 0 else r * 0.32
            points.append((cx + rad * math.cos(ang), cy + rad * math.sin(ang)))
        dr.polygon(points, fill=icon_fg or (255, 236, 140, 255))
    return shadowed(img)


def note(
    lines: list[str], f, bg, fg, size: int, shown: list[list[float]] | None = None
) -> Image.Image:
    """A sticky note; SHOWN gives each word's alpha per line (None draws every word)."""
    pad, lh = 34, int(size * 1.18)
    boxes = [_PROBE.textbbox((0, 0), ln, font=f) for ln in lines]
    w = max(b[2] - b[0] for b in boxes) + 2 * pad
    img = Image.new("RGBA", (w, lh * len(lines) + 2 * pad), (0, 0, 0, 0))
    dr = ImageDraw.Draw(img)
    dr.rectangle([0, 0, w - 1, img.height - 1], fill=bg)
    dr.rectangle([0, 0, w - 1, 18], fill=lerp(bg, (0, 0, 0, bg[3]), 0.06))  # glue strip
    for i, (ln, b) in enumerate(zip(lines, boxes, strict=False)):
        x = (w - (b[2] - b[0])) // 2 - b[0]
        y = pad + i * lh - b[1] + (lh - (b[3] - b[1])) // 2
        if shown is None:
            dr.text((x, y), ln, font=f, fill=fg)
            continue
        for word, alpha in zip(ln.split(" "), shown[i], strict=False):
            if alpha > 0:
                dr.text((x, y), word, font=f, fill=(*fg[:3], int(fg[3] * alpha)))
            x += _PROBE.textlength(word + " ", font=f)
    return shadowed(img, blur=12, offset=(4, 12), alpha=130)


def stamp(text: str, f, fg, seed: int) -> Image.Image:
    left, top, right, bottom = _PROBE.textbbox((0, 0), text, font=f)
    w, h = right - left + 80, bottom - top + 50
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    dr = ImageDraw.Draw(img)
    dr.rounded_rectangle([5, 5, w - 6, h - 6], radius=18, outline=fg, width=10)
    dr.text((40 - left, 25 - top), text, font=f, fill=fg)
    rng = random.Random(seed)  # ink speckle, seeded so every render is identical
    alpha = img.getchannel("A")
    px = alpha.load()
    assert px is not None
    for _ in range(int(w * h * 0.05)):
        x, y = rng.randrange(w), rng.randrange(h)
        px[x, y] = 0
    img.putalpha(alpha)
    return img


CW, CG, CH = 30, 7, 30


def meter(cells: int, fill: float, colors, dropped: dict[int, float], blink: float) -> Image.Image:
    """Segmented bar, FILL 0..1; DROPPED maps a cell to the seconds since it fell off."""
    track_w = cells * (CW + CG) - CG + 36
    img = Image.new("RGBA", (track_w, CH + 28 + CRUMBLE_ROOM), (0, 0, 0, 0))
    dr = ImageDraw.Draw(img)
    dr.rounded_rectangle(
        [0, 0, track_w - 1, CH + 27], radius=(CH + 28) // 2, fill=(16, 16, 20, 170)
    )
    lit = fill * cells
    for i in range(cells):
        a = clamp(lit - i) * blink
        if a <= 0:
            continue
        col = colors[i] if colors else ramp(i / max(cells - 1, 1))
        x, y, rot = 18 + i * (CW + CG), 14, 0.0
        if i in dropped:
            dt = dropped[i]
            y += int(0.5 * CRUMBLE_G * dt * dt)
            rot = (17 * (i % 5) - 34) * dt * 2
            a *= clamp(1 - dt / CRUMBLE_FADE)
            if a <= 0:
                continue
        cell = Image.new("RGBA", (CW, CH), (*tuple(col[:3]), int(255 * a)))
        if rot:
            cell = cell.rotate(rot, expand=True, resample=Image.Resampling.BICUBIC)
        img.alpha_composite(cell, (x - (cell.width - CW) // 2, max(0, y - (cell.height - CH) // 2)))
    return img


def place(
    canvas: Image.Image, sprite: Image.Image, cx, cy, scale=1.0, rot=0.0, alpha=1.0, top=False
):
    if alpha <= 0.01 or scale <= 0.01:
        return
    s = sprite
    if scale != 1.0:
        s = s.resize(
            (max(1, int(s.width * scale)), max(1, int(s.height * scale))), Image.Resampling.LANCZOS
        )
    if rot:
        s = s.rotate(rot, expand=True, resample=Image.Resampling.BICUBIC)
    if alpha < 1:
        s = s.copy()
        s.putalpha(s.getchannel("A").point(lambda v: int(v * alpha)))
    x, y = int(cx - s.width / 2), int(cy if top else cy - s.height / 2)
    # alpha_composite refuses negative offsets, so crop what falls off the top or left edge
    crop = (max(0, -x), max(0, -y), s.width, s.height)
    if crop[0] >= s.width or crop[1] >= s.height:
        return
    canvas.alpha_composite(s.crop(crop) if crop[:2] != (0, 0) else s, (max(0, x), max(0, y)))


def motion(kind: str, t: float, t_in: float, t_out: float, rot: float):
    """(scale, rotation, alpha) for a sprite at time T, or None when it is not on screen."""
    if t < t_in or t > t_out + 0.2:
        return None
    out = clamp((t_out + 0.2 - t) / 0.2)
    if kind == "pop":
        return 0.82 + 0.18 * ease_out_back((t - t_in) / 0.24), rot, clamp((t - t_in) / 0.12) * out
    if kind == "slap":  # sticky note slapped on: drops from 1.35x with a small overshoot
        x = clamp((t - t_in) / 0.2)
        return (
            1.35 - 0.35 * ease_out_back(x, 2.4),
            rot * (0.4 + 0.6 * x),
            clamp((t - t_in) / 0.08) * out,
        )
    if kind == "slam":  # rubber stamp: falls from 2.2x, then shakes
        x = clamp((t - t_in) / 0.12)
        return 2.2 - 1.2 * x * x, rot, clamp((t - t_in) / 0.05) * out
    if kind == "fade":
        return 1.0, rot, clamp((t - t_in) / 0.15) * out
    return 1.0, rot, float(t <= t_out)


# ---------- spec ----------
@dataclass
class Item:
    kind: str
    at: float
    until: float
    raw: dict
    where: str


@dataclass
class Scene:
    name: str
    duration: float
    items: list[Item]
    words: list[tuple[str, float, float]] = field(default_factory=list)
    captions: dict = field(default_factory=dict)


@dataclass
class Spec:
    fps: float
    size: tuple[int, int]
    frame: tuple[int, int]
    band_y: int
    fonts: dict[str, str]
    scenes: list[Scene]
    safe_bottom: int = SAFE_BOTTOM
    base: pathlib.Path = pathlib.Path()
    memo: dict = field(default_factory=dict)  # sprites that do not change between frames


def memo(spec: Spec, key: tuple, make):
    if key not in spec.memo:
        spec.memo[key] = make()
    return spec.memo[key]


def number(d: dict, key: str, where: str, default=None) -> float:
    v = d.get(key, default)
    if not isinstance(v, (int, float)) or isinstance(v, bool):
        raise SpecError(f"{where}: '{key}' must be a number")
    return float(v)


def load_words(value, base: pathlib.Path, where: str) -> list[tuple[str, float, float]]:
    """Caption words from [[word, start, end], ...] or a transcript_gate.py --words-out file."""
    if isinstance(value, str):
        value = json.loads((base / value).read_text(encoding="utf-8"))
    out = []
    for i, w in enumerate(value or []):
        word, start, end = (w["word"], w["start"], w["end"]) if isinstance(w, dict) else w
        if not str(word).strip() or not 0 <= float(start) <= float(end):
            raise SpecError(f"{where}: word {i} '{word}' needs text and 0 <= start <= end")
        if out and float(start) < out[-1][1]:
            raise SpecError(f"{where}: word {i} '{word}' starts before the word ahead of it")
        out.append((str(word).strip(), float(start), float(end)))
    return out


def load(path: pathlib.Path) -> Spec:
    raw = json.loads(path.read_text(encoding="utf-8"))
    base = path.parent
    if not isinstance(raw, dict) or not isinstance(raw.get("scenes", []), list):
        raise SpecError("spec must be an object whose 'scenes' is a list")
    if not isinstance(raw.get("fonts", {}), dict):
        raise SpecError("'fonts' must be an object of name to font file")
    for key in ("size", "frame"):
        v = raw.get(key, [1, 1])
        if not (
            isinstance(v, list) and len(v) == 2 and all(isinstance(n, int) and n > 0 for n in v)
        ):
            raise SpecError(f"'{key}' must be [width, height] in whole pixels")
    fonts = {k: str((base / v).resolve()) for k, v in raw.get("fonts", {}).items()}
    for name, p in fonts.items():
        if not pathlib.Path(p).is_file():
            raise SpecError(f"font '{name}': no file at {p}")
    if not fonts:
        raise SpecError("spec names no fonts")
    fps = number(raw, "fps", "spec", 24)
    size = tuple(raw.get("size", (1080, 1440)))
    frame = tuple(raw.get("frame", (1080, 1920)))
    scenes = []
    for si, sc in enumerate(raw.get("scenes", [])):
        if not isinstance(sc, dict):
            raise SpecError(f"scene {si} must be an object")
        if not isinstance(sc.get("items", []), list) or not all(
            isinstance(it, dict) for it in sc.get("items", [])
        ):
            raise SpecError(f"scene {si}: 'items' must be a list of objects")
        if not isinstance(sc.get("captions") or {}, dict):
            raise SpecError(f"scene {si}: 'captions' must be an object")
        name = sc.get("name") or f"scene{si + 1}"
        if not re.fullmatch(r"[\w.-]+", name) or name in {".", ".."}:
            raise SpecError(f"scene {si}: name '{name}' must be a plain folder name")
        dur = number(sc, "duration", f"scene {name}")
        if not 1 <= round(dur * fps) <= MAX_FRAMES:
            # 0 frames would clear the folder and draw nothing; frame names have four digits
            raise SpecError(
                f"scene {name}: duration must give 1 to {MAX_FRAMES} frames at {fps:g} fps"
            )
        items = []
        for ii, it in enumerate(sc.get("items", [])):
            where = f"scene {name} item {ii} ({it.get('kind')})"
            if it.get("kind") not in DEFAULTS:
                raise SpecError(f"{where}: kind must be one of {', '.join(DEFAULTS)}")
            at, until = number(it, "at", where), number(it, "until", where)
            if not 0 <= at < until <= dur + 1e-9:
                raise SpecError(f"{where}: needs 0 <= at < until <= the scene's {dur} s")
            for key in REQUIRED[it["kind"]]:
                if key not in it:
                    raise SpecError(f"{where}: needs '{key}'")
            if it["kind"] == "note" and (not isinstance(it["lines"], list) or not it["lines"]):
                raise SpecError(f"{where}: 'lines' must be a list of strings")
            if it["kind"] == "meter":
                fill = it.get("fill", [[at, 1.0]])
                if not isinstance(fill, list) or not fill or any(len(k) != 2 for k in fill):
                    raise SpecError(f"{where}: 'fill' must be [[seconds, 0..1], ...]")
            if it.get("icon") is not None and (it["kind"] != "pill" or it["icon"] not in ICONS):
                raise SpecError(f"{where}: 'icon' works on a pill and is one of {', '.join(ICONS)}")
            if it.get("motion", "pop") not in MOTIONS:
                raise SpecError(f"{where}: motion must be one of {', '.join(MOTIONS)}")
            if it["kind"] != "meter" and it.get("font", "sans") not in fonts:
                raise SpecError(f"{where}: font '{it.get('font', 'sans')}' is not in fonts")
            items.append(Item(it["kind"], at, until, {**DEFAULTS[it["kind"]], **it}, where))
        cap = sc.get("captions") or {}
        words = load_words(cap.get("words"), base, f"scene {name} captions") if cap else []
        if cap and "offset" in cap:
            # words on the whole cut's clock: keep this scene's, moved to scene time
            off = number(cap, "offset", f"scene {name} captions")
            words = [(w, s - off, min(e - off, dur)) for w, s, e in words if off <= s < off + dur]
            if not words:
                raise SpecError(
                    f"scene {name} captions: no word starts in {off:g} to {off + dur:g} s"
                )
        if words and words[-1][2] > dur + 1e-9:
            raise SpecError(f"scene {name} captions: the last word ends after the scene's {dur} s")
        if cap and cap.get("font", "sans") not in fonts:
            raise SpecError(
                f"scene {name} captions: font '{cap.get('font', 'sans')}' is not in fonts"
            )
        merged = {**CAPTION, **cap}
        if number(merged, "gap", f"scene {name} captions") <= LEAD:
            raise SpecError(f"scene {name} captions: gap must exceed {LEAD} s, or phrases overlap")
        if int(number(merged, "max_words", f"scene {name} captions")) < 1:
            raise SpecError(f"scene {name} captions: max_words must be 1 or more")
        scenes.append(Scene(name, dur, items, words, merged))
    if not scenes:
        raise SpecError("spec has no scenes")
    # casefold: S1 and s1 are one folder on macOS and Windows
    if len({s.name.casefold() for s in scenes}) != len(scenes):
        raise SpecError("scene names must be unique")
    return Spec(
        fps,
        (int(size[0]), int(size[1])),
        (int(frame[0]), int(frame[1])),
        int(raw.get("band_y", 0)),
        fonts,
        scenes,
        int(raw.get("safe_bottom", SAFE_BOTTOM)),
        base,
    )


# ---------- per-item rendering ----------
def item_font(spec: Spec, it: Item):
    r = it.raw
    return font(spec.fonts[r.get("font", "sans")], int(r["size"]), r.get("weight"))


def item_texts(it: Item) -> list[str]:
    r = it.raw
    if it.kind in ("pill", "stamp"):
        return [str(r["text"])]
    if it.kind == "note":
        return [str(x) for x in r["lines"]]
    if it.kind == "counter":
        fmt = str(r.get("format", "{n:,}"))
        return [fmt.format(n=int(r["from"])), fmt.format(n=int(r["to"])), fmt.format(n=1234567890)]
    return []


def static_sprite(spec: Spec, si: int, ii: int) -> Image.Image:
    return memo(spec, ("item", si, ii), lambda: _static_sprite(spec, spec.scenes[si].items[ii]))


def _static_sprite(spec: Spec, it: Item) -> Image.Image:
    r, f = it.raw, item_font(spec, it)
    if it.kind == "pill":
        icon_fg = color(r["icon_color"]) if "icon_color" in r else None
        return pill(
            str(r["text"]), f, color(r["bg"]), color(r["fg"]), icon=r.get("icon"), icon_fg=icon_fg
        )
    if it.kind == "stamp":
        return stamp(str(r["text"]), f, color(r["fg"]), int(r.get("seed", 9)))
    return note([str(x) for x in r["lines"]], f, color(r["bg"]), color(r["fg"]), int(r["size"]))


def counter_width(spec: Spec, it: Item) -> int:
    """Width of the counter's pill at its widest value, so the pill does not grow as it counts."""
    f = item_font(spec, it)
    widest = max(item_texts(it)[:2], key=lambda s: _PROBE.textlength(s, font=f))
    return pill(widest, f, (0, 0, 0, 0), (0, 0, 0, 0)).width - 60 + 40


def sprite_at(spec: Spec, si: int, ii: int, t: float) -> Image.Image | None:
    it = spec.scenes[si].items[ii]
    r = it.raw
    if it.kind in ("pill", "stamp") or (it.kind == "note" and "reveal" not in r):
        return static_sprite(spec, si, ii)
    if it.kind == "note":
        times = [float(x) for x in r["reveal"]]
        shown, k = [], 0
        for ln in r["lines"]:
            row = []
            for _ in str(ln).split(" "):
                row.append(clamp((t - times[k]) / 0.1) if t >= times[k] else 0.0)
                k += 1
            shown.append(row)
        return note(
            [str(x) for x in r["lines"]],
            item_font(spec, it),
            color(r["bg"]),
            color(r["fg"]),
            int(r["size"]),
            shown,
        )
    if it.kind == "counter":
        t0, t1 = (float(x) for x in r.get("count", (it.at, it.until)))
        k = ease_out_cubic((t - t0) / (t1 - t0)) if t1 > t0 else float(t >= t0)
        step = int(r.get("step", 1))
        n = int(r["from"]) + (int(r["to"]) - int(r["from"])) * k
        n = int(round(n / step) * step)
        f = item_font(spec, it)
        text = str(r.get("format", "{n:,}")).format(n=n)
        min_w = memo(spec, ("counter", si, ii), lambda: counter_width(spec, it))
        return pill(text, f, color(r["bg"]), color(r["fg"]), min_w=min_w)
    # meter
    cells = int(r["cells"])
    keys = sorted((float(a), float(b)) for a, b in r.get("fill", [[it.at, 1.0]]))
    fill = keys[0][1] if t <= keys[0][0] else keys[-1][1]
    for (ta, va), (tb, vb) in itertools.pairwise(keys):
        if ta <= t <= tb:
            fill = va + (vb - va) * ease_out_cubic((t - ta) / (tb - ta) if tb > ta else 1)
    colors = [color(r["color"])] * cells if "color" in r else None
    dropped = {}
    if "crumble_at" in r:
        rng = random.Random(int(r.get("seed", 4)))
        t_drop = float(r["crumble_at"])
        for i in range(cells):
            start = t_drop + rng.random() * 0.8
            if t >= start:
                dropped[i] = t - start
    blink = 1.0
    if r.get("blink"):
        blink = 0.55 + 0.45 * (0.5 + 0.5 * math.cos((t - it.at) * 2 * math.pi * 2.2))
    return meter(cells, clamp(fill), colors, dropped, blink)


def draw_item(spec: Spec, si: int, ii: int, t: float, canvas: Image.Image) -> None:
    it = spec.scenes[si].items[ii]
    r = it.raw
    kind = r.get("motion", "pop")
    if it.kind == "meter":
        if not it.at <= t <= it.until + 0.2:
            return
        sp = sprite_at(spec, si, ii, t)
        assert sp is not None
        a = clamp((t - it.at) / 0.15) * clamp((it.until + 0.2 - t) / 0.2)
        place(canvas, sp, r.get("x", spec.size[0] / 2), r["y"], 1.0, 0, a, top=True)
        return
    m = motion(kind, t, it.at, it.until, float(r.get("rot", 0)))
    if m is None:
        return
    scale, rot, alpha = m
    sp = sprite_at(spec, si, ii, t)
    assert sp is not None
    x = float(r.get("x", spec.size[0] / 2))
    if kind == "slam" and t > it.at + 0.12:
        x += math.sin((t - it.at - 0.12) * 90) * 10 * clamp(1 - (t - it.at - 0.12) / 0.25)
    place(canvas, sp, x, float(r["y"]), scale * float(r.get("scale", 1)), rot, alpha)


# ---------- word captions ----------
def phrases(
    words: list[tuple[str, float, float]], max_words: int
) -> list[list[tuple[str, float, float]]]:
    out, cur = [], []
    for w in words:
        cur.append(w)
        if len(cur) == max_words or (w[0][-1] in ".,?!;:" and len(cur) > 1) or w[0].endswith("..."):
            out.append(cur)
            cur = []
    if cur:
        out.append(cur)
    return out


def caption_windows(scene: Scene) -> list[tuple[float, float, list[tuple[str, float, float]]]]:
    """Each phrase with its on-screen window; a phrase ends before the next one starts."""
    cap = scene.captions
    phs = phrases(scene.words, int(cap["max_words"]))
    out = []
    for k, ph in enumerate(phs):
        t0, t1 = max(0.0, ph[0][1] - LEAD), ph[-1][2] + float(cap["hold"])
        if k + 1 < len(phs):
            t1 = min(t1, phs[k + 1][0][1] - float(cap["gap"]))
        out.append((t0, min(t1, scene.duration), ph))
    return out


def lit_word(ph: list[tuple[str, float, float]], t: float) -> int:
    """Index of the one highlighted word: the latest that has started, or -1 before the first."""
    return max((j for j, (_, ws, _) in enumerate(ph) if ws - 0.03 <= t), default=-1)


def windows(spec: Spec, si: int):
    return memo(spec, ("windows", si), lambda: caption_windows(spec.scenes[si]))


def caption_sprite(spec: Spec, si: int, k: int, lit: int) -> Image.Image:
    return memo(spec, ("caption", si, k, lit), lambda: _caption_sprite(spec, si, k, lit))


def _caption_sprite(spec: Spec, si: int, k: int, lit: int) -> Image.Image:
    cap = spec.scenes[si].captions
    ph = windows(spec, si)[k][2]
    f = font(spec.fonts[cap.get("font", "sans")], int(cap["size"]), cap.get("weight"))
    sp = _PROBE.textlength(" ", font=f)
    widths = [_PROBE.textlength(w, font=f) for w, _, _ in ph]
    _, top, _, bottom = _PROBE.textbbox((0, 0), "Hg", font=f)
    padx, pady = 34, 20
    img = Image.new(
        "RGBA",
        (int(sum(widths) + sp * (len(ph) - 1) + 2 * padx), bottom - top + 2 * pady),
        (0, 0, 0, 0),
    )
    dr = ImageDraw.Draw(img)
    dr.rounded_rectangle(
        [0, 0, img.width - 1, img.height - 1], radius=22, fill=color(cap.get("bg", "#101014cd"))
    )
    hi, done = color(cap.get("highlight", "#ffd640")), color(cap.get("fg", "#ffffff"))
    x = padx
    for j, ((w, _, _), wd) in enumerate(zip(ph, widths, strict=False)):
        col = hi if j == lit else (done if j < lit else (*done[:3], 120))
        dr.text((x, pady - top), w, font=f, fill=col)
        x += wd + sp
    return shadowed(img, blur=8, offset=(0, 6), alpha=90)


def draw_captions(spec: Spec, si: int, t: float, canvas: Image.Image) -> None:
    scene = spec.scenes[si]
    for k, (t0, t1, ph) in enumerate(windows(spec, si)):
        if t0 <= t <= t1:
            a = clamp((t - t0) / 0.08) * clamp((t1 - t) / 0.08)
            sp = caption_sprite(spec, si, k, lit_word(ph, t))
            place(canvas, sp, spec.size[0] / 2, float(scene.captions["y"]), 1.0, 0, a)
            return


# ---------- checks ----------
def outside_band(spec: Spec, box, what: str) -> str | None:
    """Why a solid box (left, top, right, bottom in band pixels) is cut off by the band, or None."""
    left, top, right, bottom = box
    w, h = spec.size
    if left >= 0 and top >= 0 and right <= w and bottom <= h:
        return None
    return (
        f"{what}: spans x {left:.0f} to {right:.0f}, y {top:.0f} to {bottom:.0f}, past the "
        f"{w}x{h} band, so an edge would be cut off"
    )


def solid_box(sprite: Image.Image, scale: float = 1.0, rot: float = 0.0):
    """The sprite's solid part (alpha over half, so not its soft shadow) once scaled and rotated,
    as (left, top, right, bottom) relative to its centre, in pixels."""
    mask = sprite.getchannel("A").point(lambda v: 255 if v > 128 else 0)
    if scale != 1.0:
        size = (max(1, int(mask.width * scale)), max(1, int(mask.height * scale)))
        mask = mask.resize(size, Image.Resampling.NEAREST)
    if rot:
        mask = mask.rotate(rot, expand=True, resample=Image.Resampling.NEAREST)
    box = mask.getbbox() or (mask.width // 2, mask.height // 2) * 2
    cx, cy = mask.width / 2, mask.height / 2
    return box[0] - cx, box[1] - cy, box[2] - cx, box[3] - cy


def item_box(spec: Spec, si: int, ii: int) -> tuple[float, float, float, float]:
    """Where an item's solid part can reach in the band, over every visible frame of its entry
    (a slam starts at 2.2x, a slap at 1.35x, both rotated) and its settled pose."""
    it = spec.scenes[si].items[ii]
    r = it.raw
    x, y = float(r.get("x", spec.size[0] / 2)), float(r["y"])
    sp = sprite_at(spec, si, ii, it.until)
    assert sp is not None
    if it.kind == "meter":  # drawn from its top edge, never scaled or turned
        bottom = CH + 28
        if "crumble_at" in r:  # the first cell falls until it fades out or the meter goes
            dt = min(CRUMBLE_FADE, it.until + 0.2 - float(r["crumble_at"]))
            if dt > 0:
                fall = 14 + int(0.5 * CRUMBLE_G * dt * dt) + CH * 3 // 2  # a turned cell
                bottom = max(bottom, min(fall, CH + 28 + CRUMBLE_ROOM))
        return x - sp.width / 2, y, x + sp.width / 2, y + bottom
    kind, base = r.get("motion", "pop"), float(r.get("scale", 1))
    shake = 10 if kind == "slam" else 0
    # the frames that are drawn (i / fps), over the entry and the settled pose
    first = math.ceil(it.at * spec.fps - 1e-9)
    times = [i / spec.fps for i in range(first, first + int(0.4 * spec.fps) + 2)] + [it.until]
    box = [math.inf, math.inf, -math.inf, -math.inf]
    for t in times:
        m = motion(kind, t, it.at, it.until, float(r.get("rot", 0)))
        if m is None or m[2] <= 0.1:
            continue
        left, top, right, bottom = solid_box(sp, m[0] * base, m[1])
        box = [min(box[0], left), min(box[1], top), max(box[2], right), max(box[3], bottom)]
    if box[0] == math.inf:
        return x, y, x, y
    return x + box[0] - shake, y + box[1], x + box[2] + shake, y + box[3]


def problems(spec: Spec) -> list[str]:
    """Every reason the spec would render wrong, found before any frame is drawn."""
    out = []
    portrait = spec.frame[1] > spec.frame[0]
    safe_line = spec.frame[1] - spec.safe_bottom
    if (
        spec.band_y < 0
        or spec.band_y + spec.size[1] > spec.frame[1]
        or spec.size[0] > spec.frame[0]
    ):
        out.append(
            f"band {spec.size[0]}x{spec.size[1]} at y {spec.band_y} does not fit "
            f"the {spec.frame[0]}x{spec.frame[1]} frame"
        )
    for si, scene in enumerate(spec.scenes):
        for ii, it in enumerate(scene.items):
            if it.kind != "meter":
                path = spec.fonts[it.raw.get("font", "sans")]
                for text in item_texts(it):
                    miss = missing_glyphs(path, text)
                    if miss:
                        shown = ", ".join(f"'{c}' U+{ord(c):04X}" for c in miss)
                        out.append(
                            f"{it.where}: font {pathlib.Path(path).name} has no glyph for {shown}"
                        )
            if it.kind == "note" and "reveal" in it.raw:
                n_words = sum(len(str(ln).split(" ")) for ln in it.raw["lines"])
                if len(it.raw["reveal"]) != n_words:
                    out.append(
                        f"{it.where}: reveal has {len(it.raw['reveal'])} times for {n_words} words"
                    )
                    continue
            if "y" not in it.raw:
                out.append(f"{it.where}: needs a 'y'")
                continue
            box = item_box(spec, si, ii)
            cut = outside_band(spec, box, it.where)
            if cut:
                out.append(cut)
            bottom = spec.band_y + box[3]
            if portrait and bottom > safe_line and not it.raw.get("allow_low"):
                out.append(
                    f"{it.where}: reaches y {bottom:.0f} of {spec.frame[1]}, under the Shorts "
                    f"overlay (keep above {safe_line}, or set allow_low)"
                )
        if scene.words:
            path = spec.fonts[scene.captions.get("font", "sans")]
            miss = missing_glyphs(path, "".join(w for w, _, _ in scene.words))
            if miss:
                shown = ", ".join(f"'{c}' U+{ord(c):04X}" for c in miss)
                out.append(
                    f"scene {scene.name} captions: font {pathlib.Path(path).name} "
                    f"has no glyph for {shown}"
                )
            elif "y" not in scene.captions:
                out.append(f"scene {scene.name} captions: needs a 'y'")
            else:
                boxes = [
                    solid_box(caption_sprite(spec, si, k, -1))
                    for k in range(len(windows(spec, si)))
                ]
                cx, cy = spec.size[0] / 2, float(scene.captions["y"])
                widest = (
                    cx + min(b[0] for b in boxes),
                    cy + min(b[1] for b in boxes),
                    cx + max(b[2] for b in boxes),
                    cy + max(b[3] for b in boxes),
                )
                cut = outside_band(spec, widest, f"scene {scene.name} captions")
                if cut:
                    out.append(cut + "; lower max_words or size, or move y")
                bottom = spec.band_y + widest[3]
                if portrait and bottom > safe_line and not scene.captions.get("allow_low"):
                    out.append(
                        f"scene {scene.name} captions: reach y {bottom:.0f} of "
                        f"{spec.frame[1]}, under the Shorts overlay (keep above {safe_line}, "
                        "or set allow_low)"
                    )
    return out


# ---------- render ----------
def render_frame(spec: Spec, si: int, t: float) -> Image.Image:
    canvas = Image.new("RGBA", spec.size, (0, 0, 0, 0))
    for ii in range(len(spec.scenes[si].items)):
        draw_item(spec, si, ii, t, canvas)
    if spec.scenes[si].words:
        draw_captions(spec, si, t, canvas)
    return canvas


def render(spec: Spec, out: pathlib.Path, only: list[str] | None = None) -> dict[str, int]:
    blank = io.BytesIO()
    Image.new("RGBA", spec.size, (0, 0, 0, 0)).save(blank, "PNG", compress_level=1)
    counts = {}
    for si, scene in enumerate(spec.scenes):
        if only and scene.name not in only:
            continue
        d = out / scene.name
        d.mkdir(parents=True, exist_ok=True)
        n = round(scene.duration * spec.fps)
        for i in range(n):
            frame = render_frame(spec, si, i / spec.fps)
            target = d / f"{i:04d}.png"
            if frame.getbbox() is None:  # nothing on screen: reuse one encoded blank frame
                target.write_bytes(blank.getvalue())
            else:
                frame.save(target, compress_level=1)
        for stale in sorted(d.glob("[0-9][0-9][0-9][0-9].png"))[n:]:
            stale.unlink()
        # what assemble.py needs to place the band, so it is never typed twice
        meta = {"fps": spec.fps, "x": 0, "y": spec.band_y, "frames": n}
        (d / BAND_META).write_text(json.dumps(meta) + "\n", encoding="utf-8")
        counts[scene.name] = n
    return counts


def main(argv: list[str]) -> int:
    check_only = argv[:1] == ["--check"]
    args = argv[1:] if check_only else argv
    if len(args) < (1 if check_only else 2):
        print(__doc__.split("\n\n")[0], file=sys.stderr)
        print(
            "usage: overlay.py SPEC.json OUT_DIR [SCENE ...] | overlay.py --check SPEC.json",
            file=sys.stderr,
        )
        return 2
    try:
        spec = load(pathlib.Path(args[0]))
        found = problems(spec)
    except (SpecError, OSError, KeyError, TypeError, ValueError) as err:
        print(f"{args[0]}: {err}", file=sys.stderr)
        return 1
    for p in found:
        print(f"{args[0]}: {p}", file=sys.stderr)
    if found:
        return 1
    if check_only:
        print(f"{args[0]}: ok, {len(spec.scenes)} scenes")
        return 0
    only = args[2:]
    unknown = sorted(set(only) - {s.name for s in spec.scenes})
    if unknown:
        print(f"{args[0]}: no scene named {', '.join(unknown)}", file=sys.stderr)
        return 2
    for name, n in render(spec, pathlib.Path(args[1]), only or None).items():
        print(f"{name}: {n} frames at {spec.fps:g} fps")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
