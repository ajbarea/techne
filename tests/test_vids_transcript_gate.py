"""graphe:vids `transcript_gate.py`: what a listener hears, diffed against the script.

The golden case is Video 09 (2026-12-07): its script and the faster-whisper transcript of the
published final mix (base.en, voice-activity filter on), which spells the name Heph as 'Heff'.
"""

# ruff: noqa: RUF001  # segment spans use an en dash, as the lint expects
from __future__ import annotations

import functools
import importlib.util
import json
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "plugins" / "graphe" / "skills" / "vids" / "scripts" / "transcript_gate.py"
_spec = importlib.util.spec_from_file_location("vids_transcript_gate", SCRIPT)
assert _spec and _spec.loader
tg = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = tg
_spec.loader.exec_module(tg)

_cspec = importlib.util.spec_from_file_location(
    "vids_check_script_for_gate", SCRIPT.parent / "check_script.py"
)
assert _cspec and _cspec.loader
cs = importlib.util.module_from_spec(_cspec)
sys.modules[_cspec.name] = cs
_cspec.loader.exec_module(cs)

FIXTURES = ROOT / "tests" / "fixtures" / "vids"
V09_SCRIPT = FIXTURES / "video09-script.md"
V09_WORDS = FIXTURES / "video09-final-words.json"
HEPH = ["--alias", "heff=Heph", "--alias", "hef=Heph"]


def run(tmp_path, words: list[dict], *extra: str, script=V09_SCRIPT) -> int:
    saved = tmp_path / "words.json"
    saved.write_text(json.dumps(words), encoding="utf-8")
    return tg.main([str(script), "final.mp4", "--words-in", str(saved), *extra])


def v09_words() -> list[dict]:
    return json.loads(V09_WORDS.read_text(encoding="utf-8"))


def without(words: list[dict], *drop: str) -> list[dict]:
    """The transcript with the first run of DROP words removed (what masking by a song does)."""
    texts = [w["word"].strip(".,?").lower() for w in words]
    for i in range(len(texts)):
        if texts[i : i + len(drop)] == list(drop):
            return words[:i] + words[i + len(drop) :]
    raise AssertionError(f"{drop} not in the transcript")


# ---------- golden: Video 09 ----------
def test_video09_final_mix_passes_once_the_name_is_aliased(tmp_path, capsys):
    assert run(tmp_path, v09_words(), *HEPH) == 0
    assert "98 words heard word for word" in capsys.readouterr().out


def test_video09_without_the_alias_fails_on_the_name_only(tmp_path, capsys):
    assert run(tmp_path, v09_words()) == 1
    err = capsys.readouterr().err
    assert err.count("said 'heph'") == 3
    assert "said 'thousand'" not in err  # '300 ,000' split by whisper still reads as the script


def test_video09_masked_key_term_fails(tmp_path, capsys):
    """At -17 dB the song masked 'context rot' (12-07); the gate must name it."""
    words = without(v09_words(), "context", "rot")
    assert run(tmp_path, words, *HEPH, "--key", "context rot", "--max-wer", "0.5") == 1
    assert "key term 'context rot' was not heard (0 of 1)" in capsys.readouterr().err


def test_video09_repeated_word_take_fails(tmp_path, capsys):
    """Segment S1 take 1 said 'because, because'; it was rejected by ear. The gate catches it."""
    s1 = v09_words()[:21]
    words = [*s1[:16], s1[16], *s1[16:]]
    assert run(tmp_path, words, *HEPH, "--segment", "S1") == 1
    assert "heard but not in the script: 'because'" in capsys.readouterr().err


def test_video09_one_segment_checks_only_its_own_line(tmp_path):
    assert run(tmp_path, v09_words()[:21], *HEPH, "--segment", "S1") == 0
    assert run(tmp_path, v09_words()[:21], *HEPH, "--segment", "S2") == 1


# ---------- a script with a Long and a Short version ----------
def two_versions(tmp_path) -> pathlib.Path:
    def seg(n, span, line):
        return (
            f"### Segment {n} ({span}): T\n"
            "- **Environment & Lighting:** a desk at night, close-up.\n"
            "- **Avatar (Wardrobe & Physicality):** charcoal t-shirt.\n"
            "- **Visual Overlay:** None.\n"
            f'- **Spoken Script:** "{line}"\n'
            "- **Vocal Direction:** calm.\n\n"
        )

    text = (
        "Key terms: 'context rot'\n\n## Long version (16:9)\n\n"
        + seg(1, "0:00 – 0:12", "The long cut opens slowly here.")
        + seg(2, "0:12 – 0:24", "Then it explains context rot at length.")
        + "## Short (9:16)\n\n"
        + seg("S1", "0:00 – 0:12", "Short and sharp.")
        + seg("S2", "0:12 – 0:24", "That is context rot.")
    )
    path = tmp_path / "two.md"
    path.write_text(text, encoding="utf-8")
    assert cs.check(text) == []
    return path


def stamps(text: str) -> list[dict]:
    return [{"word": w, "start": i * 0.3, "end": i * 0.3 + 0.2} for i, w in enumerate(text.split())]


def test_two_versions_need_a_version_named(tmp_path, capsys):
    script = two_versions(tmp_path)
    assert run(tmp_path, stamps("Short and sharp. That is context rot."), script=script) == 2
    err = capsys.readouterr().err
    assert "2 versions" in err and "--version" in err


def test_the_ok_line_names_the_word_error_allowed(tmp_path, capsys):
    assert run(tmp_path, v09_words(), *HEPH, "--max-wer", "0.025") == 0
    assert "within 2.5% word error" in capsys.readouterr().out


def test_the_short_mix_passes_against_the_short_only(tmp_path):
    script = two_versions(tmp_path)
    heard = stamps("Short and sharp. That is context rot.")
    assert run(tmp_path, heard, "--version", "Short", script=script) == 0
    assert run(tmp_path, heard, "--version", "Long", script=script) == 1


