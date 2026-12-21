"""graphe:vids `check_script.py`: the Vids script lint, one rule per test."""

# ruff: noqa: RUF001  # segment spans use an en dash, as the lint expects
from __future__ import annotations

import importlib.util
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location(
    "vids_check_script",
    ROOT / "plugins" / "graphe" / "skills" / "vids" / "scripts" / "check_script.py",
)
assert _spec and _spec.loader
cs = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = cs  # a dataclass looks its module up here
_spec.loader.exec_module(cs)


def segment(n: int, span: str, spoken: str = "Short line.", extra: str = "") -> str:
    return (
        f"### Segment {n} ({span}): Title\n"
        "- **Environment & Lighting:** a desert ramp at sunset, close-up.\n"
        "- **Avatar (Wardrobe & Physicality):** orange jersey, black shorts, helmet.\n"
        "- **Visual Overlay:** None.\n"
        f'- **Spoken Script:** "{spoken}"\n'
        f"- **Vocal Direction:** flat and dry.{extra}\n"
    )


def messages(text: str) -> list[str]:
    return [m for _, m in cs.check(text)]


def test_a_clean_two_segment_script_passes():
    assert cs.check(segment(1, "0:00 – 0:12") + segment(2, "0:12 – 0:24")) == []


def test_a_script_with_no_segments_is_refused():
    assert messages("# Title\nno segments here\n")


def test_a_heading_without_a_span_is_flagged():
    assert any("span" in m for m in messages(segment(1, "soon")))


def test_a_clip_longer_than_the_cap_is_flagged():
    assert any("a clip is 1 to" in m for m in messages(segment(1, "0:00 – 0:20")))


def test_a_backwards_span_is_flagged_once_and_not_timed():
    out = messages(segment(1, "0:20 – 0:10"))
    assert any("runs backwards" in m for m in out)
    assert not any("-" in m.split(";")[0] for m in out if "segment runs" in m)
    assert not any("spoken line needs" in m for m in out)


def test_a_spoken_line_too_long_for_its_clip_is_flagged():
    long_line = " ".join(["word"] * 60)
    assert any("spoken line needs" in m for m in messages(segment(1, "0:00 – 0:15", long_line)))


def test_a_gap_between_segments_is_flagged():
    out = messages(segment(1, "0:00 – 0:10") + segment(2, "0:12 – 0:20"))
    assert any("but the one before ends" in m for m in out)


def test_a_direction_inside_the_quotes_is_flagged():
    assert any(
        "[direction]" in m for m in messages(segment(1, "0:00 – 0:10", "Hi [smiles] there."))
    )


def test_a_second_quoted_span_in_the_spoken_line_is_flagged():
    text = segment(1, "0:00 – 0:10").replace('"Short line."', '"Short line." and "again."')
    assert any("exactly one double-quoted span" in m for m in messages(text))


def test_double_quotes_in_another_field_are_flagged():
    out = messages(segment(1, "0:00 – 0:10", extra=' Then say "again".'))
    assert any("double quotes in Vocal Direction" in m for m in out)


def test_double_quotes_on_a_loose_line_are_flagged():
    text = segment(1, "0:00 – 0:10").replace(
        "): Title\n", '): Title\nA stray note with "quotes".\n'
    )
    assert any("outside the spoken line" in m for m in messages(text))


def test_double_quotes_in_the_heading_are_flagged():
    text = segment(1, "0:00 – 0:10").replace("Title", '"Title"')
    assert any("in the heading" in m for m in messages(text))


def test_a_pointer_to_another_segment_is_flagged():
    text = segment(1, "0:00 – 0:10").replace("a desert ramp at sunset", "same as Segment 2")
    assert any("points elsewhere" in m for m in messages(text))


def test_a_gesture_time_outside_its_segment_is_flagged():
    text = segment(1, "0:00 – 0:10").replace("helmet.", "helmet. At 0:14, waves.")
    assert any("falls outside this segment" in m for m in messages(text))


def test_a_gesture_time_inside_its_segment_passes():
    text = segment(1, "0:00 – 0:10").replace("helmet.", "helmet. At 0:04, waves.")
    assert cs.check(text) == []


def test_a_lookalike_heading_is_flagged():
    text = segment(1, "0:00 – 0:10") + "## Clip 2 (0:10 – 0:20): Next\n"
    assert any("looks like a segment heading" in m for m in messages(text))


def test_the_timing_is_150_words_a_minute_with_a_second_to_spare():
    fits = " ".join(["word"] * 35)  # 14.0 s at 150 wpm, inside 15 - 1
    over = " ".join(["word"] * 36)  # 14.4 s
    assert not any("spoken line needs" in m for m in messages(segment(1, "0:00 – 0:15", fits)))
    assert any("spoken line needs" in m for m in messages(segment(1, "0:00 – 0:15", over)))


@pytest.mark.parametrize(
    "field",
    [
        "Environment & Lighting",
        "Avatar (Wardrobe & Physicality)",
        "Visual Overlay",
        "Spoken Script",
        "Vocal Direction",
    ],
)
def test_a_missing_field_is_flagged(field):
    lines = [
        ln
        for ln in segment(1, "0:00 – 0:10").splitlines(keepends=True)
        if f"**{field}:**" not in ln
    ]
    assert any(f"missing {field}" in m for m in messages("".join(lines)))


def test_segment_one_may_restart_the_clock_under_a_new_version_heading():
    long_cut = "## Long version\n\n" + segment(1, "0:00 – 0:10") + segment(2, "0:10 – 0:20")
    short_cut = "## Short\n\n" + segment(1, "0:00 – 0:12").replace("Segment 1", "Segment S1")
    assert cs.check(long_cut + short_cut) == []
    assert cs.versions(long_cut + short_cut) == ["Long version", "Short"]


