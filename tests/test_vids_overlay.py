"""graphe:vids `overlay.py`: timeline spec in, RGBA PNG bands out, and the checks that run first.

The font is built here with fontTools (a box per glyph, no U+2726), so the glyph check has a
known gap to find on any machine.
"""

from __future__ import annotations

import importlib.util
import itertools
import json
import pathlib
import string
import sys

import pytest
from PIL import Image  # ty: ignore[import-not-found]

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "plugins" / "graphe" / "skills" / "vids" / "scripts" / "overlay.py"
_spec = importlib.util.spec_from_file_location("vids_overlay", SCRIPT)
assert _spec and _spec.loader
ov = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = ov
_spec.loader.exec_module(ov)

CHARS = string.ascii_letters + string.digits + " .,?!:'-·"


def build_font(path: pathlib.Path, chars: str = CHARS) -> pathlib.Path:
    from fontTools.fontBuilder import FontBuilder  # ty: ignore[import-not-found]
    from fontTools.pens.ttGlyphPen import TTGlyphPen  # ty: ignore[import-not-found]

    names = [".notdef"] + [f"g{ord(c):04X}" for c in chars]
    fb = FontBuilder(1000, isTTF=True)
    fb.setupGlyphOrder(names)
    fb.setupCharacterMap({ord(c): f"g{ord(c):04X}" for c in chars})
    glyphs = {}
    for name in names:
        pen = TTGlyphPen(None)
        if name not in (".notdef", "g0020"):
            pen.moveTo((60, 0))
            pen.lineTo((60, 700))
            pen.lineTo((540, 700))
            pen.lineTo((540, 0))
            pen.closePath()
        glyphs[name] = pen.glyph()
    fb.setupGlyf(glyphs)
    fb.setupHorizontalMetrics({n: (600, 60) for n in names})
    fb.setupHorizontalHeader(ascent=800, descent=-200)
    fb.setupNameTable({"familyName": "Box", "styleName": "Regular"})
    fb.setupOS2(sTypoAscender=800, sTypoDescender=-200, usWinAscent=800, usWinDescent=200)
    fb.setupPost()
    fb.save(str(path))
    return path


@pytest.fixture
def font(tmp_path) -> pathlib.Path:
    return build_font(tmp_path / "box.ttf")


def words(text: str, t0: float = 0.2, step: float = 0.3) -> list[list]:
    return [
        [w, round(t0 + i * step, 3), round(t0 + i * step + 0.25, 3)]
        for i, w in enumerate(text.split())
    ]


def write_spec(tmp_path, font, scenes, **top) -> pathlib.Path:
    spec = {"fps": 12, "size": [1080, 1440], "frame": [1080, 1920], "fonts": {"sans": font.name}}
    spec.update(top)
    spec["scenes"] = scenes
    path = tmp_path / "spec.json"
    path.write_text(json.dumps(spec), encoding="utf-8")
    return path


def scene(items=(), caption_words=None, duration=3.0, **cap):
    out = {"name": "s1", "duration": duration, "items": list(items)}
    if caption_words is not None:
        out["captions"] = {"words": caption_words, "y": 1200, **cap}
    return out


def problems_of(tmp_path, font, scenes, **top) -> list[str]:
    return ov.problems(ov.load(write_spec(tmp_path, font, scenes, **top)))


PILL = {"kind": "pill", "text": "context rot", "at": 0.5, "until": 2.0, "y": 200}


# ---------- glyph coverage ----------
def test_a_missing_glyph_fails_loudly_and_names_it(tmp_path, font):
    out = problems_of(tmp_path, font, [scene([{**PILL, "text": "fresh Heph ✦"}])])
    assert len(out) == 1 and "no glyph for '✦' U+2726" in out[0]


def test_text_the_font_covers_passes(tmp_path, font):
    assert problems_of(tmp_path, font, [scene([PILL])]) == []


def test_caption_words_are_checked_for_glyphs_too(tmp_path, font):
    out = problems_of(tmp_path, font, [scene(caption_words=words("naïve words"))])
    assert any("captions" in p and "'ï'" in p for p in out)


