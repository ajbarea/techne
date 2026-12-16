"""Gate a take or the final mix on what a listener hears: transcribe it, diff it against the script.

Usage:
  uv run --no-project --python '>=3.10' --with faster-whisper \\
      python3 transcript_gate.py SCRIPT MEDIA [options]
  uv run --no-project --python '>=3.10' --with faster-whisper \\
      python3 transcript_gate.py --expect-silence MEDIA
Options:
  --segment S2        compare one take with that segment's line only
  --version Short     the script's version (cut) to check; needed when it holds several
  --key TERM          a term that must be heard (repeatable; adds to the script's 'Key terms:' line)
  --alias HEARD=WRITTEN  a name whisper always mishears, such as 'heff=Heph' (repeatable)
  --max-wer RATE      allowed word error rate (default 0: word for word)
  --words-out FILE    save the word stamps (JSON) for the overlay renderer's captions, each start
                      moved out of any silence whisper stretched it into
  --words-in FILE     reuse saved word stamps instead of transcribing
  --recheck-model M   on a failing word, transcribe that span again with M (default small.en;
                      'none' skips it) before calling the word lost; it reads MEDIA at the
                      stamps' times, so --words-in must share MEDIA's timeline
  --device D          whisper device: auto (default; falls back to cpu if CUDA cannot load), cpu,
                      or cuda

Exits 0 when the transcript passes, 1 when it fails, 2 on a usage error. Whisper runs with its
voice-activity filter on, since without it whisper writes stock lines over music and silence.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import pathlib
import re
import subprocess
import sys
from dataclasses import dataclass, field

HERE = pathlib.Path(__file__).resolve().parent
MODEL = "base.en"
#: A failing word's span is heard again with this larger model before the word counts as lost:
#: base.en misplaces 30 s windows and mishears a word a cut moved ('Anthropic' as 'and thropic').
RECHECK_MODEL = "small.en"
#: A failing run is heard with the words either side of it whole, plus this much (seconds): a
#: span cut at a word's edge loses that word, and can lose the word after it.
RECHECK_PAD = 0.5
#: Lines whisper writes over music, silence or noise that nobody said.
STOCK_PHRASES = (
    "thank you for watching",
    "thanks for watching",
    "see you in the next video",
    "see you next time",
    "please subscribe",
    "like and subscribe",
    "subscribe to my channel",
    "don't forget to subscribe",
    "subtitles by",
    "transcribed by",
    "amara org",
)


def _sibling(name: str):
    spec = importlib.util.spec_from_file_location(f"vids_{name}", HERE / f"{name}.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # a dataclass looks its module up here
    spec.loader.exec_module(module)
    return module


#: The lint and its word rules: tokens and contains are shared, so the lint and the gate read a
#: script's words the same way.
LINT = _sibling("check_script")
number_words = LINT.number_words
tokens = LINT.tokens
contains = LINT.contains
#: cut.py's speech envelope and its late-audio pad, loaded once.
CUT = _sibling("cut")


def apply_aliases(heard: list[str], aliases: dict[tuple[str, ...], list[str]]) -> list[str]:
    """Replace each heard phrase with its written form, longest phrase first."""
    out, i = [], 0
    order = sorted(aliases, key=len, reverse=True)
    while i < len(heard):
        for phrase in order:
            if tuple(heard[i : i + len(phrase)]) == phrase:
                out += aliases[phrase]
                i += len(phrase)
                break
        else:
            out.append(heard[i])
            i += 1
    return out


@dataclass
class Diff:
    """A word-level alignment: each edit is (op, expected words, heard words)."""

    words: int
    edits: list[tuple[str, list[str], list[str]]]
    #: for each edit, the heard words it covers as [first, end) indexes
    spans: list[tuple[int, int]] = field(default_factory=list)

    @property
    def errors(self) -> int:
        return sum(
            max(len(a), len(b)) if op == "sub" else len(a) + len(b) for op, a, b in self.edits
        )

    @property
    def wer(self) -> float:
        return self.errors / self.words if self.words else float(bool(self.edits))


def align(expected: list[str], heard: list[str]) -> Diff:
    """Minimum-edit word alignment (the WER definition), with the edits merged into runs."""
    n, m = len(expected), len(heard)
    cost = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n + 1):
        cost[i][0] = i
    for j in range(m + 1):
        cost[0][j] = j
    for i in range(1, n + 1):
        row, above = cost[i], cost[i - 1]
        for j in range(1, m + 1):
            same = expected[i - 1] == heard[j - 1]
            row[j] = min(above[j - 1] + (not same), above[j] + 1, row[j - 1] + 1)
    steps: list[tuple[str, str | None, str | None]] = []
    i, j = n, m
    while i or j:
        if i and j and cost[i][j] == cost[i - 1][j - 1] + (expected[i - 1] != heard[j - 1]):
            op = "ok" if expected[i - 1] == heard[j - 1] else "sub"
            steps.append((op, expected[i - 1], heard[j - 1]))
            i, j = i - 1, j - 1
        elif i and cost[i][j] == cost[i - 1][j] + 1:
            steps.append(("missing", expected[i - 1], None))
            i -= 1
        else:
            steps.append(("extra", None, heard[j - 1]))
            j -= 1
    edits: list[tuple[str, list[str], list[str]]] = []
    spans: list[list[int]] = []
    j = 0  # heard words consumed so far
    for op, a, b in reversed(steps):
        if op == "ok":
            edits.append(("ok", [], []))
            spans.append([j, j + 1])
            j += 1
            continue
        kind = "sub" if op == "sub" else op
        if edits and edits[-1][0] in ("sub", "missing", "extra") and edits[-1][0] == kind:
            prev = edits[-1]
        else:
            prev = (kind, [], [])
            edits.append(prev)
            spans.append([j, j])
        if a is not None:
            prev[1].append(a)
        if b is not None:
            prev[2].append(b)
            j += 1
            spans[-1][1] = j
    kept = [i for i, e in enumerate(edits) if e[0] != "ok"]
    return Diff(n, [edits[i] for i in kept], [(spans[i][0], spans[i][1]) for i in kept])


def judge(
    expected_text: str,
    heard_text: str,
    keys: list[str],
    aliases: dict[tuple[str, ...], list[str]],
    max_wer: float,
) -> list[str]:
    """Every reason the transcript fails; an empty list passes."""
    expected = tokens(expected_text)
    heard = apply_aliases(tokens(heard_text), aliases)
    problems = []
    for key in keys:
        want = tokens(key)
        need = contains(expected, want)
        if need == 0:
            problems.append(f"key term '{key}' is not in the spoken lines being checked")
        elif contains(heard, want) < need:
            problems.append(f"key term '{key}' was not heard ({contains(heard, want)} of {need})")
    for phrase in STOCK_PHRASES:
        words = tokens(phrase)
        if contains(heard, words) > contains(expected, words):
            problems.append(f"heard '{phrase}', a line whisper invents over music or silence")
    diff = align(expected, heard)
    if diff.wer > max_wer:
        problems.append(
            f"word error rate {diff.wer:.1%} over {diff.words} words (allowed {max_wer:.1%})"
        )
        for op, a, b in diff.edits:
            if op == "sub":
                problems.append(f"  said '{' '.join(a)}', heard '{' '.join(b)}'")
            elif op == "missing":
                problems.append(f"  not heard: '{' '.join(a)}'")
            else:
                problems.append(f"  heard but not in the script: '{' '.join(b)}'")
    return problems


def stamped_tokens(
    words: list[dict], aliases: dict[tuple[str, ...], list[str]]
) -> list[tuple[str, float, float]]:
    """The heard words as (token, start, end), aliases applied; a phrase an alias rewrites spans
    its words' times, and each written word takes that whole span."""
    merged: list[dict] = []
    for w in words:  # whisper's '300' ',000' is one number, as tokens() reads the joined text
        if merged and re.match(r"^\s*,\d{3}\b", w["word"]) and merged[-1]["word"][-1:].isdigit():
            merged[-1] = {
                **merged[-1],
                "word": merged[-1]["word"] + w["word"].strip(),
                "end": w["end"],
            }
        else:
            merged.append(w)
    flat = [(t, w["start"], w["end"]) for w in merged for t in tokens(w["word"])]
    out, i = [], 0
    order = sorted(aliases, key=len, reverse=True)
    while i < len(flat):
        for phrase in order:
            if tuple(t for t, _, _ in flat[i : i + len(phrase)]) == phrase:
                start, end = flat[i][1], flat[i + len(phrase) - 1][2]
                out += [(t, start, end) for t in aliases[phrase]]
                i += len(phrase)
                break
        else:
            out.append(flat[i])
            i += 1
    return out