def test_a_short_take_matches_its_own_segment_not_the_long_ones(tmp_path):
    script = two_versions(tmp_path)
    heard = stamps("That is context rot.")
    assert run(tmp_path, heard, "--version", "short", "--segment", "S2", script=script) == 0


def test_an_unknown_version_is_a_usage_error(tmp_path, capsys):
    script = two_versions(tmp_path)
    assert run(tmp_path, stamps("x"), "--version", "Teaser", script=script) == 2
    assert "no version named like 'Teaser'" in capsys.readouterr().err


def test_a_version_owes_only_the_key_terms_its_lines_say(tmp_path):
    """A header term only the Long says is not owed by the Short's final mix."""
    script = two_versions(tmp_path)
    text = script.read_text(encoding="utf-8").replace(
        "Key terms: 'context rot'", "Key terms: 'context rot', 'at length'"
    )
    script.write_text(text, encoding="utf-8")
    heard = stamps("Short and sharp. That is context rot.")
    assert run(tmp_path, heard, "--version", "Short", script=script) == 0
    long_heard = stamps("The long cut opens slowly here. Then it explains context rot.")
    assert run(tmp_path, long_heard, "--version", "Long", "--max-wer", "0.5", script=script) == 1


def test_a_bad_key_terms_line_is_reported_against_the_script(tmp_path, capsys):
    script = tmp_path / "s.md"
    script.write_text("Key term: 'x'\n" + V09_SCRIPT.read_text(encoding="utf-8"), encoding="utf-8")
    assert run(tmp_path, v09_words(), *HEPH, script=script) == 2
    assert capsys.readouterr().err.startswith(str(script))


@pytest.mark.parametrize(
    "breakage",
    [
        ("## Short (9:16)", "### Short (9:16)"),  # a version heading at the wrong level
        ("Key terms: 'context rot'", "Key terms: 'contxt rot'"),  # a typo the lint flags
        ("Key terms: 'context rot'\n", "\n"),  # moved out of the header, below
    ],
)
def test_the_gate_refuses_a_script_the_lint_refuses_before_transcribing(
    tmp_path, monkeypatch, capsys, breakage
):
    script = two_versions(tmp_path)
    text = script.read_text(encoding="utf-8").replace(*breakage)
    if breakage[1] == "\n":
        text += "\n## Notes\n\nKey terms: 'context rot'\n"
    script.write_text(text, encoding="utf-8")
    assert cs.check(text)

    def never(media, device):
        raise AssertionError("transcribed a take for a script the lint refuses")

    monkeypatch.setattr(tg, "transcribe", never)
    media = tmp_path / "take.mp4"
    media.write_bytes(b"x")
    argv = [str(script), str(media), "--version", "Short", "--segment", "S1"]
    assert tg.main(argv) == 2
    assert "fix the script first" in capsys.readouterr().err


def test_prompt_needs_a_version_for_a_two_version_script(tmp_path, capsys):
    script = two_versions(tmp_path)
    assert cs.main(["--prompt", "S2", str(script)]) == 2
    assert cs.main(["--prompt", "S2", str(script), "--version", "Short"]) == 0
    assert '"That is context rot."' in capsys.readouterr().out


# ---------- guards, one test each ----------
def test_a_stock_phrase_over_music_fails(tmp_path, capsys):
    words = [
        *v09_words(),
        *(
            {"word": w, "start": 41.0, "end": 41.1}
            for w in "I will see you in the next video.".split()
        ),
    ]
    assert run(tmp_path, words, *HEPH, "--max-wer", "1") == 1
    assert "see you in the next video" in capsys.readouterr().err


def test_a_stock_phrase_the_script_says_is_allowed():
    assert tg.judge("Thanks for watching!", "thanks for watching", [], {}, 0.0) == []


def test_expect_silence_fails_on_any_word(tmp_path, capsys):
    saved = tmp_path / "w.json"
    saved.write_text(json.dumps([{"word": "Thank", "start": 1, "end": 2}]), encoding="utf-8")
    assert tg.main(["--expect-silence", "song.wav", "--words-in", str(saved)]) == 1
    assert "speech heard" in capsys.readouterr().err


def test_expect_silence_passes_on_no_words(tmp_path):
    saved = tmp_path / "w.json"
    saved.write_text("[]", encoding="utf-8")
    assert tg.main(["--expect-silence", "song.wav", "--words-in", str(saved)]) == 0


def test_word_error_rate_over_the_limit_fails_and_under_it_passes():
    problems = tg.judge("one two three four", "one two tree four", [], {}, 0.0)
    assert problems[0].startswith("word error rate 25.0%")
    assert "said 'three', heard 'tree'" in problems[1]
    assert tg.judge("one two three four", "one two tree four", [], {}, 0.25) == []


def test_a_key_term_the_lines_never_say_is_refused():
    out = tg.judge("hello there", "hello there", ["context rot"], {}, 0.0)
    assert out == ["key term 'context rot' is not in the spoken lines being checked"]


def test_a_key_term_said_twice_must_be_heard_twice():
    out = tg.judge("rot and rot", "rot and not", ["rot"], {}, 1.0)
    assert out == ["key term 'rot' was not heard (1 of 2)"]


@pytest.mark.parametrize(
    ("line", "terms"),
    [
        ("Key terms: 'Heph's notes', 'Claude'", ["Heph's notes", "Claude"]),
        ("Key terms: 'it's', 'don't stop'", ["it's", "don't stop"]),
        ("Key terms: 'context rot', 'START HERE'.", ["context rot", "START HERE"]),
        ("Key terms: ‘context rot’, ‘START HERE’", ["context rot", "START HERE"]),
        ("- **Key terms:** 'one'", ["one"]),
        ("**Key terms**: 'one', 'two'", ["one", "two"]),
    ],
)
def test_key_terms_read_every_canonical_shape(line, terms):
    assert cs.key_terms(line + "\n") == terms