def test_a_counter_checks_every_digit_it_can_show(tmp_path):
    no_seven = build_font(tmp_path / "no7.ttf", CHARS.replace("7", ""))
    counter = {"kind": "counter", "from": 0, "to": 100, "at": 0.1, "until": 2, "y": 200}
    out = problems_of(tmp_path, no_seven, [scene([counter])])
    assert any("'7'" in p for p in out)


def test_a_drawn_sparkle_icon_needs_no_glyph(tmp_path, font):
    assert (
        problems_of(tmp_path, font, [scene([{**PILL, "text": "fresh Heph", "icon": "sparkle"}])])
        == []
    )


# ---------- the Shorts safe line ----------
def test_an_item_under_the_shorts_overlay_is_refused(tmp_path, font):
    out = problems_of(tmp_path, font, [scene([{**PILL, "y": 1400}])])
    assert any("under the Shorts overlay" in p and "keep above 1320" in p for p in out)


def test_band_offset_counts_toward_the_safe_line(tmp_path, font):
    out = problems_of(tmp_path, font, [scene([{**PILL, "y": 200}])], band_y=440, size=[1080, 1480])
    assert out == []
    out = problems_of(tmp_path, font, [scene([{**PILL, "y": 900}])], band_y=440, size=[1080, 1480])
    assert any("under the Shorts overlay" in p for p in out)


def test_low_captions_are_refused_unless_allowed(tmp_path, font):
    low = scene(caption_words=words("one two three"))
    low["captions"]["y"] = 1340
    assert any("captions: reach" in p for p in problems_of(tmp_path, font, [low]))
    low["captions"]["allow_low"] = True
    assert problems_of(tmp_path, font, [low]) == []


def test_a_slam_is_checked_at_its_largest_visible_frame(tmp_path, font):
    """A slam starts at 2.2x: settled it clears the line, its first frames would not."""
    stamp = {"kind": "stamp", "text": "FIRED", "at": 0.5, "until": 2.0, "motion": "slam"}
    settled_clear = {**stamp, "y": 1200, "motion": "none"}
    assert problems_of(tmp_path, font, [scene([settled_clear])], fps=24) == []
    out = problems_of(tmp_path, font, [scene([{**stamp, "y": 1200}])], fps=24)
    assert any("under the Shorts overlay" in p for p in out)


def test_rotation_counts_toward_the_reach(tmp_path, font):
    tall = {**PILL, "text": "a long label here", "y": 1250, "motion": "none"}
    assert problems_of(tmp_path, font, [scene([tall])]) == []
    out = problems_of(tmp_path, font, [scene([{**tall, "rot": 30}])])
    assert any("under the Shorts overlay" in p for p in out)


def test_a_crumbling_meter_counts_its_falling_cells(tmp_path, font):
    """Its track clears the line; the cells it drops fall about 400 px below it (#537)."""
    meter = {"kind": "meter", "fill": [[0.5, 0], [1.0, 1]], "at": 0.3, "until": 2.8, "y": 1150}
    assert problems_of(tmp_path, font, [scene([meter])]) == []
    out = problems_of(tmp_path, font, [scene([{**meter, "crumble_at": 2.0}])])
    assert any("under the Shorts overlay" in p for p in out)
    late = {**meter, "crumble_at": 2.95}  # the meter is gone before a cell can fall far
    assert problems_of(tmp_path, font, [scene([late])]) == []


def test_an_item_past_the_band_edge_is_refused(tmp_path, font):
    out = problems_of(tmp_path, font, [scene([{**PILL, "x": 950}])])
    assert any("past the 1080x1440 band" in p for p in out)
    assert problems_of(tmp_path, font, [scene([{**PILL, "x": 540}])]) == []


def test_a_caption_phrase_wider_than_the_band_is_refused(tmp_path, font):
    wide = scene(caption_words=words("Wwwwwwww Wwwwwwww Wwwwwwww Wwwwwwww Wwwwwwww"))
    assert any("captions: spans" in p for p in problems_of(tmp_path, font, [wide]))