def recheck(
    expected_text: str,
    stamped: list[tuple[str, float, float]],
    hear,
    end: float,
    model: str = RECHECK_MODEL,
    aliases: dict[tuple[str, ...], list[str]] | None = None,
):
    """The heard words with each misheard or unheard run put back as written, plus a note per run,
    when HEAR(start, stop) (the larger model on that span alone, ALIASES applied) hears exactly
    the script's words for the span.

    The span holds the run, the words either side whole, and the pad; a word the pad cuts into may
    go unheard at either edge, but nothing else may differ. So a dropped repeat ('no no no'), a
    line whisper invents and a word the speaker ad-libbed all stay as base.en heard them: only a
    span the larger model hears as written replaces base.en's fragments ('and thropic')."""
    aliases = aliases or {}
    heard = [t for t, _, _ in stamped]
    fixed, notes, shift = list(heard), [], 0
    diff = align(tokens(expected_text), heard)
    runs: list[tuple[list[str], list[str], int, int]] = []  # edits with no word heard right between
    for (_, want, got), (j0, j1) in zip(diff.edits, diff.spans, strict=True):
        if runs and runs[-1][3] == j0:
            runs[-1] = (runs[-1][0] + want, runs[-1][1] + got, runs[-1][2], j1)
        else:
            runs.append((list(want), list(got), j0, j1))
    for want, got, j0, j1 in runs:
        if not want:  # only words the script lacks: an invented line is not a mishearing
            continue
        start = stamped[j0 - 1][1] if j0 > 0 else 0.0  # the word before, whole
        stop = stamped[j1][2] if j1 < len(stamped) else end  # the word after, whole
        lo, hi = max(start - RECHECK_PAD, 0.0), stop + RECHECK_PAD
        again = apply_aliases(tokens(hear(lo, hi)), aliases)
        if not heard_as_written(again, script_in_span(runs, heard, stamped, lo, hi, j0)):
            continue
        fixed[j0 + shift : j1 + shift] = want
        shift += len(want) - (j1 - j0)
        was = f"heard '{' '.join(got)}'" if got else "missed it"
        at = stamped[j0][1] if j1 > j0 else stamped[j0 - 1][2] if j0 > 0 else 0.0
        notes.append(f"'{' '.join(want)}' at {at:.1f} s: {MODEL} {was}, {model} hears it")
    return fixed, notes