@pytest.mark.parametrize(
    "line",
    [
        "Key terms: 'context rot' and 'START HERE'",
        "Key terms: 'context rot', 'START HERE' (both said in S2)",
        "Key terms: context rot",
        "Key terms:",
        "Key terms: '', 'x'",
    ],
)
def test_a_key_terms_line_that_does_not_parse_is_refused_not_dropped(line, tmp_path, capsys):
    with pytest.raises(ValueError, match="line 1"):
        cs.key_terms(line + "\n")
    script = tmp_path / "s.md"
    script.write_text(line + "\n" + V09_SCRIPT.read_text(encoding="utf-8"), encoding="utf-8")
    assert run(tmp_path, v09_words(), *HEPH, script=script) == 2
    assert any(
        msg.startswith("Key terms") for _, msg in cs.check(script.read_text(encoding="utf-8"))
    )


@pytest.mark.parametrize(
    ("content", "why"),
    [
        ('[["hello", 0, 0.5]]', None),  # overlay.py's list shape is accepted
        ('{"word": "x"}', "JSON list"),
        ('[{"word": "x"}]', "neither"),
        ("[[1, 2]]", "neither"),
    ],
)
def test_word_stamp_shapes(tmp_path, capsys, content, why):
    saved = tmp_path / "w.json"
    saved.write_text(content, encoding="utf-8")
    code = tg.main(["--expect-silence", "song.wav", "--words-in", str(saved)])
    if why is None:
        assert code == 1  # read fine, and it holds a word
    else:
        assert code == 2 and why in capsys.readouterr().err


def test_a_missing_script_is_a_setup_error(tmp_path):
    saved = tmp_path / "w.json"
    saved.write_text("[]", encoding="utf-8")
    assert tg.main([str(tmp_path / "nope.md"), "x.mp4", "--words-in", str(saved)]) == 2


def test_an_unwritable_words_out_is_a_setup_error(tmp_path):
    out = tmp_path / "no-such-dir" / "w.json"
    assert run(tmp_path, v09_words(), *HEPH, "--words-out", str(out)) == 2


@pytest.mark.parametrize("target", ["script", "media", "link"])
def test_words_out_never_overwrites_an_input(tmp_path, capsys, target):
    script = tmp_path / "s.md"
    script.write_text(V09_SCRIPT.read_text(encoding="utf-8"), encoding="utf-8")
    media = tmp_path / "take.mp4"
    media.write_bytes(b"x")
    link = tmp_path / "other.md"
    link.hardlink_to(script)
    out = {"script": script, "media": media, "link": link}[target]
    before = script.read_bytes()
    saved = tmp_path / "w.json"
    saved.write_text(json.dumps(v09_words()), encoding="utf-8")
    argv = [str(script), str(media), "--words-in", str(saved), "--words-out", str(out)]
    assert tg.main(argv) == 2
    assert script.read_bytes() == before and media.read_bytes() == b"x"


def test_a_missing_faster_whisper_is_a_setup_error(tmp_path, monkeypatch, capsys):
    monkeypatch.setitem(sys.modules, "faster_whisper", None)  # import raises ImportError
    monkeypatch.setattr(tg, "decode", lambda media: [0.0])
    media = tmp_path / "take.mp4"
    media.write_bytes(b"x")
    assert tg.main([str(V09_SCRIPT), str(media)]) == 2
    assert (
        "ModuleNotFoundError" in capsys.readouterr().err or "ImportError" in capsys.readouterr().err
    )


def test_a_key_term_no_line_says_is_a_script_error_not_a_failed_take(tmp_path, capsys):
    assert run(tmp_path, v09_words(), *HEPH, "--key", "contex rot") == 2
    assert "key terms no spoken line says: contex rot" in capsys.readouterr().err


def test_an_empty_key_is_a_usage_error(tmp_path):
    assert run(tmp_path, v09_words(), *HEPH, "--key", "...") == 2


def test_unreadable_words_are_a_setup_error_not_a_failed_take(tmp_path, capsys):
    assert tg.main([str(V09_SCRIPT), "x.mp4", "--words-in", str(tmp_path / "missing.json")]) == 2
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    assert tg.main([str(V09_SCRIPT), "x.mp4", "--words-in", str(bad)]) == 2
    assert "could not read the inputs" in capsys.readouterr().err


def test_a_media_file_ffmpeg_cannot_decode_is_a_setup_error(tmp_path, monkeypatch, capsys):
    import subprocess

    def broken(media, device):
        raise subprocess.CalledProcessError(1, ["ffmpeg"])

    monkeypatch.setattr(tg, "transcribe", broken)
    media = tmp_path / "take.mp4"
    media.write_bytes(b"not a video")
    assert tg.main([str(V09_SCRIPT), str(media)]) == 2


def test_segment_spellings_all_match(tmp_path):
    for spelling in ("S1", "s1", "1", "S01"):
        assert run(tmp_path, v09_words()[:21], *HEPH, "--segment", spelling) == 0


def test_script_key_terms_apply_without_a_flag(tmp_path, capsys):
    script = tmp_path / "s.md"
    script.write_text(
        "Key terms: 'context rot'\n" + V09_SCRIPT.read_text(encoding="utf-8"), encoding="utf-8"
    )
    words = without(v09_words(), "context", "rot")
    assert run(tmp_path, words, *HEPH, "--max-wer", "0.5", script=script) == 1
    assert "context rot" in capsys.readouterr().err