@pytest.mark.parametrize("heading", ["# Short", "### Short", ""])
def test_a_cut_without_a_level_two_heading_is_refused(heading):
    long_cut = "## Long version\n\n" + segment(1, "0:00 – 0:10") + segment(2, "0:10 – 0:20")
    short_cut = f"{heading}\n\n" + segment(1, "0:00 – 0:12").replace("Segment 1", "Segment S1")
    assert any("should be 3" in m for m in messages(long_cut + short_cut))


def test_a_pasted_duplicate_segment_number_is_refused():
    text = segment(1, "0:00 – 0:10") + segment(2, "0:10 – 0:20") + segment(2, "0:20 – 0:30")
    assert any("segment 2 in the script should be 3" in m for m in messages(text))


def test_a_version_name_used_twice_is_refused():
    one = "## Short\n\n" + segment(1, "0:00 – 0:10")
    assert any("appears twice" in m for m in messages(one + one))


def test_an_exact_version_name_wins_over_a_longer_one():
    text = "## Short\n\n" + segment(1, "0:00 – 0:10") + "## Short B\n\n" + segment(1, "0:00 – 0:10")
    assert [s.version for s in cs.in_version(text, "short")] == ["Short"]


def test_a_key_term_no_line_says_is_refused():
    text = "Key terms: 'context rot'\n\n" + segment(1, "0:00 – 0:12", "Nothing about it.")
    assert any("key term 'context rot' is in no spoken line" in m for m in messages(text))


def test_a_key_terms_line_outside_the_header_is_refused():
    text = (
        segment(1, "0:00 – 0:12", "context rot here.") + "\n## Notes\n\nKey terms: 'context rot'\n"
    )
    assert any("belongs in the header" in m for m in messages(text))


def test_main_needs_a_path(capsys):
    assert cs.main([]) == 2
    assert "usage" in capsys.readouterr().err


def test_main_reports_a_missing_file(tmp_path):
    assert cs.main([str(tmp_path / "nope.md")]) == 1


@pytest.mark.parametrize("data", [b"\xff\xfe\x00bad", b"caf\xe9"])
def test_main_reports_non_utf8_without_a_traceback(tmp_path, capsys, data):
    p = tmp_path / "bad.md"
    p.write_bytes(data)
    assert cs.main([str(p)]) == 1
    assert "not UTF-8" in capsys.readouterr().err


def test_main_passes_a_clean_file(tmp_path, capsys):
    p = tmp_path / "ok.md"
    p.write_text(segment(1, "0:00 – 0:12"), encoding="utf-8")
    assert cs.main([str(p)]) == 0
    assert "ok" in capsys.readouterr().out


def test_a_number_is_timed_one_slot_per_two_digits():
    assert cs.spoken_seconds("2025") == cs.spoken_seconds("twenty twenty-five")


# ---------- --prompt: a paste-ready prompt with clip-relative times ----------
TIMED_SEGMENT = (
    "### Segment S2 (0:12 – 0:24): Second\n"
    "- **Environment & Lighting:** a desert ramp at sunset, close-up.\n"
    "- **Avatar (Wardrobe & Physicality):** orange jersey. At 0:14, waves. At 0:20, nods.\n"
    "- **Visual Overlay:** At 0:15, a caption 'hi'.\n"
    '- **Spoken Script:** "Second line."\n'
    "- **Vocal Direction:** flat.\n"
)


def test_prompt_makes_every_gesture_time_clip_relative():
    seg = cs.find_segment(segment(1, "0:00 – 0:12") + TIMED_SEGMENT, "S2")
    assert seg is not None
    text = cs.prompt(seg)
    assert "At 0:02, waves. At 0:08, nods." in text
    assert "0:14" not in text and "0:20" not in text


def test_prompt_lists_the_fields_in_order_and_the_spoken_line_verbatim():
    seg = cs.find_segment(segment(1, "0:00 – 0:12") + TIMED_SEGMENT, "2")
    assert seg is not None
    labels = [ln.split(":", 1)[0] for ln in cs.prompt(seg).splitlines()]
    sent = [f for f in cs.FIELDS if f != "Visual Overlay"]
    assert labels == [*sent[:2], "Shot", "Screen", "Sound", "Speech", *sent[2:]]
    assert 'Spoken Script: "Second line."' in cs.prompt(seg)


def test_prompt_never_sends_overlay_text_to_the_generator():
    seg = cs.find_segment(segment(1, "0:00 – 0:12") + TIMED_SEGMENT, "S2")
    assert seg is not None
    text = cs.prompt(seg)
    assert "Overlay" not in text and "'hi'" not in text
    assert "one continuous shot" in text and "no music" in text
    assert text.count('"') == 2  # only the spoken line is quoted, so only it is voiced


# ---------- looks: a set or outfit described once in the header ----------
DESK = "- **{desk}:** A tidy oak desk under one amber lamp.\n"


def looked(header: str = DESK, use: str = "{desk} Close-up.", spoken: str = "Short line.") -> str:
    return (
        header
        + "\n"
        + segment(1, "0:00 – 0:12", spoken).replace("a desert ramp at sunset, close-up.", use)
    )


def test_a_look_is_written_out_in_full_in_the_prompt(tmp_path, capsys):
    assert messages(looked()) == []
    p = tmp_path / "s.md"
    p.write_text(looked(), encoding="utf-8")
    assert cs.main(["--prompt", "S1", str(p)]) == 0
    out = capsys.readouterr().out
    assert "Lighting: A tidy oak desk under one amber lamp. Close-up." in out
    assert "{" not in out


@pytest.mark.parametrize("use", ["{desk}. Close-up.", "Close-up. {desk}."])
def test_a_look_before_a_full_stop_ends_its_sentence_once(use):
    text = looked(use=use)
    assert "lamp.." not in cs.prompt(cs.segments(text)[0], cs.looks(text))