def test_caption_offset_slices_a_whole_cut_transcript(tmp_path, font):
    stamps = tmp_path / "w.json"
    cut = [("Every", 0.1, 0.4), ("few", 0.5, 0.8), ("An", 10.4, 10.6), ("AI", 10.7, 11.0)]
    stamps.write_text(json.dumps([{"word": w, "start": s, "end": e} for w, s, e in cut]))
    s2 = {**scene(caption_words="w.json", offset=10.2), "name": "s2"}
    spec = ov.load(write_spec(tmp_path, font, [s2]))
    got = [(w, round(s, 2), round(e, 2)) for w, s, e in spec.scenes[0].words]
    assert got == [("An", 0.2, 0.4), ("AI", 0.5, 0.8)]


def test_a_whole_cut_transcript_without_an_offset_is_refused(tmp_path, font):
    late = [["Every", 0.1, 0.4], ["AI", 10.7, 11.0]]
    with pytest.raises(ov.SpecError, match="ends after the scene"):
        ov.load(write_spec(tmp_path, font, [scene(caption_words=late)]))


@pytest.mark.parametrize(
    ("item", "top"),
    [
        ({"kind": "stamp", "text": "FIRED", "at": 0.5, "until": 2, "motion": "slam", "y": 30}, {}),
        ({**PILL, "y": 380, "motion": "none"}, {"size": [1080, 400], "frame": [1920, 1080]}),
    ],
)
def test_an_item_past_the_band_top_or_bottom_is_refused(tmp_path, font, item, top):
    out = problems_of(tmp_path, font, [scene([item])], fps=24, **top)
    assert any("past the" in p and "band" in p for p in out)


def test_captions_past_the_band_bottom_are_refused(tmp_path, font):
    low = scene(caption_words=words("one two"), allow_low=True)
    low["captions"]["y"] = 1430
    assert any("captions: spans" in p for p in problems_of(tmp_path, font, [low]))


def test_captions_past_the_band_top_are_refused(tmp_path, font):
    high = scene(caption_words=words("one two"))
    high["captions"]["y"] = 10
    assert any("captions: spans" in p for p in problems_of(tmp_path, font, [high]))


@pytest.mark.parametrize(
    "scenes",
    [
        [{**scene(), "captions": ["x"]}],
        ["s1"],
        [{**scene(), "items": {"kind": "pill"}}],
        [{**scene(), "items": ["x"]}],
    ],
)
def test_wrong_shapes_report_instead_of_a_traceback(tmp_path, font, capsys, scenes):
    assert ov.main(["--check", str(write_spec(tmp_path, font, scenes))]) == 1
    assert "must be" in capsys.readouterr().err


@pytest.mark.parametrize(
    "bad",
    [
        "[]",
        '{"fonts": ["a.ttf"], "scenes": []}',
        '{"fonts": {"sans": "box.ttf"}, "size": "1080x1440", "scenes": []}',
    ],
)
def test_a_malformed_spec_reports_instead_of_a_traceback(tmp_path, font, capsys, bad):
    spec = tmp_path / "bad.json"
    spec.write_text(bad, encoding="utf-8")
    assert ov.main(["--check", str(spec)]) == 1
    assert "must be" in capsys.readouterr().err


def test_scene_names_differing_only_in_case_are_refused(tmp_path, font):
    with pytest.raises(ov.SpecError, match="unique"):
        ov.load(write_spec(tmp_path, font, [scene([PILL]), {**scene([PILL]), "name": "S1"}]))


@pytest.mark.parametrize(
    ("patch", "message"),
    [({"bg": "red"}, "colour"), ({"y": "high"}, "")],
)
def test_bad_values_report_instead_of_a_traceback(tmp_path, font, capsys, patch, message):
    spec = write_spec(tmp_path, font, [scene([{**PILL, **patch}])])
    assert ov.main(["--check", str(spec)]) == 1
    assert message in capsys.readouterr().err


def test_a_landscape_frame_has_no_shorts_line(tmp_path, font):
    out = problems_of(
        tmp_path, font, [scene([{**PILL, "y": 1000}])], frame=[1920, 1080], size=[1920, 1080]
    )
    assert out == []


def test_a_band_that_does_not_fit_the_frame_is_refused(tmp_path, font):
    out = problems_of(tmp_path, font, [scene([PILL])], band_y=600)
    assert any("does not fit" in p for p in out)