# ---------- tokens and numbers ----------
@pytest.mark.parametrize(
    ("n", "spoken"),
    [
        (0, "zero"),
        (7, "seven"),
        (13, "thirteen"),
        (20, "twenty"),
        (42, "forty two"),
        (100, "one hundred"),
        (101, "one hundred one"),
        (999, "nine hundred ninety nine"),
        (1000, "one thousand"),
        (2025, "two thousand twenty five"),
        (300_000, "three hundred thousand"),
        (1_000_001, "one million one"),
        (2_500_000_000, "two billion five hundred million"),
    ],
)
def test_number_words(n, spoken):
    assert " ".join(tg.number_words(n)) == spoken


@pytest.mark.parametrize(
    ("text", "words"),
    [
        ("300,000 tokens", "three hundred thousand tokens"),
        ("300 ,000 tokens", "three hundred thousand tokens"),  # whisper's split word stamps
        ("three hundred thousand tokens", "three hundred thousand tokens"),
        ("He’s  bad... at it!", "he's bad at it"),
        ("crew-neck", "crew neck"),
        ("1.5 s", "one point five s"),
        ("50%", "fifty percent"),
        ("", ""),
    ],
)
def test_tokens(text, words):
    assert " ".join(tg.tokens(text)) == words


def test_aliases_replace_the_longest_phrase_first():
    aliases = tg.parse_aliases(["the f=Heph", "f=eff"])
    assert tg.apply_aliases(["the", "f", "and", "f"], aliases) == ["heph", "and", "eff"]


@pytest.mark.parametrize("bad", ["heff", "=Heph", "heff=", "...=x"])
def test_a_malformed_alias_is_a_usage_error(tmp_path, bad):
    assert run(tmp_path, v09_words(), "--alias", bad) == 2


# ---------- alignment: differential against an independent edit distance ----------
def reference_distance(a: list[str], b: list[str]) -> int:
    """Levenshtein by memoised recursion: a different algorithm for the same quantity."""

    @functools.cache
    def d(i: int, j: int) -> int:
        if i == 0 or j == 0:
            return i + j
        return min(d(i - 1, j) + 1, d(i, j - 1) + 1, d(i - 1, j - 1) + (a[i - 1] != b[j - 1]))

    return d(len(a), len(b))


def test_alignment_errors_match_an_independent_edit_distance():
    import random

    rng = random.Random(534)
    vocab = ["a", "b", "c", "d", "e"]
    for _ in range(400):
        a = [rng.choice(vocab) for _ in range(rng.randrange(0, 9))]
        b = [rng.choice(vocab) for _ in range(rng.randrange(0, 9))]
        diff = tg.align(a, b)
        assert diff.errors == reference_distance(a, b), (a, b, diff.edits)
        said = [w for op, x, _ in diff.edits for w in x if op in ("sub", "missing")]
        heard = [w for op, _, y in diff.edits for w in y if op in ("sub", "extra")]
        assert len(said) <= len(a) and len(heard) <= len(b)


def test_empty_cases():
    assert tg.align([], []).wer == 0
    assert tg.align([], ["x"]).wer == 1
    assert tg.align(["x"], []).edits == [("missing", ["x"], [])]


# ---------- the CLI ----------
def test_usage_errors(tmp_path, capsys):
    assert tg.main(["only-one-path"]) == 2
    assert tg.main(["--expect-silence", "a", "b"]) == 2
    assert run(tmp_path, [], "--max-wer", "2") == 2
    assert tg.main([str(V09_SCRIPT), str(tmp_path / "missing.mp4")]) == 2
    assert run(tmp_path, [], "--segment", "S9") == 2


def test_words_out_saves_what_was_heard(tmp_path):
    out = tmp_path / "out.json"
    assert run(tmp_path, v09_words(), *HEPH, "--words-out", str(out)) == 0
    assert json.loads(out.read_text(encoding="utf-8")) == v09_words()


def test_transcribe_runs_whisper_with_its_voice_filter_on(monkeypatch):
    """The setting that stops whisper writing stock lines over music, checked at the call."""
    seen = {}

    class Model:
        def __init__(self, name, device="auto", compute_type="default"):
            seen["model"] = name
            seen["device"] = device
            seen["compute_type"] = compute_type

        def transcribe(self, audio, **kw):
            seen.update(kw)
            return iter(()), None

    fake = type(sys)("faster_whisper")
    fake.WhisperModel = Model  # ty: ignore[missing-attribute]
    monkeypatch.setitem(sys.modules, "faster_whisper", fake)
    monkeypatch.setattr(tg, "decode", lambda media: [0.0])
    assert tg.transcribe(pathlib.Path("x.wav")) == []
    assert seen["model"] == "base.en"
    assert seen["device"] == "auto" and seen["compute_type"] == "int8"
    assert seen["vad_filter"] is True and seen["word_timestamps"] is True


def test_words_out_moves_starts_out_of_silence(tmp_path, monkeypatch):
    """Whisper stretched 'Then' back over a pause (Video 09 lit it 0.46 s early); the saved
    stamps start where the speech does. Stamps read back with --words-in are kept as given."""
    heard = [{"word": "Then", "start": 1.0, "end": 1.9}, {"word": "a", "start": 2.0, "end": 2.2}]
    quiet, loud = -60.0, -15.0
    env = [loud if 160 <= i < 240 else quiet for i in range(300)]
    monkeypatch.setattr(tg.CUT, "envelope", lambda media, start, end: env)
    monkeypatch.setattr(tg, "transcribe", lambda media, device: [dict(w) for w in heard])
    media = tmp_path / "cut.wav"
    media.touch()
    out = tmp_path / "words.json"
    tg.main([str(V09_SCRIPT), str(media), "--words-out", str(out)])
    saved = json.loads(out.read_text(encoding="utf-8"))
    assert saved[0]["start"] == pytest.approx(1.6) and saved[1] == heard[1]