def test_a_look_works_in_the_avatar_field_too():
    text = "- **{outfit}:** A grey wool sweater.\n\n" + segment(1, "0:00 – 0:12").replace(
        "orange jersey, black shorts, helmet.", "{outfit} At 0:03, nods."
    )
    assert messages(text) == []
    assert "A grey wool sweater. At 0:03, nods." in cs.prompt(cs.segments(text)[0], cs.looks(text))


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        (looked(header=""), "no look {desk}"),
        (looked(use="{Desk} {desk}"), "no look {Desk}"),
        (looked(use="a ramp."), "no segment uses the look {desk}"),
        (looked(header=DESK + DESK), "already defined on line 1"),
        (looked(header="- **{desk}:**\n"), "has no description"),
        (looked(header='- **{desk}:** A sign says "hi".\n'), "double quotes in the look"),
        (looked(header="- **{desk}:** A desk in {room}.\n"), "has a brace in it"),
        (looked(header="- **{desk}:** A desk. At 0:03, dims.\n"), "has a gesture time"),
        (looked(header="- **{desk}:** A desk, same as before.\n"), "points elsewhere"),
        (looked(header="**{desk}:** A desk.\n"), "write a look as"),
        (looked(header="- **{My Desk}:** A desk.\n" + DESK), "write a look as"),
        (looked(header=DESK + "with a lamp.\n"), "a look is one line"),
        (looked(spoken="At my {desk} now."), "set or avatar field only"),
        ("## Long version\n" + looked(), "belongs in the header"),
        (looked(header=DESK + "  - A blue mug.\n"), "a look is one line"),
        (looked(header=DESK + "\n  A blue mug.\n"), "a look is one line"),
        (looked(header="- **{desk}:** A desk {old.\n"), "has a brace in it"),
        (looked(header=DESK + "three things: a mug.\n"), "a look is one line"),
        (looked(header=DESK + "16:9 framing.\n"), "a look is one line"),
        (looked(header=DESK + "— a mug.\n"), "a look is one line"),
        (looked(header=DESK + "**warm** light.\n"), "a look is one line"),
        (looked(header=DESK + "- a blue mug.\n"), "a look is one line"),
        (looked(header="- **{desk}:** A tidy desk with\n"), "must end its sentence"),
        (looked(use="{{desk}} Night."), "stray brace"),
        (looked(use="{desk} Then {desk Night."), "stray brace"),
        (looked(use="{desk} Then {de\n  sk}."), "stray brace"),
        (looked(spoken="Short {warm line."), "stray brace"),
        (looked(use="{desk}, close-up."), "sentence of its own"),
        (looked(use="Seated at {desk} at night."), "sentence of its own"),
        (looked(use="({desk})."), "sentence of its own"),
        (looked(use="**{desk}**."), "sentence of its own"),
    ],
)
def test_a_bad_look_is_refused(text, problem):
    assert any(problem in m for m in messages(text)), messages(text)


@pytest.mark.parametrize(
    "after",
    [
        "Key terms: 'short line'\n",
        "**Sources:** x\n",
        "> note\n",
        "---\n",
        "\nPlain words.\n",
        "Sources, read today: x\n",
        "- **Sources:** x\n",
        "- Palette: amber.\n",
        "\n- a bullet\n",
    ],
)
def test_a_header_line_right_after_a_look_is_not_part_of_it(after):
    assert messages(looked(header=DESK + after)) == []


@pytest.mark.parametrize(
    ("body", "use", "shown"),
    [
        ("A tidy desk.", "{desk}. Close-up.", "A tidy desk. Close-up."),
        ("A desk.", "(Night.) {desk}", "(Night.) A desk."),
        ("A desk.", "Night… {desk}", "Night… A desk."),
        ("A desk!", "Night. {desk}.", "Night. A desk!"),
        ("A desk.", "{desk} {desk}", "A desk. A desk."),
    ],
)
def test_a_look_reads_as_a_sentence_wherever_it_lands(body, use, shown):
    text = looked(header=f"- **{{desk}}:** {body}\n", use=use)
    assert messages(text) == []
    first = cs.prompt(cs.segments(text)[0], cs.looks(text)).splitlines()[0]
    assert first == f"Environment & Lighting: {shown}"


def test_a_note_between_segments_is_not_part_of_the_last_field():
    text = segment(1, "0:00 – 0:12") + "\n*Screen insert A: the whole day.*\n\n"
    text += segment(2, "0:12 – 0:24")
    assert messages(text) == []
    assert "insert" not in cs.prompt(cs.segments(text)[0])
    quoted = text.replace("the whole day", 'the "whole" day')
    assert any("double quotes outside" in m for m in messages(quoted))


@pytest.mark.parametrize(
    "note",
    ["*Screen insert A: the whole day,\nrivers flowing. Music only.*", "> a note", "---"],
)
def test_a_whole_marked_note_stays_out_of_the_prompt(note):
    text = segment(1, "0:00 – 0:12") + f"\n{note}\n\n" + segment(2, "0:12 – 0:24")
    assert messages(text) == []
    assert cs.prompt(cs.segments(text)[0]).endswith("Vocal Direction: flat and dry.")


@pytest.mark.parametrize(
    "lost",
    ["At 0:03, waves.", "- At 0:03, waves\n- At 0:06, nods", "**Bold** words.", "*Slowly* on it."],
)
def test_text_that_falls_out_of_a_field_is_refused(lost):
    text = segment(1, "0:00 – 0:12").replace("helmet.\n", f"helmet.\n\n{lost}\n\n")
    assert [m for m in messages(text) if "in no field" in m], messages(text)
    before = segment(1, "0:00 – 0:12").replace("Title\n", f"Title\n{lost}\n")
    assert [m for m in messages(before) if "in no field" in m]
    after = segment(1, "0:00 – 0:12") + f"\n{lost}\n"
    assert [m for m in messages(after) if "in no field" in m]