def heard_as_written(again: list[str], script: list[tuple[str, bool]]) -> bool:
    """Whether AGAIN is SCRIPT's words exactly, but for words the span's edges cut into (flagged
    True), which may be missing from either end."""
    n = len(script)
    lead = next((i for i, (_, cut) in enumerate(script) if not cut), n)
    trail = next((i for i, (_, cut) in enumerate(reversed(script)) if not cut), n)
    words = [t for t, _ in script]
    return any(
        again == words[i : n - k] for i in range(lead + 1) for k in range(min(trail, n - i) + 1)
    )


def script_in_span(runs, heard, stamped, lo: float, hi: float, this: int) -> list[tuple[str, bool]]:
    """The script's words for the heard words between LO and HI s, each with whether the span's
    edge cuts into it: a word heard right is itself, and a failing run (this one, starting at
    heard index THIS, whatever its times) is the words the script has there, whole, so two runs in
    one span never share one word the larger model hears."""
    by_start = {j0: (want, j1) for want, _, j0, j1 in runs}

    def inside(i: int) -> bool:
        return 0 <= i < len(stamped) and stamped[i][2] > lo and stamped[i][1] < hi

    out: list[tuple[str, bool]] = []
    k = 0
    while k <= len(heard):
        if k in by_start:
            want, j1 = by_start.pop(k)
            heard_there = any(inside(i) for i in range(k, j1))
            missed_there = j1 == k and (inside(k) or inside(k - 1))
            if k == this or heard_there or missed_there:
                out += [(t, False) for t in want]
            if j1 > k:
                k = j1
                continue
        if inside(k):
            out.append((heard[k], stamped[k][1] < lo or stamped[k][2] > hi))
        k += 1
    return out