# ---------- a failing span is heard again with a larger model before it counts as lost ----------
def misheard_anthropic() -> list[dict]:
    """Video 09 v3's final as base.en heard it once the cut moved its window: 'and thropic'."""
    words = v09_words()
    i = next(k for k, w in enumerate(words) if w["word"] == "Anthropic")
    a = words[i]
    return [
        *words[:i],
        {**a, "word": "and", "end": 17.3},
        {**a, "word": "thropic", "start": 17.3},
        *words[i + 1 :],
    ]


def run_media(tmp_path, monkeypatch, words, hear, *extra):
    media = tmp_path / "final.mp4"
    media.write_bytes(b"")
    calls = []

    def hearer(path, model, device):
        calls.append(model)
        return hear

    monkeypatch.setattr(tg, "span_hearer", hearer)
    saved = tmp_path / "words.json"
    saved.write_text(json.dumps(words), encoding="utf-8")
    code = tg.main([str(V09_SCRIPT), str(media), "--words-in", str(saved), *HEPH, *extra])
    return code, calls


def heard_right(start: float, stop: float) -> str:
    """The larger model hearing Video 09 as written: every word wholly inside the span."""
    return " ".join(w["word"] for w in v09_words() if w["start"] >= start and w["end"] <= stop)


def test_a_word_the_larger_model_hears_in_its_span_passes(tmp_path, monkeypatch, capsys):
    spans = []

    def hear(start, stop):
        spans.append((start, stop))
        return heard_right(start, stop)

    code, calls = run_media(tmp_path, monkeypatch, misheard_anthropic(), hear)
    assert (code, calls) == (0, ["small.en"])
    out = capsys.readouterr().out
    assert "'anthropic' at 17.2 s: base.en heard 'and thropic', small.en hears it" in out
    [(start, stop)] = spans
    words = v09_words()
    i = next(k for k, w in enumerate(words) if w["word"] == "Anthropic")
    # the word before and the word after, whole, plus the pad on each side
    assert start == pytest.approx(words[i - 1]["start"] - tg.RECHECK_PAD)
    assert stop == pytest.approx(words[i + 1]["end"] + tg.RECHECK_PAD)


def test_a_word_the_larger_model_misses_too_still_fails(tmp_path, monkeypatch, capsys):
    code, _ = run_media(tmp_path, monkeypatch, misheard_anthropic(), lambda a, b: "and thropic")
    assert code == 1
    assert "said 'anthropic', heard 'thropic'" in capsys.readouterr().err


def test_a_masked_word_the_larger_model_hears_passes(tmp_path, monkeypatch):
    words = without(v09_words(), "context", "rot")
    code, _ = run_media(tmp_path, monkeypatch, words, heard_right)
    assert code == 0


def test_a_span_the_larger_model_hears_only_in_part_still_fails(tmp_path, monkeypatch):
    """'Anthropic calls' leaves out the whole word before it: not the script, so no fix."""
    code, _ = run_media(tmp_path, monkeypatch, misheard_anthropic(), lambda a, b: "Anthropic calls")
    assert code == 1


def test_an_invented_line_is_not_cleared_by_the_recheck(tmp_path, monkeypatch, capsys):
    """Words the script lacks are not re-heard: no larger-model run is spent on them."""
    words = [*v09_words(), {"word": "Thanks for watching.", "start": 40.0, "end": 41.0}]
    spans = []
    code, _ = run_media(tmp_path, monkeypatch, words, lambda a, b: spans.append((a, b)) or "")
    assert code == 1 and spans == []
    assert "heard 'thanks for watching'" in capsys.readouterr().err


def test_recheck_none_keeps_the_first_verdict(tmp_path, monkeypatch):
    code, calls = run_media(
        tmp_path,
        monkeypatch,
        misheard_anthropic(),
        lambda a, b: "Anthropic",
        "--recheck-model",
        "none",
    )
    assert (code, calls) == (1, [])


def test_a_recheck_that_cannot_run_says_so_and_keeps_the_verdict(tmp_path, monkeypatch, capsys):
    def broken(path, model, device):
        raise OSError("no network for the model")

    monkeypatch.setattr(tg, "span_hearer", broken)
    saved = tmp_path / "words.json"
    saved.write_text(json.dumps(misheard_anthropic()), encoding="utf-8")
    media = tmp_path / "final.mp4"
    media.write_bytes(b"")
    assert tg.main([str(V09_SCRIPT), str(media), "--words-in", str(saved), *HEPH]) == 1
    assert "small.en recheck could not run: no network" in capsys.readouterr().err


@pytest.mark.parametrize(
    "expected, heard",
    [
        ("a b c d", "a x y c e d"),
        ("a b c", "a c"),
        ("a b", "x y z"),
        ("", "a b"),
        ("a b", ""),
        ("the context rot", "the context"),
    ],
)
def test_alignment_spans_point_at_the_heard_words_of_each_edit(expected, heard):
    exp, got = expected.split(), heard.split()
    diff = tg.align(exp, got)
    assert len(diff.spans) == len(diff.edits)
    for (op, _, words), (j0, j1) in zip(diff.edits, diff.spans, strict=True):
        assert got[j0:j1] == words, (op, j0, j1)


def test_a_number_whisper_splits_keeps_its_stamps_and_its_reading():
    words = [{"word": "300", "start": 1.0, "end": 1.4}, {"word": ",000", "start": 1.4, "end": 1.9}]
    assert tg.stamped_tokens(words, {}) == [
        ("three", 1.0, 1.9),
        ("hundred", 1.0, 1.9),
        ("thousand", 1.0, 1.9),
    ]


def test_an_alias_spans_the_words_it_rewrites():
    words = [
        {"word": "and", "start": 1.0, "end": 1.2},
        {"word": "thropic", "start": 1.2, "end": 1.5},
    ]
    stamped = tg.stamped_tokens(words, tg.parse_aliases(["and thropic=Anthropic"]))
    assert stamped == [("anthropic", 1.0, 1.5)]