@pytest.mark.parametrize(
    "note", ["*Insert A: the wall.*", "*note **bold** here*", "_see file_name_", "> hm", "***"]
)
def test_a_note_right_under_a_field_is_refused_not_guessed_at(note):
    text = segment(1, "0:00 – 0:12").replace("helmet.\n", f"helmet.\n{note}\nAt 0:04, waves.\n")
    assert len([m for m in messages(text) if "in no field" in m]) == 1


@pytest.mark.parametrize("note", ["*note*", "*a long\nnote*", "> quoted", "| a | b |"])
def test_text_right_after_a_note_is_refused_not_dropped(note):
    text = segment(1, "0:00 – 0:12").replace("helmet.\n", f"helmet.\n\n{note}\n  waves.\n")
    assert [m for m in messages(text) if "in no field" in m]


@pytest.mark.parametrize("note", ["<!-- cut\nit -->", "\n> a\n> b", "\n| a |\n| b |"])
def test_a_comment_or_a_longer_note_stays_out_of_the_prompt(note):
    text = segment(1, "0:00 – 0:12") + f"{note}\n\n" + segment(2, "0:12 – 0:24")
    assert messages(text) == []
    assert cs.prompt(cs.segments(text)[0]).endswith("Vocal Direction: flat and dry.")


@pytest.mark.parametrize(
    "note", ["  *Insert A.*", "  > hm", "  | a |", "*Insert A,\nthe\nwall.* Waves."]
)
def test_an_indented_or_half_closed_note_is_refused(note):
    text = segment(1, "0:00 – 0:12") + f"\n{note}\n"
    assert len([m for m in messages(text) if "in no field" in m]) == 1


def test_a_note_may_sit_above_the_first_field():
    text = segment(1, "0:00 – 0:12").replace("Title\n", "Title\n*A note.*\n\n")
    assert messages(text) == []


def test_a_commented_out_take_is_not_the_spoken_line():
    old = '<!-- first try:\n- **Spoken Script:** "Old line."\n-->\n- **Spoken Script:**'
    text = segment(1, "0:00 – 0:12").replace("- **Spoken Script:**", old)
    assert messages(text) == []
    assert cs.spoken_lines(text) == [(1, "Short line.")]


def test_a_comment_keeps_later_line_numbers():
    text = "<!-- a\nb\n-->\n" + segment(1, "0:00 – 0:20")
    assert [n for n, m in cs.check(text) if "a clip is 1 to" in m] == [4]


def test_a_commented_out_look_is_no_look():
    text = looked(header=f"<!--\n{DESK}-->\n")
    assert cs.looks(text) == {}
    assert any("no look {desk}" in m for m in messages(text))
    assert messages(looked(header=f"<!--\n{DESK}-->\n{DESK}")) == []


@pytest.mark.parametrize(
    ("extra", "problem"),
    [
        ("- **Camera:** locked off.\n", "'Camera' is not one of the five fields"),
        ("- **Physicality:** nods.\n", "is a second Avatar"),
    ],
)
def test_a_field_the_prompt_would_drop_is_refused(extra, problem):
    assert any(problem in m for m in messages(segment(1, "0:00 – 0:12") + extra))


def test_an_overlay_may_start_a_line_with_a_brace():
    text = segment(1, "0:00 – 0:12").replace("Overlay:** None.", "Overlay:** a counter\n  {n}: up.")
    assert messages(text) == []


def test_an_indented_line_after_a_blank_one_still_belongs_to_its_field():
    text = segment(1, "0:00 – 0:12").replace(':** "Short line."', ':**\n\n  "Short line."')
    assert messages(text) == []
    assert '"Short line."' in cs.prompt(cs.segments(text)[0])


def test_braces_that_name_no_look_are_left_alone_outside_the_looked_fields():
    text = segment(1, "0:00 – 0:12").replace("Overlay:** None.", "Overlay:** a pill '{x}'.")
    assert messages(text) == []


def test_prompt_refuses_a_script_that_fails_the_lint(tmp_path, capsys):
    p = tmp_path / "s.md"
    p.write_text(segment(1, "0:00 – 0:20"), encoding="utf-8")
    assert cs.main(["--prompt", "1", str(p)]) == 1
    out = capsys.readouterr()
    assert "fix the script" in out.err and out.out == ""


def test_prompt_names_a_missing_segment(tmp_path, capsys):
    p = tmp_path / "s.md"
    p.write_text(segment(1, "0:00 – 0:12"), encoding="utf-8")
    assert cs.main(["--prompt", "S9", str(p)]) == 1
    assert "no segment S9" in capsys.readouterr().err


def test_prompt_prints_through_the_cli(tmp_path, capsys):
    p = tmp_path / "s.md"
    p.write_text(segment(1, "0:00 – 0:12") + TIMED_SEGMENT, encoding="utf-8")
    assert cs.main(["--prompt", "s2", str(p)]) == 0
    assert "At 0:02, waves." in capsys.readouterr().out


def test_prompt_needs_a_segment_and_a_file(capsys):
    assert cs.main(["--prompt", "S1"]) == 2


def test_spoken_lines_keeps_script_order_and_numbers():
    text = segment(1, "0:00 – 0:12", "First line.") + TIMED_SEGMENT
    assert cs.spoken_lines(text) == [(1, "First line."), (2, "Second line.")]


@pytest.mark.parametrize(
    ("text", "n"), [("2", 2), ("S2", 2), ("s02", 2), (" S12 ", 12), ("x", None), ("", None)]
)
def test_segment_numbers_read_every_spelling(text, n):
    assert cs.segment_number(text) == n


def test_prompt_leaves_a_time_in_the_spoken_line_as_said():
    seg_text = TIMED_SEGMENT.replace('"Second line."', '"Meet me at 3:15 sharp."')
    seg = cs.find_segment(segment(1, "0:00 – 0:12") + seg_text, "S2")
    assert seg is not None
    assert '"Meet me at 3:15 sharp."' in cs.prompt(seg)
    assert "At 0:02, waves." in cs.prompt(seg)