# ---------- word captions: one lit word, no overlapping phrases ----------
def caption_scene(tmp_path, font, text, step=0.3, **cap):
    spec = ov.load(
        write_spec(
            tmp_path, font, [scene(caption_words=words(text, step=step), duration=20, **cap)]
        )
    )
    return spec, spec.scenes[0]


@pytest.mark.parametrize("step", [0.05, 0.12, 0.3, 0.9])
def test_at_most_one_phrase_is_on_screen_at_any_time(tmp_path, font, step):
    text = "Every few hours, I fire my AI manager, Heph. Not because he's bad at his job... because"
    _, sc = caption_scene(tmp_path, font, text, step=step)
    windows = ov.caption_windows(sc)
    for (_, end, _), (start, _, _) in itertools.pairwise(windows):
        assert end < start
    for i in range(0, 2000):
        t = i / 100
        assert sum(t0 <= t <= t1 for t0, t1, _ in windows) <= 1


def test_exactly_one_word_is_lit_once_a_phrase_has_started():
    ph = [("one", 1.0, 1.2), ("two", 1.1, 1.5), ("three", 1.6, 1.9)]  # stamps that overlap
    assert ov.lit_word(ph, 0.9) == -1
    assert ov.lit_word(ph, 1.15) == 1  # overlapping stamps: only the latest started word
    assert ov.lit_word(ph, 1.58) == 2
    assert ov.lit_word(ph, 5.0) == 2


def test_phrases_break_at_punctuation_and_at_max_words():
    ws = [(w, i, i + 0.5) for i, w in enumerate("a b c, d e f g h i".split())]
    got = [" ".join(w for w, _, _ in ph) for ph in ov.phrases(ws, 4)]
    assert got == ["a b c,", "d e f g", "h i"]


def test_a_caption_gap_that_would_overlap_is_refused(tmp_path, font):
    with pytest.raises(ov.SpecError, match="gap must exceed"):
        caption_scene(tmp_path, font, "a b", gap=0.05)


def test_caption_words_out_of_order_are_refused(tmp_path, font):
    bad = [["b", 1.0, 1.2], ["a", 0.5, 0.7]]
    with pytest.raises(ov.SpecError, match="starts before"):
        ov.load(write_spec(tmp_path, font, [scene(caption_words=bad)]))


def test_caption_words_load_from_a_transcript_gate_file(tmp_path, font):
    stamps = tmp_path / "w.json"
    stamps.write_text(json.dumps([{"word": "Hi", "start": 0.1, "end": 0.3}]), encoding="utf-8")
    spec = ov.load(write_spec(tmp_path, font, [scene(caption_words="w.json")]))
    assert spec.scenes[0].words == [("Hi", 0.1, 0.3)]


# ---------- spec errors ----------
@pytest.mark.parametrize(
    ("item", "message"),
    [
        ({**PILL, "kind": "banner"}, "kind must be one of"),
        ({**PILL, "at": 2.5, "until": 2.0}, "needs 0 <= at < until"),
        ({**PILL, "until": 9}, "needs 0 <= at < until"),
        ({**PILL, "motion": "spin"}, "motion must be one of"),
        ({**PILL, "font": "serif"}, "font 'serif' is not in fonts"),
        ({"kind": "pill", "at": 0, "until": 1, "y": 1}, "needs 'text'"),
        ({**PILL, "icon": "heart"}, "'icon' works on a pill"),
        ({"kind": "meter", "at": 0, "until": 1, "y": 1, "fill": []}, "'fill' must be"),
        ({"kind": "note", "lines": "one", "at": 0, "until": 1, "y": 1}, "'lines' must be a list"),
    ],
)
def test_bad_items_are_refused_by_name(tmp_path, font, item, message):
    with pytest.raises(ov.SpecError, match=message):
        ov.load(write_spec(tmp_path, font, [scene([item])]))


def test_a_scene_name_cannot_escape_the_output_folder(tmp_path, font):
    with pytest.raises(ov.SpecError, match="plain folder name"):
        ov.load(write_spec(tmp_path, font, [{**scene(), "name": "../x"}]))


def test_a_note_reveal_needs_one_time_per_word(tmp_path, font):
    note = {"kind": "note", "lines": ["one two"], "reveal": [0.5], "at": 0, "until": 2, "y": 300}
    assert any(
        "reveal has 1 times for 2 words" in p for p in problems_of(tmp_path, font, [scene([note])])
    )