def stamps_of(text: str, step: float = 0.4) -> list[dict]:
    return [
        {"word": w, "start": round(i * step, 2), "end": round(i * step + 0.3, 2)}
        for i, w in enumerate(text.split())
    ]


def test_a_recheck_never_erases_an_invented_line_next_to_a_misheard_word():
    """base.en: 'today thank you for watching' for 'today goodbye'. small.en hears goodbye and the
    invented outro too, so the outro stays for the stock-phrase check."""
    stamped = tg.stamped_tokens(stamps_of("we ship it today thank you for watching"), {})
    fixed, _ = tg.recheck(
        "we ship it today goodbye", stamped, lambda a, b: "today goodbye thank you for watching", 9
    )
    problems = tg.judge("we ship it today goodbye", " ".join(fixed), [], {}, 0.0)
    assert any("thank you for watching" in p for p in problems)


def test_a_dropped_repeat_stays_lost_when_the_larger_model_drops_it_too():
    stamped = tg.stamped_tokens(stamps_of("no no stop"), {})
    fixed, notes = tg.recheck("no no no stop", stamped, lambda a, b: "no no stop", 5)
    assert fixed == ["no", "no", "stop"] and notes == []


def test_the_recheck_applies_the_aliases_to_what_the_larger_model_hears():
    aliases = tg.parse_aliases(["hef=Heph"])
    stamped = tg.stamped_tokens(stamps_of("meet half today"), aliases)
    fixed, _ = tg.recheck(
        "meet Heph today", stamped, lambda a, b: "meet Hef today", 5, aliases=aliases
    )
    assert fixed == ["meet", "heph", "today"]


def test_two_runs_in_one_span_never_share_one_heard_word():
    """Said 'the cat a dog' for 'the cat the dog'; base.en heard 'a cat a dog'. Each span holds
    both runs, which need two 'the' where small.en has one, so the take still fails."""
    stamped = tg.stamped_tokens(stamps_of("a cat a dog"), {})
    fixed, notes = tg.recheck("the cat the dog", stamped, lambda a, b: "the cat a dog", 5)
    assert fixed == ["a", "cat", "a", "dog"] and notes == []


def test_a_span_with_a_word_the_script_lacks_is_never_rewritten():
    """base.en heard 'uh uh' for 'hi'; small.en hears 'hi uh': not the script, so both stay."""
    stamped = tg.stamped_tokens(stamps_of("say uh uh hello"), {})
    fixed, notes = tg.recheck("say hi hello", stamped, lambda a, b: "say hi uh hello", 5)
    assert fixed == ["say", "uh", "uh", "hello"] and notes == []


def test_an_ad_lib_the_larger_model_spells_otherwise_is_never_erased():
    """Said 'today really' for 'today'; base.en: 'toady really', small.en: 'today realy'. The
    ad-lib is real, so the take still fails on it."""
    stamped = tg.stamped_tokens(stamps_of("we ship it toady really"), {})
    fixed, notes = tg.recheck("we ship it today", stamped, lambda a, b: "ship it today realy", 9)
    assert fixed == ["we", "ship", "it", "toady", "really"] and notes == []


CUT = [("one", 0.0, 0.5), ("two", 0.6, 1.0), ("tree", 1.1, 1.5), ("four", 1.6, 2.0)]
CUT += [("five", 2.1, 2.6)]  # the span is 0.1 to 2.5 s: 'one' and 'five' are cut at its edges


@pytest.mark.parametrize(
    "again, ok",
    [
        ("two three four", True),
        ("one two three four five", True),
        ("two three four five", True),
        ("one two three four", True),
        ("two three", False),  # 'four' is whole in the span
        ("zero two three four", False),
        ("two three three four", False),
        ("", False),
    ],
)
def test_a_word_cut_at_the_spans_edge_may_go_unheard_and_nothing_else(again, ok):
    fixed, _ = tg.recheck("one two three four five", CUT, lambda a, b: again, 3)
    assert (fixed[2] == "three") is ok, fixed


def test_a_span_the_model_cannot_hear_keeps_the_verdict(tmp_path, monkeypatch, capsys):
    def deaf(start, stop):
        raise RuntimeError("ffmpeg died")

    code, _ = run_media(tmp_path, monkeypatch, misheard_anthropic(), deaf)
    assert code == 1
    assert "small.en recheck could not run: ffmpeg died" in capsys.readouterr().err


def test_an_error_in_the_recheck_itself_is_not_taken_for_a_missing_model(tmp_path, monkeypatch):
    def broken(*args, **kwargs):
        raise ValueError("zip() argument 2 is shorter than argument 1")

    monkeypatch.setattr(tg, "recheck", broken)
    with pytest.raises(ValueError, match="shorter"):
        run_media(tmp_path, monkeypatch, misheard_anthropic(), heard_right)


def test_the_gate_runs_on_a_script_with_a_name_on_no_list(tmp_path, monkeypatch):
    """The Names rule is the upload's: a take is gated on what it must say."""
    script = tmp_path / "script.md"
    script.write_text(
        V09_SCRIPT.read_text(encoding="utf-8").replace("Names: 'Heph', 'START HERE'\n", ""), "utf-8"
    )
    assert "'Heph' is spoken as a name" in str(tg.LINT.check(script.read_text()))
    saved = tmp_path / "words.json"
    saved.write_text(json.dumps(v09_words()), encoding="utf-8")
    media = tmp_path / "final.mp4"
    media.write_bytes(b"")
    assert tg.main([str(script), str(media), "--words-in", str(saved), *HEPH]) == 0


def test_a_recheck_with_no_media_file_says_it_was_skipped(tmp_path, capsys):
    saved = tmp_path / "words.json"
    saved.write_text(json.dumps(misheard_anthropic()), encoding="utf-8")
    missing = tmp_path / "missing.mp4"
    assert tg.main([str(V09_SCRIPT), str(missing), "--words-in", str(saved), *HEPH]) == 1
    assert "no such file; small.en recheck skipped" in capsys.readouterr().err