@pytest.mark.parametrize(
    "line",
    [
        "Key term: 'a'",
        "## Key terms: 'a'",
        "Key terms : 'a'",
        "> Key terms: 'a'",
        "1. Key terms: 'a'",
        "+ Key terms: 'a'",
        "**Key-terms:** 'a'",
        "Key terms (both cuts): 'a'",
        "Key terms - 'a'",
        "Key terms — 'a'",
        "KEY TERMS 'a'",
    ],
)
def test_a_near_miss_key_terms_line_is_flagged_not_dropped(line):
    out = messages(line + "\n\n" + segment(1, "0:00 – 0:12"))
    assert any("Key terms" in m for m in out)


@pytest.mark.parametrize(
    "where",
    [
        "The key terms here come from the deck.\n\n{seg}",
        "{seg_kt}",
        "{seg}\n## YouTube\n\nIts key terms: none.\n",
    ],
)
def test_prose_or_a_spoken_line_that_mentions_key_terms_is_not_flagged(where):
    seg = segment(1, "0:00 – 0:12")
    seg_kt = segment(1, "0:00 – 0:12", "Two key terms: context rot and length.")
    assert cs.check(where.format(seg=seg, seg_kt=seg_kt)) == []


def test_a_key_terms_line_under_a_version_heading_is_outside_the_header():
    text = "## Short\n\nKey terms: 'short line'\n\n" + segment(1, "0:00 – 0:12")
    assert any("belongs in the header" in m for m in messages(text))


def test_segments_under_no_version_heading_are_refused_once_versions_exist():
    text = segment(1, "0:00 – 0:12") + "## Short\n\n" + segment(1, "0:00 – 0:12")
    assert any("under no '## ' version heading" in m for m in messages(text))


def test_version_names_differing_only_in_case_are_one_name():
    text = "## Short\n\n" + segment(1, "0:00 – 0:12") + "## short\n\n" + segment(1, "0:00 – 0:12")
    assert any("appears twice" in m for m in messages(text))


def test_checked_raises_with_every_problem_listed():
    with pytest.raises(ValueError, match="line 1:"):
        cs.checked(segment(1, "0:00 – 0:20"))
    clean = segment(1, "0:00 – 0:12")
    assert cs.checked(clean) == clean


# ---------- Names and Known names: a name the video says is explained where viewers read ----------
YOUTUBE = (
    "\n## YouTube metadata\n\n- **Title:** A title\n- **Description:**\n  {desc}\n"
    "- **Pinned comment:** Hi.\n"
)


def named(spoken: str, header: str = "", desc: str = "Plain words.", overlay: str = "None.") -> str:
    seg = segment(1, "0:00 – 0:12", spoken).replace(
        "Visual Overlay:** None.", f"Visual Overlay:** {overlay}"
    )
    return header + "\n\n" + seg + YOUTUBE.format(desc=desc)


def test_a_name_on_no_list_is_flagged_once_by_name():
    out = messages(named("I fire my manager, Heph. Then Heph rests."))
    assert sum("'Heph' is spoken as a name" in m for m in out) == 1


def test_a_listed_name_must_be_explained_in_the_description():
    out = messages(named("I fire my manager, Heph.", "Names: 'Heph'"))
    assert any("name 'Heph' is explained nowhere" in m for m in out)


def test_a_name_explained_in_the_description_passes():
    text = named(
        "I fire my manager, Heph.", "Names: 'Heph'", "Heph, short for Hephaestus, runs it."
    )
    assert cs.check(text) == []


def test_a_name_shown_on_screen_passes():
    text = named("I fire my manager, Heph.", "Names: 'Heph'", overlay="a name tag reading 'Heph'.")
    assert cs.check(text) == []


def test_a_known_name_needs_no_gloss():
    assert cs.check(named("I use Claude Code daily.", "Known names: 'Claude Code'")) == []


def test_adjacent_capitals_are_one_name_and_a_key_term_still_needs_a_names_entry():
    """A coined name taught as a key term is still explained to viewers, so Key terms alone does
    not list it."""
    out = messages(named("Write START HERE on the note.", "Key terms: 'START HERE'"))
    assert any("'START HERE' is spoken as a name" in m for m in out)
    out = messages(named("I use Claude Code daily."))
    assert any("'Claude Code' is spoken as a name" in m for m in out)


def test_a_hyphenated_word_is_a_name_only_in_its_capitalised_part():
    assert cs.check(named("It is a Claude-powered tool.", "Known names: 'Claude'")) == []


@pytest.mark.parametrize(
    "line", ["- **Keywords:** claude, agents", "Names - the people we met", "Key words matter: yes"]
)
def test_a_youtube_keywords_field_or_prose_is_not_a_header_list(line):
    text = line + "\n\n" + segment(1, "0:00 – 0:12") + "\n## YouTube metadata\n\n" + line + "\n"
    assert cs.check(text) == []


def test_a_sentence_start_a_possessive_and_common_capitals_are_not_names():
    assert cs.check(named("Heph rests. AI is fine, and I'm OK with it.")) == []
    out = messages(named("It is Chroma's test."))
    assert any("'Chroma' is spoken as a name" in m for m in out)


def test_a_name_no_line_says_is_refused():
    out = messages(named("Plain words here.", "Names: 'Heph'", "Heph is my orchestrator."))
    assert any("name 'Heph' is in no spoken line" in m for m in out)


def test_with_no_youtube_section_only_an_overlay_explains_a_name():
    text = "Names: 'Heph'\n\n" + segment(1, "0:00 – 0:12", "I fire my manager, Heph.")
    assert any("a '## YouTube' description" in m for m in messages(text))