#: ctranslate2 raises RuntimeError with one of these patterns when CUDA libraries cannot load
#: (either at model init or lazily on the first encode()). Execution/OOM errors are excluded
#: so they surface rather than silently falling back.
_CUDA_LOAD_RE = re.compile(
    r"Library .*(?:cublas|cudnn|cuda|nccl).* is not found or cannot be loaded|"
    r"CUDA driver version is insufficient",
    re.IGNORECASE,
)


def _is_cuda_load_error(err: RuntimeError) -> bool:
    return bool(_CUDA_LOAD_RE.search(str(err)))


def _whisper_transcriber(model_name: str, device: str = "auto"):
    """Return RUN(audio, **kw) -> list[Segment] for MODEL_NAME, falling back from device='auto'
    to 'cpu' when CUDA library loading fails (at model init or lazily on the first transcribe)."""
    from faster_whisper import WhisperModel  # ty: ignore[import-not-found]

    active = device

    def load(target_device: str):
        return WhisperModel(model_name, device=target_device, compute_type="int8")

    def fallback_or_raise(err: RuntimeError, *, loaded: bool = True):
        nonlocal active, model
        if active != "auto" or not _is_cuda_load_error(err):
            raise err
        why = " ".join(str(err).split())
        print(f"transcript_gate.py: fell back to CPU ({why})", file=sys.stderr)
        active = "cpu"
        if loaded:
            del model
        model = load("cpu")

    try:
        model = load(active)
    except RuntimeError as err:
        fallback_or_raise(err, loaded=False)

    def run(audio, **kwargs) -> list:
        def attempt() -> list:
            segments, _ = model.transcribe(
                audio,
                language="en",
                vad_filter=True,
                condition_on_previous_text=False,
                **kwargs,
            )
            return list(segments)

        try:
            return attempt()
        except RuntimeError as err:
            fallback_or_raise(err)
            return attempt()

    return run


def span_hearer(media: pathlib.Path, model_name: str, device: str = "auto"):
    """HEAR(start, stop): MODEL_NAME's words for that span of MEDIA, heard alone."""
    run = _whisper_transcriber(model_name, device=device)
    audio = decode(media)

    def hear(start: float, stop: float) -> str:
        clip = audio[int(start * 16000) : int(stop * 16000)]
        return " ".join(s.text for s in run(clip))

    return hear


def decode(media: pathlib.Path):
    """MEDIA's audio as 16 kHz mono float32, decoded by ffmpeg."""
    import numpy as np  # ty: ignore[import-not-found]

    raw = subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-i",
            str(media),
            "-af",
            CUT.LATE_AUDIO_PAD,  # stamps count from the media's 0, as cut.py's do
            "-f",
            "s16le",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-",
        ],
        capture_output=True,
        check=True,
        timeout=600,
    ).stdout
    return np.frombuffer(raw, np.int16).astype(np.float32) / 32768


def transcribe(media: pathlib.Path, device: str = "auto") -> list[dict]:
    """Word stamps [{word, start, end}] from faster-whisper, voice-activity filter on."""
    run = _whisper_transcriber(MODEL, device=device)
    segments = run(decode(media), word_timestamps=True)
    return [
        {"word": w.word.strip(), "start": round(w.start, 3), "end": round(w.end, 3)}
        for s in segments
        for w in s.words or []
    ]


def snapped(words: list[dict], media: pathlib.Path) -> list[dict]:
    """WORDS with each start that whisper put in silence moved to where the speech begins, so a
    caption lights a word as it is said. Read the stamps from the cut before the song is mixed:
    under music no window is silent, and nothing moves."""
    cut = CUT
    end = max((w["end"] for w in words), default=0.0) + 1.0
    return cut.snap_starts(words, cut.envelope(media, 0.0, end), cut.SPEECH_DB)