# ---------- CUDA load failure -> CPU fallback and --device ----------
def install_cuda_failing_whisper(
    monkeypatch,
    *,
    fail_on: str = "encode",
    error_text: str = "Library libcublas.so.12 is not found or cannot be loaded",
):
    """Stub WhisperModel that succeeds or fails like ctranslate2 when CUDA libraries are absent."""
    calls: list[tuple[str, str, str]] = []

    class Word:
        def __init__(self, word: str, start: float, end: float):
            self.word = word
            self.start = start
            self.end = end

    class Segment:
        def __init__(self, text: str, words: list[Word]):
            self.text = text
            self.words = words

    class Model:
        def __init__(self, name, device="auto", compute_type="default"):
            calls.append(("init", name, device))
            if device != "cpu" and fail_on == "init":
                raise RuntimeError(error_text)
            self.name = name
            self.device = device
            self.compute_type = compute_type

        def transcribe(self, audio, **kw):
            calls.append(("transcribe", self.name, self.device))
            device = self.device

            def generate():
                if device != "cpu" and fail_on == "encode":
                    raise RuntimeError(error_text)
                yield Segment("hello world", [Word(" hello", 0.0, 0.2), Word(" world", 0.2, 0.4)])

            return generate(), None

    fake = type(sys)("faster_whisper")
    fake.WhisperModel = Model  # ty: ignore[missing-attribute]
    monkeypatch.setitem(sys.modules, "faster_whisper", fake)
    monkeypatch.setattr(tg, "decode", lambda media: [0.0] * 16000)
    return calls


def test_cuda_lazy_load_failure_falls_back_to_cpu_and_returns_words(monkeypatch, capsys):
    calls = install_cuda_failing_whisper(monkeypatch, fail_on="encode")
    words = tg.transcribe(pathlib.Path("take.mp4"))
    assert [w["word"] for w in words] == ["hello", "world"]
    assert calls == [
        ("init", "base.en", "auto"),
        ("transcribe", "base.en", "auto"),
        ("init", "base.en", "cpu"),
        ("transcribe", "base.en", "cpu"),
    ]
    err = capsys.readouterr().err
    assert "fell back to CPU" in err
    assert "Library libcublas.so.12 is not found or cannot be loaded" in err
    assert len(err.strip().splitlines()) == 1


def test_cuda_init_load_failure_falls_back_to_cpu(monkeypatch, capsys):
    calls = install_cuda_failing_whisper(monkeypatch, fail_on="init")
    words = tg.transcribe(pathlib.Path("take.mp4"))
    assert [w["word"] for w in words] == ["hello", "world"]
    assert calls == [
        ("init", "base.en", "auto"),
        ("init", "base.en", "cpu"),
        ("transcribe", "base.en", "cpu"),
    ]
    assert "fell back to CPU" in capsys.readouterr().err


def test_gate_cli_falls_back_to_cpu_and_passes(tmp_path, monkeypatch, capsys):
    install_cuda_failing_whisper(monkeypatch, fail_on="encode")
    script = tmp_path / "script.md"
    script.write_text(
        "### Segment 1 (0:00 – 0:05): Opening\n"
        "- **Environment & Lighting:** desk.\n"
        "- **Avatar (Wardrobe & Physicality):** jacket.\n"
        "- **Visual Overlay:** None.\n"
        '- **Spoken Script:** "Hello world."\n'
        "- **Vocal Direction:** steady.\n",
        encoding="utf-8",
    )
    media = tmp_path / "take.mp4"
    media.write_bytes(b"x")
    assert tg.main([str(script), str(media)]) == 0
    io = capsys.readouterr()
    assert "fell back to CPU" in io.err
    assert "Library libcublas.so.12 is not found or cannot be loaded" in io.err
    assert "2 words heard word for word" in io.out


def test_span_hearer_falls_back_to_cpu_once_across_calls(monkeypatch, capsys):
    calls = install_cuda_failing_whisper(monkeypatch, fail_on="encode")
    hear = tg.span_hearer(pathlib.Path("take.mp4"), "small.en")
    assert hear(0.0, 0.5) == "hello world"
    assert hear(0.5, 1.0) == "hello world"
    assert calls == [
        ("init", "small.en", "auto"),
        ("transcribe", "small.en", "auto"),
        ("init", "small.en", "cpu"),
        ("transcribe", "small.en", "cpu"),
        ("transcribe", "small.en", "cpu"),
    ]
    assert len(capsys.readouterr().err.strip().splitlines()) == 1


def test_device_cuda_reraises_instead_of_falling_back(tmp_path, monkeypatch, capsys):
    calls = install_cuda_failing_whisper(monkeypatch, fail_on="encode")
    with pytest.raises(RuntimeError, match="libcublas\\.so\\.12"):
        tg.transcribe(pathlib.Path("take.mp4"), device="cuda")
    assert calls == [("init", "base.en", "cuda"), ("transcribe", "base.en", "cuda")]
    assert capsys.readouterr().err == ""

    calls.clear()
    media = tmp_path / "take.mp4"
    media.write_bytes(b"x")
    assert tg.main([str(V09_SCRIPT), str(media), "--device", "cuda"]) == 2
    err = capsys.readouterr().err
    assert "Library libcublas.so.12 is not found or cannot be loaded" in err
    assert "fell back to CPU" not in err
    assert all(dev == "cuda" for _, _, dev in calls)


def test_device_cpu_skips_auto_and_prints_no_fallback(tmp_path, monkeypatch, capsys):
    calls = install_cuda_failing_whisper(monkeypatch, fail_on="encode")
    media = tmp_path / "take.mp4"
    media.write_bytes(b"x")
    assert tg.main(["--expect-silence", str(media), "--device", "cpu"]) == 1
    assert calls == [("init", "base.en", "cpu"), ("transcribe", "base.en", "cpu")]
    assert "fell back to CPU" not in capsys.readouterr().err