def test_every_description_must_explain_a_name():
    text = named("I fire Heph.", "Names: 'Heph'", "Heph is my orchestrator.") + YOUTUBE.format(
        desc="Nothing here."
    )
    assert any("explained nowhere" in m for m in messages(text))


def test_a_description_field_runs_over_indented_lines_and_stops_at_the_next_field():
    text = YOUTUBE.format(desc="one\n\n  two") + "- **Tags:** x\n"
    [section] = cs.youtube_sections(text)
    assert section["description"] == "one\n\ntwo" and section["tags"] == "x"


@pytest.mark.parametrize(
    "line",
    [
        "| Key terms | 'a' |",
        "<!-- Key terms: 'a' -->",
        "Key words: 'a'",
        "Name: 'Heph'",
        "**Names**: Heph",
        "Names - 'Heph'",
        "Known name: 'Claude'",
        "Names 'Heph'",
        "Names—'Heph'",
    ],
)
def test_a_near_miss_header_list_is_flagged_not_dropped(line):
    out = messages(line + "\n\n" + segment(1, "0:00 – 0:12"))
    assert any("Key terms" in m or "Names" in m for m in out), out


@pytest.mark.parametrize("line", ["Names are drawn from the deck.", "Key words matter here."])
def test_prose_that_starts_with_a_list_word_is_not_flagged(line):
    assert cs.check(line + "\n\n" + segment(1, "0:00 – 0:12")) == []


def test_video09_as_published_fails_on_heph_and_passes_once_glossed():
    """AJ, 12-08: nobody knows Heph is the orchestrator, short for Hephaestus."""
    fixed = (pathlib.Path(__file__).parent / "fixtures/vids/video09-script.md").read_text()
    assert cs.check(fixed) == []
    published = fixed.replace(", Heph (short for Hephaestus, my orchestrator),", "")
    assert [m for _, m in cs.check(published)] == [
        "name 'Heph' is explained nowhere a viewer reads: say what it is in every YouTube "
        "description or an overlay"
    ]


def test_a_title_that_says_youtube_is_not_a_youtube_section():
    text = "# My YouTube Short\n\nNames: 'Heph'\n\n" + segment(1, "0:00 – 0:12", "I fire Heph.")
    assert any("explained nowhere" in m for m in messages(text))
    assert cs.youtube_sections(text) == []


def test_a_name_after_a_number_is_still_a_name():
    out = messages(named("I fire my manager. 3 Claude agents help."))
    assert any("'Claude' is spoken as a name" in m for m in out)


@pytest.mark.parametrize("line", ["Name ideas for later: x", "- Name of the series: Foo"])
def test_header_prose_that_starts_with_name_is_not_a_names_line(line):
    assert cs.check(line + "\n\n" + segment(1, "0:00 – 0:12")) == []


def test_a_segment_heading_that_says_youtube_is_not_a_youtube_section():
    text = "## Segment 1: Why YouTube Shorts (0:00 – 0:12)\n" + YOUTUBE.format(desc="Plain.")
    assert [s["heading"] for s in cs.youtube_sections(text)] == ["## YouTube metadata"]


def test_a_possessive_after_name_is_prose_not_a_names_line():
    assert cs.check("Name's origin is Greek: x\n\n" + segment(1, "0:00 – 0:12")) == []


def test_a_name_in_nested_quotes_is_still_a_name():
    out = messages(named("I call my manager 'Heph' now."))
    assert any("'Heph' is spoken as a name" in m for m in out), out


@pytest.mark.parametrize(
    "spoken",
    [
        "He said 'stop.' Then I left.",  # a sentence ends inside a nested quote
        "I said, 'Stop it,' and left.",  # a nested quote opens a clause
        "I quit — Tomorrow I rest.",
        "I quit – Tomorrow I rest.",
        "I quit - Tomorrow I rest.",
        "Did it work (Yes) in the end.",
        "The API and the CEO agree, and my PhD helps with LLMs.",
        "I ship on Monday, in December.",
    ],
)
def test_a_clause_start_an_acronym_or_a_date_word_is_not_a_name(spoken):
    assert cs.check(named(spoken)) == []


def test_a_name_after_a_clause_start_is_still_a_name():
    out = messages(named("I quit — and Heph rests (Then Claude Code wakes)."))
    assert any("'Heph' is spoken as a name" in m for m in out), out
    assert any("'Claude Code' is spoken as a name" in m for m in out), out


@pytest.mark.parametrize(
    "line", ["- **Name:** Me avatar", "Name: AJ", "| Names: foo |", "Key words: a", "Names: Heph"]
)
def test_a_name_field_below_the_header_is_not_a_misplaced_list(line):
    text = segment(1, "0:00 – 0:12") + "\n## Assets\n\n" + line + "\n"
    assert cs.check(text) == []


@pytest.mark.parametrize("line", ["Names: 'Heph'", "**Key terms**: context rot", "Key term: 'x'"])
def test_a_list_or_a_key_terms_line_below_the_header_is_still_flagged(line):
    text = segment(1, "0:00 – 0:12", "context rot.") + "\n## Notes\n\n" + line + "\n"
    assert any("belongs in the header" in m for m in messages(text)), messages(text)


def test_the_gate_and_the_prompt_skip_the_names_rule_and_the_upload_does_not():
    text = named("I fire my manager, Heph.")
    assert cs.checked(text, names=False) == text
    with pytest.raises(ValueError, match="'Heph' is spoken as a name"):
        cs.checked(text)


def test_a_declared_name_beside_an_acronym_passes_and_an_all_caps_coinage_does_not():
    assert cs.check(named("So I read the Claude API docs.", "Known names: 'Claude'")) == []
    out = messages(named("Write START HERE on the note."))
    assert any("'START HERE' is spoken as a name" in m for m in out)


def test_prompt_runs_on_a_script_with_a_name_on_no_list(tmp_path, capsys):
    path = tmp_path / "script.md"
    path.write_text(named("I fire my manager, Heph."), encoding="utf-8")
    assert cs.main(["--prompt", "S1", str(path)]) == 0