@pytest.mark.parametrize("value", ["#fff", "red", [1, 2], [0, 0, 300]])
def test_bad_colours_are_refused(value):
    with pytest.raises(ov.SpecError):
        ov.color(value)


def test_colours():
    assert ov.color("#102030") == (16, 32, 48, 255)
    assert ov.color("#10203040") == (16, 32, 48, 64)
    assert ov.color([1, 2, 3]) == (1, 2, 3, 255)


# ---------- rendering ----------
ALL_KINDS = [
    {
        "kind": "stamp",
        "text": "FIRED",
        "at": 0.2,
        "until": 1.0,
        "y": 200,
        "motion": "slam",
        "rot": -8,
    },
    {**PILL, "icon": "sparkle"},
    {
        "kind": "meter",
        "fill": [[0.5, 0], [1.5, 1]],
        "crumble_at": 2.0,
        "at": 0.3,
        "until": 2.8,
        "y": 300,
    },
    {
        "kind": "counter",
        "from": 0,
        "to": 300000,
        "step": 1000,
        "format": "{n:,} tokens",
        "count": [0.5, 1.5],
        "at": 0.4,
        "until": 2.5,
        "y": 500,
    },
    {
        "kind": "note",
        "lines": ["START HERE"],
        "at": 1.0,
        "until": 2.5,
        "y": 700,
        "motion": "slap",
        "rot": -4,
    },
    {
        "kind": "note",
        "lines": ["What would", "your AI write?"],
        "reveal": [1, 1.2, 1.4, 1.6, 1.8],
        "at": 0.9,
        "until": 2.9,
        "y": 900,
        "motion": "fade",
    },
]


def test_every_kind_renders_rgba_frames_of_the_band_size(tmp_path, font, capsys):
    spec = write_spec(
        tmp_path, font, [scene(ALL_KINDS, words("So once Heph passes 300,000 tokens,"))]
    )
    out = tmp_path / "out"
    assert ov.main([str(spec), str(out)]) == 0
    frames = sorted((out / "s1").glob("*.png"))
    assert len(frames) == 36  # 3 s at 12 fps
    assert "s1: 36 frames at 12 fps" in capsys.readouterr().out
    first, busy = Image.open(frames[0]), Image.open(frames[14])
    assert first.mode == "RGBA" and first.size == (1080, 1440)
    assert first.getbbox() is None  # nothing on screen at 0 s
    assert busy.getbbox() is not None


def test_rendering_is_deterministic(tmp_path, font):
    spec = write_spec(tmp_path, font, [scene(ALL_KINDS, words("one two three"))])
    ov.main([str(spec), str(tmp_path / "a")])
    ov.main([str(spec), str(tmp_path / "b")])
    for a in sorted((tmp_path / "a" / "s1").glob("*.png")):
        assert a.read_bytes() == (tmp_path / "b" / "s1" / a.name).read_bytes()


def test_a_rerender_with_a_shorter_scene_removes_stale_frames(tmp_path, font):
    out = tmp_path / "out"
    ov.main([str(write_spec(tmp_path, font, [scene([PILL], duration=3.0)])), str(out)])
    ov.main([str(write_spec(tmp_path, font, [scene([PILL], duration=2.0)])), str(out)])
    assert len(list((out / "s1").glob("*.png"))) == 24


def test_a_rerender_spares_every_file_that_is_not_a_frame(tmp_path, font):
    out = tmp_path / "out"
    keep = {"cover.png": b"c", "00001.png": b"x", "notes.txt": b"n", "0001a.png": b"a"}
    (out / "s1").mkdir(parents=True)
    for name, data in keep.items():
        (out / "s1" / name).write_bytes(data)
    (out / "s1" / "0099.png").write_bytes(b"stale frame")
    assert ov.main([str(write_spec(tmp_path, font, [scene([PILL], duration=2.5)])), str(out)]) == 0
    for name, data in keep.items():
        assert (out / "s1" / name).read_bytes() == data
    assert not (out / "s1" / "0099.png").exists()