def test_unrelated_runtime_error_does_not_fall_back_to_cpu(monkeypatch):
    calls = install_cuda_failing_whisper(
        monkeypatch, fail_on="encode", error_text="corrupt model weights"
    )
    with pytest.raises(RuntimeError, match="corrupt model weights"):
        tg.transcribe(pathlib.Path("take.mp4"))
    assert calls == [("init", "base.en", "auto"), ("transcribe", "base.en", "auto")]


@pytest.mark.parametrize(
    "error_text",
    [
        "CUDA failed with error out of memory",
        "cuBLAS failed with status CUBLAS_STATUS_ALLOC_FAILED",
        "cuBLAS failed with status CUBLAS_STATUS_EXECUTION_FAILED",
        "cuBLAS failed with status CUBLAS_STATUS_NOT_SUPPORTED",
    ],
)
def test_cuda_oom_and_execution_errors_do_not_fall_back_to_cpu(monkeypatch, capsys, error_text):
    calls = install_cuda_failing_whisper(monkeypatch, fail_on="encode", error_text=error_text)
    with pytest.raises(RuntimeError, match=error_text):
        tg.transcribe(pathlib.Path("take.mp4"))
    assert calls == [("init", "base.en", "auto"), ("transcribe", "base.en", "auto")]
    assert "fell back to CPU" not in capsys.readouterr().err


@pytest.mark.parametrize(
    "error_text",
    [
        "Library cublas64_12.dll is not found or cannot be loaded",
        "CUDA failed with error CUDA driver version is insufficient for CUDA runtime version",
    ],
)
def test_cuda_driver_and_windows_dll_errors_fall_back_to_cpu(monkeypatch, capsys, error_text):
    calls = install_cuda_failing_whisper(monkeypatch, fail_on="encode", error_text=error_text)
    words = tg.transcribe(pathlib.Path("take.mp4"))
    assert [w["word"] for w in words] == ["hello", "world"]
    assert calls == [
        ("init", "base.en", "auto"),
        ("transcribe", "base.en", "auto"),
        ("init", "base.en", "cpu"),
        ("transcribe", "base.en", "cpu"),
    ]
    assert "fell back to CPU" in capsys.readouterr().err


@pytest.mark.parametrize("fail_on", ["init", "encode"])
def test_recheck_device_cuda_fails_loudly(tmp_path, monkeypatch, capsys, fail_on):
    calls = install_cuda_failing_whisper(monkeypatch, fail_on=fail_on)
    saved = tmp_path / "words.json"
    saved.write_text(json.dumps(misheard_anthropic()), encoding="utf-8")
    media = tmp_path / "final.mp4"
    media.write_bytes(b"x")
    code = tg.main(
        [str(V09_SCRIPT), str(media), "--words-in", str(saved), *HEPH, "--device", "cuda"]
    )
    assert code == 2
    err = capsys.readouterr().err
    assert "small.en recheck could not run" in err
    assert "Library libcublas.so.12 is not found or cannot be loaded" in err
    assert "fell back to CPU" not in err
    assert ("init", "small.en", "cuda") in calls
    assert all(dev == "cuda" for _, _, dev in calls)


def test_recheck_passes_device_cpu_to_span_hearer(tmp_path, monkeypatch, capsys):
    calls = install_cuda_failing_whisper(monkeypatch, fail_on="encode")
    script = tmp_path / "script.md"
    script.write_text(
        "### Segment 1 (0:00 – 0:05): Opening\n"
        "- **Environment & Lighting:** desk.\n"
        "- **Avatar (Wardrobe & Physicality):** jacket.\n"
        "- **Visual Overlay:** None.\n"
        '- **Spoken Script:** "Hello world."\n'
        "- **Vocal Direction:** steady.\n",
        encoding="utf-8",
    )
    saved = tmp_path / "words.json"
    saved.write_text(json.dumps([{"word": "hello", "start": 0.0, "end": 0.2}]), encoding="utf-8")
    media = tmp_path / "take.mp4"
    media.write_bytes(b"x")
    code = tg.main([str(script), str(media), "--words-in", str(saved), "--device", "cpu"])
    assert code == 0
    assert calls == [("init", "small.en", "cpu"), ("transcribe", "small.en", "cpu")]
    assert "fell back to CPU" not in capsys.readouterr().err


def test_cuda_model_released_before_cpu_load(monkeypatch):
    import weakref

    refs: list[weakref.ref] = []
    alive_at_cpu_init: list[bool] = []

    class Word:
        def __init__(self, word: str, start: float, end: float):
            self.word, self.start, self.end = word, start, end

    class Segment:
        def __init__(self, text: str, words: list[Word]):
            self.text, self.words = text, words

    class Model:
        def __init__(self, name, device="auto", compute_type="default"):
            if device == "cpu":
                alive_at_cpu_init.append(any(r() is not None for r in refs))
            else:
                refs.append(weakref.ref(self))
            self.device = device

        def transcribe(self, audio, **kw):
            device = self.device

            def generate():
                if device != "cpu":
                    raise RuntimeError("Library libcublas.so.12 is not found or cannot be loaded")
                yield Segment("hello", [Word(" hello", 0.0, 0.2)])

            return generate(), None

    fake = type(sys)("faster_whisper")
    fake.WhisperModel = Model  # ty: ignore[missing-attribute]
    monkeypatch.setitem(sys.modules, "faster_whisper", fake)
    monkeypatch.setattr(tg, "decode", lambda media: [0.0] * 16000)

    words = tg.transcribe(pathlib.Path("take.mp4"))
    assert [w["word"] for w in words] == ["hello"]
    assert alive_at_cpu_init == [False]