@pytest.mark.parametrize(
    "line",
    [
        "Name: Video 09 (working title)",
        "- **Name:** Me avatar",
        "Names: Heph and START HERE are coined",
        "Names: 'Nobody'",
    ],
)
def test_with_the_names_rule_off_no_names_line_is_read(line):
    """The take gate and --prompt read only what a take must say."""
    text = line + "\n\n" + segment(1, "0:00 – 0:12", "context rot.")
    assert cs.checked(text, names=False) == text
    assert cs.key_terms(text) == []
    assert cs.check(text) != []


@pytest.mark.parametrize("line", ["Key words: 'x'", "**Key terms**: context rot"])
def test_with_the_names_rule_off_a_key_terms_near_miss_is_still_refused(line):
    text = line + "\n\n" + segment(1, "0:00 – 0:12", "context rot.")
    with pytest.raises(ValueError, match="Key terms") as err:
        cs.checked(text, names=False)
    assert "Names" not in str(err.value)


@pytest.mark.parametrize("word", ["LDQIS", "SEELE", "NASA"])
def test_an_acronym_of_four_capitals_or_more_needs_a_list(word):
    out = messages(named(f"I work at the {word} lab."))
    assert any(f"'{word}' is spoken as a name" in m for m in out), out


@pytest.mark.parametrize(
    "section",
    [
        "- **Description:** Plain words.\n- **Notes:** Heph is my orchestrator.\n",
        "- **YouTube description:** Heph is my orchestrator.\n",
        "Heph is my orchestrator.\n",
    ],
)
def test_only_the_description_field_explains_a_name(section):
    """The upload publishes the Description field alone, so nothing else in the section counts."""
    text = "Names: 'Heph'\n\n" + segment(1, "0:00 – 0:12", "I fire my manager, Heph.")
    text += "\n## YouTube metadata\n\n- **Title:** A title\n" + section
    assert any("name 'Heph' is explained nowhere" in m for m in messages(text)), messages(text)


def test_a_cut_whose_heading_says_youtube_is_not_a_youtube_section():
    seg = segment(1, "0:00 – 0:12")
    text = "## Long\n\n" + seg + "## YouTube Short\n\n" + seg + YOUTUBE.format(desc="Plain.")
    assert [s["heading"] for s in cs.youtube_sections(text)] == ["## YouTube metadata"]


def test_a_block_inside_a_youtube_section_is_refused():
    text = segment(1, "0:00 – 0:12") + YOUTUBE.format(desc="Plain.") + "### Extra\n\nNotes.\n"
    assert any("'###' block inside a YouTube section" in m for m in messages(text))


@pytest.mark.parametrize("said", ["Heph's", "Heph’ll", "Heph'd", "Hephs"])
def test_a_listed_name_said_with_a_suffix_mid_sentence_passes(said):
    text = named(
        f"I fire my manager, and {said} rest.", "Names: 'Heph'", "Heph is my orchestrator."
    )
    assert cs.check(text) == []


def test_a_name_said_only_with_a_suffix_is_said():
    text = named("I keep Heph's note.", "Names: 'Heph'", "Heph is my orchestrator.")
    assert cs.check(text) == []


@pytest.mark.parametrize("cut", ["Ad", "Me", "Tube"])  # a cut named 'YouTube' is named there
def test_a_cut_name_inside_a_word_of_the_heading_is_not_named_there(cut):
    seg = segment(1, "0:00 – 0:12")
    text = f"## Long\n\n{seg}## {cut}\n\n{seg}" + YOUTUBE.format(desc="Plain.")
    assert not any("outside parentheses" in m for m in messages(text)), messages(text)


def test_a_line_not_indented_under_the_description_is_refused():
    youtube = (
        "\n## YouTube metadata\n\n- **Title:** A title\n- **Description:** Line one.\n\n"
        "An AI avatar narrates.\n- **Pinned comment:** Hi.\n"
    )
    text = segment(1, "0:00 – 0:12") + youtube
    assert any("is not indented, so it is not part of it" in m for m in messages(text))
    assert cs.check(text.replace("\nAn AI", "\n  An AI")) == []


def test_only_the_uploaded_fields_may_not_repeat():
    youtube = YOUTUBE.format(desc="Plain.") + "- **Source:** a\n- **Source:** b\n"
    assert cs.check(segment(1, "0:00 – 0:12") + youtube) == []
    reserved = YOUTUBE.format(desc="Plain.") + "- **Heading:** x\n"
    assert any(
        "may not be called 'Heading'" in m for m in messages(segment(1, "0:00 – 0:12") + reserved)
    )


def test_two_sections_for_one_cut_are_refused():
    text = segment(1, "0:00 – 0:12") + YOUTUBE.format(desc="One.") + YOUTUBE.format(desc="Two.")
    assert any("2 '## YouTube' sections for every cut" in m for m in messages(text))


def test_a_name_and_its_suffixed_form_are_one_name():
    out = messages(named("I fire Heph, and Heph'll rest."))
    assert [m for m in out if "is spoken as a name" in m] == [
        "'Heph' is spoken as a name: list it on Names: (a coined or in-house name, explained in "
        "the YouTube description or an overlay) or on Known names:"
    ]


def test_a_run_of_acronyms_needs_no_entry():
    assert cs.check(named("So I read the AWS API docs.")) == []


def test_a_heading_naming_a_cut_in_another_form_is_refused():
    seg = segment(1, "0:00 – 0:12")
    youtube = YOUTUBE.format(desc="Plain.").replace(
        "## YouTube metadata", "## YouTube Shorts metadata"
    )
    text = f"## Short\n\n{seg}## Teaser\n\n{seg}" + youtube
    assert any("outside parentheses" in m for m in messages(text)), messages(text)