def parse_aliases(pairs: list[str]) -> dict[tuple[str, ...], list[str]]:
    out = {}
    for pair in pairs:
        heard, sep, written = pair.partition("=")
        if not sep or not tokens(heard) or not tokens(written):
            raise ValueError(f"--alias wants HEARD=WRITTEN, got '{pair}'")
        out[tuple(tokens(heard))] = tokens(written)
    return out


def word_list(raw) -> list[dict]:
    """Word stamps as [{word, start, end}], from that shape or overlay.py's [word, start, end]."""
    if not isinstance(raw, list):
        raise ValueError("word stamps must be a JSON list")
    out = []
    for i, w in enumerate(raw):
        if isinstance(w, dict) and {"word", "start", "end"} <= w.keys():
            word, start, end = w["word"], w["start"], w["end"]
        elif isinstance(w, (list, tuple)) and len(w) == 3:
            word, start, end = w
        else:
            raise ValueError(f"word {i} is neither {{word, start, end}} nor [word, start, end]")
        out.append({"word": str(word).strip(), "start": float(start), "end": float(end)})
    return out


def owed_terms(terms: list[str], expected: str) -> list[str]:
    """The script's key terms the lines being checked say: a version or a segment owes only those.
    The lint makes sure every term is said by some line, so none is owed nowhere."""
    said = tokens(expected)
    return [t for t in terms if contains(said, tokens(t))]


class SetupError(Exception):
    """An input or the tooling failed, not the take: exit 2, so nobody retakes a good clip."""


def read_words(args) -> list[dict]:
    """The words heard in MEDIA (whisper, or --words-in), saved to --words-out; or SetupError."""
    inputs = [pathlib.Path(p) for p in args.paths] + ([args.words_in] if args.words_in else [])
    why = args.words_out and _sibling("outpath").refusal(args.words_out, inputs)
    if why:
        raise SetupError(f"--words-out {args.words_out} {why}")
    media = pathlib.Path(args.paths[-1])
    source = args.words_in or media
    try:
        if args.words_in:
            words = word_list(json.loads(args.words_in.read_text(encoding="utf-8")))
        elif not media.is_file():
            raise SetupError(f"{media}: no such file")
        else:
            kw = {} if args.device == "auto" else {"device": args.device}
            words = transcribe(media, **kw)
        if args.words_out:
            if not args.words_in:
                words = snapped(words, media)
            args.words_out.write_text(json.dumps(words, indent=1) + "\n", encoding="utf-8")
    except SetupError:
        raise
    except Exception as err:
        # a missing faster-whisper, a model download, ffmpeg, a file: not the take's fault
        raise SetupError(
            f"{source}: could not read the inputs: {type(err).__name__}: {err}"
        ) from None
    return words


def what_to_hear(args) -> tuple[str, list[str]]:
    """The spoken words the take must hold and the key terms it owes, from a script that passes
    the lint (the gate holds the script to the same grammar as --prompt); or SetupError. Runs
    before any transcription, so a script or flag error costs no whisper run."""
    path = pathlib.Path(args.paths[0])
    try:
        script = LINT.checked(path.read_text(encoding="utf-8"), names=False)
        terms = LINT.key_terms(script)
    except (OSError, ValueError) as err:
        raise SetupError(f"{path}: {err}") from None
    try:
        lines = LINT.spoken_lines(script, args.version)
    except ValueError as err:
        raise SetupError(f"{path}: {err} with --version") from None
    if args.segment:
        key = LINT.segment_number(args.segment)
        lines = [ln for ln in lines if key is not None and ln[0] == key]
        if not lines:
            raise SetupError(f"{path}: no segment {args.segment}")
    if not lines:
        raise SetupError(f"{path}: no spoken lines found")
    expected = " ".join(text for _, text in lines)
    keys = list(dict.fromkeys(args.key + owed_terms(terms, expected)))
    unsaid = [k for k in keys if not contains(tokens(expected), tokens(k))]
    if unsaid:
        raise SetupError(f"{path}: key terms no spoken line says: {', '.join(unsaid)}")
    return expected, keys