@pytest.mark.parametrize(("fps", "duration"), [(0, 3.0), (-24, 3.0), (24, 0.01), (24, 500.0)])
def test_a_scene_that_gives_no_frames_or_too_many_is_refused(tmp_path, font, fps, duration):
    with pytest.raises(ov.SpecError, match="fps"):
        ov.load(write_spec(tmp_path, font, [scene([], duration=duration)], fps=fps))


def test_a_fractional_frame_rate_is_kept(tmp_path, font):
    spec = ov.load(write_spec(tmp_path, font, [scene([PILL])], fps=29.97))
    assert spec.fps == 29.97


def test_an_offset_that_slices_out_every_word_is_refused(tmp_path, font):
    with pytest.raises(ov.SpecError, match="no word starts"):
        ov.load(write_spec(tmp_path, font, [scene(caption_words=words("a b"), offset=30000)]))


def test_a_slam_off_the_frame_grid_is_measured_at_its_drawn_frames(tmp_path, font):
    """at=1.015 is between frames; the first drawn frame is the largest, and it is measured."""
    stamp = {
        "kind": "stamp",
        "text": "FIRED",
        "at": 1.015,
        "until": 2.5,
        "motion": "slam",
        "y": 200,
    }
    spec = ov.load(write_spec(tmp_path, font, [scene([stamp])], fps=24))
    left, _, _right, _ = ov.item_box(spec, 0, 0)
    drawn = [ov.render_frame(spec, 0, i / 24).getbbox() for i in range(25, 40)]
    lefts = [b[0] for b in drawn if b]
    assert lefts and left <= min(lefts) + 2


def test_the_counter_never_changes_width_as_it_counts(tmp_path, font):
    counter = {
        "kind": "counter",
        "from": 0,
        "to": 300000,
        "format": "{n:,} tokens",
        "count": [0.5, 1.5],
        "at": 0.4,
        "until": 2.5,
        "y": 500,
    }
    spec = ov.load(write_spec(tmp_path, font, [scene([counter])]))
    widths = {ov.sprite_at(spec, 0, 0, t / 10).width for t in range(4, 26)}
    assert len(widths) == 1


def test_a_failing_spec_draws_nothing(tmp_path, font):
    spec = write_spec(tmp_path, font, [scene([{**PILL, "text": "✦"}])])
    assert ov.main([str(spec), str(tmp_path / "out")]) == 1
    assert not (tmp_path / "out").exists()


def test_check_mode_and_usage(tmp_path, font, capsys):
    spec = write_spec(tmp_path, font, [scene([PILL])])
    assert ov.main(["--check", str(spec)]) == 0
    assert ov.main([]) == 2
    assert ov.main([str(spec), str(tmp_path / "o"), "nope"]) == 2
    assert ov.main([str(tmp_path / "missing.json"), str(tmp_path / "o")]) == 1


def test_only_named_scenes_render(tmp_path, font):
    scenes = [scene([PILL]), {**scene([PILL]), "name": "s2"}]
    out = tmp_path / "out"
    assert ov.main([str(write_spec(tmp_path, font, scenes)), str(out), "s2"]) == 0
    assert not (out / "s1").exists() and (out / "s2").is_dir()


def test_each_band_carries_its_fps_and_corner_for_assemble(tmp_path, font):
    """assemble.py reads band.json, so fps and band_y are never typed again (#537)."""
    spec = write_spec(tmp_path, font, [scene([PILL], duration=2.0)], band_y=240)
    out = tmp_path / "out"
    assert ov.main([str(spec), str(out)]) == 0
    meta = json.loads((out / "s1" / "band.json").read_text())
    assert meta == {"fps": 12.0, "x": 0, "y": 240, "frames": 24}
    asm_spec = importlib.util.spec_from_file_location(
        "vids_assemble_for_overlay", SCRIPT.parent / "assemble.py"
    )
    assert asm_spec and asm_spec.loader
    asm = importlib.util.module_from_spec(asm_spec)
    sys.modules[asm_spec.name] = asm
    asm_spec.loader.exec_module(asm)
    layer = asm.parse_band(f"{out / 's1'}@1.5", None)
    assert (layer.fps, layer.x, layer.y, layer.end) == (12.0, 0, 240, 3.5)