@pytest.mark.parametrize(
    "after, ok",
    [
        ("---\n", True),
        ("- https://example.com\n", False),
        ("- See https://example.com\n", False),
        ("- Slides at ftp://example.com/s\n", False),
        ("  - https://example.com\n", True),
    ],
)
def test_a_rule_or_an_indented_link_may_follow_the_description_and_a_bare_link_may_not(after, ok):
    youtube = (
        "\n## YouTube metadata\n\n- **Title:** A title\n- **Description:** Line one.\n" + after
    )
    assert (cs.check(segment(1, "0:00 – 0:12") + youtube) == []) is ok


@pytest.mark.parametrize(
    "block",
    [
        "## YouTube Studio Metadata\n\n**Long version**\n\n- **Title:** L\n"
        "**Short**\n\n- **Title:** S\n",
        "## YouTube metadata\n\n- **Short**\n\n- **Title:** S\n",
        "**YouTube metadata (Short)**\n\n- **Title:** S\n",
        "### YouTube metadata (Short)\n\n- **Title:** S\n",
        "**Short**\n\n- **Title:** S\n",
    ],
)
def test_a_bold_or_non_heading_metadata_block_is_flagged(block):
    seg = segment(1, "0:00 – 0:12")
    text = f"## Long version\n\n{seg}## Short\n\n{seg}\n{block}"
    out = messages(text)
    assert any("## YouTube metadata (Short)" in m for m in out), out


def test_unbulleted_youtube_fields_are_flagged():
    seg = segment(1, "0:00 – 0:12")
    text = seg + "\n## YouTube metadata\n\nTitle: T\nDescription: D\nPinned comment: C\n"
    out = messages(text)
    assert any("'Title:'" in m and "bullet" in m for m in out), out
    assert any("'Description:'" in m and "bullet" in m for m in out), out


def test_bold_text_inside_indented_description_or_transitions_is_not_flagged():
    seg = segment(1, "0:00 – 0:12")
    text = (
        seg
        + "\n## Transitions\n\n**Short**\nA quick whoosh.\n"
        + "\n## YouTube metadata\n\n- **Title:** T\n- **Description:**\n"
        + "  Hook line.\n\n  **Sources:**\n  Example.\n"
    )
    assert cs.check(text) == []


def test_hook_limit_is_150_characters():
    assert cs.HOOK_MAX == 150
    seg = segment(1, "0:00 – 0:12")
    ok_hook = "x" * 150
    bad_hook = "x" * 151
    ok_multi = (
        seg
        + "\n## YouTube metadata\n\n- **Title:** T\n"
        + f"- **Description:**\n  {ok_hook}\n\n  {'y' * 200}\n"
    )
    assert cs.check(ok_multi) == []
    bad_multi = seg + f"\n## YouTube metadata\n\n- **Title:** T\n- **Description:**\n  {bad_hook}\n"
    out = messages(bad_multi)
    assert any("151 characters" in m and "150" in m for m in out), out
    bad_inline = seg + f"\n## YouTube metadata\n\n- **Title:** T\n- **Description:** {bad_hook}\n"
    assert any("151 characters" in m and "150" in m for m in messages(bad_inline))


def test_a_bulleted_bold_colon_cut_heading_is_flagged():
    # '- **Short:**' parses as a field of its own; it heads a per-cut block all the same.
    seg = segment(1, "0:00 – 0:12")
    text = (
        f"## Long version\n\n{seg}## Short\n\n{seg}\n## YouTube metadata\n\n"
        "- **Short:**\n- **Title:** S\n"
    )
    assert any("bold 'Short' block" in m and "(Short)" in m for m in messages(text))


@pytest.mark.parametrize(
    "extra",
    [
        "## Production notes\n\n### YouTube thumbnail ideas\n\nA face.\n",
        "## Production notes\n\n**YouTube thumbnail ideas**\n\nA face.\n",
    ],
)
def test_a_youtube_heading_that_opens_no_metadata_is_not_flagged(extra):
    assert cs.check(segment(1, "0:00 – 0:12") + "\n" + extra) == []


def test_a_bold_bullet_that_opens_no_fields_is_not_flagged():
    seg = segment(1, "0:00 – 0:12")
    text = seg + "\n## YouTube metadata\n\n- **Title:** T\n- **Tags:** a\n- **Bonus**\n"
    assert cs.check(text) == []


def test_the_heading_hint_names_a_real_cut_or_a_placeholder():
    seg = segment(1, "0:00 – 0:12")
    text = f"## Long version\n\n{seg}## Teaser\n\n{seg}\n### YouTube metadata\n\n- **Title:** S\n"
    out = messages(text)
    assert any("'## YouTube metadata (cut)'" in m for m in out), out
    assert not any("(Short)" in m for m in out), out
    one_cut = seg + "\n**YouTube metadata**\n\n- **Title:** S\n"
    assert any("write '## YouTube metadata'" in m for m in messages(one_cut))


def test_a_bold_line_inside_a_youtube_section_that_opens_no_fields_is_not_flagged():
    seg = segment(1, "0:00 – 0:12")
    text = (
        seg + "\n## YouTube metadata\n\n- **Title:** x\n- **Description:** hi\n- **Tags:** a, b\n"
        "\n**Thumbnail ideas**\n\n- red background\n"
    )
    assert cs.check(text) == []


def test_the_heading_hint_for_a_cut_with_parentheses_is_one_the_lint_accepts():
    seg = segment(1, "0:00 – 0:12")
    cuts = f"## Long version (16:9)\n\n{seg}## Short (9:16)\n\n{seg}"
    old = cuts + "\n## YouTube metadata\n\n**Long version**\n\n- **Title:** L\n"
    hint = next(m for m in messages(old) if "bold 'Long version' block" in m)
    assert "'## YouTube metadata (Long version)'" in hint, hint
    assert messages(cuts + "\n## YouTube metadata (Long version)\n\n- **Title:** L\n") == []