class RecheckUnavailable(Exception):
    """The larger model could not hear a span: its download, its load or ffmpeg failed."""


def rechecked(args, media, words, expected, keys, aliases) -> list[str] | None:
    """The problems left once each failing span is heard again with --recheck-model (an empty
    list passes), or None when the model or the audio cannot be had, so the first verdict
    stands; raises SetupError when --device cuda fails. Only those failures are caught: an
    error in the recheck's own logic surfaces."""
    stamped = stamped_tokens(words, aliases)
    end = max((w["end"] for w in words), default=0.0) + 1.0

    def unavailable(err: Exception) -> None:
        if args.device == "cuda":
            raise SetupError(
                f"{media}: {args.recheck_model} recheck could not run: {type(err).__name__}: {err}"
            ) from None
        print(f"{media}: {args.recheck_model} recheck could not run: {err}", file=sys.stderr)
        return None

    try:
        hear = (
            span_hearer(media, args.recheck_model)
            if args.device == "auto"
            else span_hearer(media, args.recheck_model, device=args.device)
        )
    except Exception as err:  # a model download, a missing package or ffmpeg
        return unavailable(err)

    def guarded(start: float, stop: float) -> str:
        try:
            return hear(start, stop)
        except Exception as err:
            raise RecheckUnavailable(err) from err

    try:
        fixed, notes = recheck(expected, stamped, guarded, end, args.recheck_model, aliases)
    except RecheckUnavailable as err:
        cause = err.__cause__ if isinstance(err.__cause__, Exception) else err
        return unavailable(cause)
    for note in notes:
        print(f"{media}: {note}")
    return judge(expected, " ".join(fixed), keys, {}, args.max_wer)


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="transcript_gate.py", description=__doc__.splitlines()[0])
    ap.add_argument("paths", nargs="+", metavar="SCRIPT MEDIA")
    ap.add_argument("--expect-silence", action="store_true")
    ap.add_argument("--segment")
    ap.add_argument("--version")
    ap.add_argument("--key", action="append", default=[])
    ap.add_argument("--alias", action="append", default=[])
    ap.add_argument("--max-wer", type=float, default=0.0)
    ap.add_argument("--words-out", type=pathlib.Path)
    ap.add_argument("--words-in", type=pathlib.Path)
    ap.add_argument("--recheck-model", default=RECHECK_MODEL)
    ap.add_argument("--device", choices=("auto", "cpu", "cuda"), default="auto")
    args = ap.parse_args(argv)
    want = 1 if args.expect_silence else 2
    if len(args.paths) != want or not 0 <= args.max_wer <= 1:
        ap.print_usage(sys.stderr)
        return 2
    media = pathlib.Path(args.paths[-1])
    try:
        aliases = parse_aliases(args.alias)
        if any(not tokens(k) for k in args.key):
            raise SetupError("--key needs a term with words in it")
        expected, keys = ("", []) if args.expect_silence else what_to_hear(args)
        words = read_words(args)
    except (SetupError, ValueError) as err:  # each message names the file it is about
        print(err, file=sys.stderr)
        return 2
    heard = " ".join(w["word"] for w in words)
    if args.expect_silence:
        if words:
            print(f"{media}: speech heard where none belongs: '{heard}'", file=sys.stderr)
            return 1
        print(f"{media}: ok, no speech")
        return 0
    problems = judge(expected, heard, keys, aliases, args.max_wer)
    if problems and args.recheck_model != "none" and not media.is_file():
        print(f"{media}: no such file; {args.recheck_model} recheck skipped", file=sys.stderr)
    elif problems and args.recheck_model != "none":
        try:
            again = rechecked(args, media, words, expected, keys, aliases)
        except SetupError as err:
            print(err, file=sys.stderr)
            return 2
        problems = problems if again is None else again
    for problem in problems:
        print(f"{media}: {problem}", file=sys.stderr)
    if not problems:
        within = "word for word" if args.max_wer == 0 else f"within {args.max_wer:.1%} word error"
        print(f"{media}: ok, {len(tokens(expected))} words heard {within}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
