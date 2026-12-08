"""Gate a take or the final mix on what a listener hears: transcribe it, diff it against the script.

Usage:
  uv run --with faster-whisper python3 transcript_gate.py SCRIPT MEDIA [options]
  uv run --with faster-whisper python3 transcript_gate.py --expect-silence MEDIA
Options:
  --segment S2        compare one take with that segment's line only
  --version Short     the script's version (cut) to check; needed when it holds several
  --key TERM          a term that must be heard (repeatable; adds to the script's 'Key terms:' line)
  --alias HEARD=WRITTEN  a name whisper always mishears, such as 'heff=Heph' (repeatable)
  --max-wer RATE      allowed word error rate (default 0: word for word)
  --words-out FILE    save the word stamps (JSON) for the overlay renderer's captions
  --words-in FILE     reuse saved word stamps instead of transcribing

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
from dataclasses import dataclass

HERE = pathlib.Path(__file__).resolve().parent
MODEL = "base.en"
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
TOKEN = re.compile(r"[a-z0-9]+(?:'[a-z0-9]+)*")
ONES = (
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
    "fifteen sixteen seventeen eighteen nineteen"
).split()
TENS = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()
SCALES = ((10**9, "billion"), (10**6, "million"), (1000, "thousand"))


def _sibling(name: str):
    spec = importlib.util.spec_from_file_location(f"vids_{name}", HERE / f"{name}.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def number_words(n: int) -> list[str]:
    """English cardinal words for N, as a listener hears '300,000': three hundred thousand."""
    if n < 20:
        return [ONES[n]]
    if n < 100:
        return [TENS[n // 10]] + ([ONES[n % 10]] if n % 10 else [])
    if n < 1000:
        return [ONES[n // 100], "hundred"] + (number_words(n % 100) if n % 100 else [])
    for size, name in SCALES:
        if n >= size:
            head, rest = divmod(n, size)
            return number_words(head) + [name] + (number_words(rest) if rest else [])
    raise ValueError(n)  # pragma: no cover - SCALES covers every n >= 1000


def tokens(text: str) -> list[str]:
    """Lower-case spoken words: punctuation dropped, numbers spelled out, hyphens split."""
    text = text.lower().replace("’", "'").replace("‘", "'")  # noqa: RUF001
    text = re.sub(r"(?<=\d)\s*,(?=\d{3}\b)", "", text)  # 300,000 or whisper's "300 ,000"
    text = re.sub(r"(?<=\d)\.(?=\d)", " point ", text)
    text = text.replace("%", " percent ").replace("&", " and ")
    out: list[str] = []
    for tok in TOKEN.findall(text.replace("-", " ")):
        if tok.isdigit():
            out += [ONES[int(d)] for d in tok] if len(tok) > 12 else number_words(int(tok))
        else:
            out.append(tok)
    return out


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
    for op, a, b in reversed(steps):
        if op == "ok":
            edits.append(("ok", [], []))
            continue
        kind = "sub" if op == "sub" else op
        if edits and edits[-1][0] in ("sub", "missing", "extra") and edits[-1][0] == kind:
            prev = edits[-1]
        else:
            prev = (kind, [], [])
            edits.append(prev)
        if a is not None:
            prev[1].append(a)
        if b is not None:
            prev[2].append(b)
    return Diff(n, [e for e in edits if e[0] != "ok"])


def contains(haystack: list[str], needle: list[str]) -> int:
    """How many times NEEDLE occurs in HAYSTACK as a run of words."""
    k = len(needle)
    return sum(haystack[i : i + k] == needle for i in range(len(haystack) - k + 1)) if k else 0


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


def transcribe(media: pathlib.Path) -> list[dict]:
    """Word stamps [{word, start, end}] from faster-whisper, voice-activity filter on."""
    from faster_whisper import WhisperModel  # ty: ignore[import-not-found]

    model = WhisperModel(MODEL, compute_type="int8")
    segments, _ = model.transcribe(
        decode(media),
        language="en",
        word_timestamps=True,
        vad_filter=True,
        condition_on_previous_text=False,
    )
    return [
        {"word": w.word.strip(), "start": round(w.start, 3), "end": round(w.end, 3)}
        for s in segments
        for w in s.words or []
    ]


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


class SetupError(Exception):
    """An input or the tooling failed, not the take: exit 2, so nobody retakes a good clip."""


def setup(args) -> tuple[list[dict], str | None]:
    """The words heard and the script text (None with --expect-silence), or SetupError."""
    script = None
    inputs = [pathlib.Path(p) for p in args.paths] + ([args.words_in] if args.words_in else [])
    if args.words_out and _sibling("outpath").overwrites(args.words_out, inputs):
        raise SetupError(f"--words-out {args.words_out} would overwrite an input")
    try:
        if not args.expect_silence:
            script = pathlib.Path(args.paths[0]).read_text(encoding="utf-8")
        media = pathlib.Path(args.paths[-1])
        if args.words_in:
            words = word_list(json.loads(args.words_in.read_text(encoding="utf-8")))
        elif not media.is_file():
            raise SetupError(f"{media}: no such file")
        else:
            words = transcribe(media)
        if args.words_out:
            args.words_out.write_text(json.dumps(words, indent=1) + "\n", encoding="utf-8")
    except SetupError:
        raise
    except Exception as err:
        # a missing faster-whisper, a model download, ffmpeg, a file: not the take's fault
        raise SetupError(f"could not read the inputs: {type(err).__name__}: {err}") from None
    return words, script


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
    args = ap.parse_args(argv)
    want = 1 if args.expect_silence else 2
    if len(args.paths) != want or not 0 <= args.max_wer <= 1:
        ap.print_usage(sys.stderr)
        return 2
    media = pathlib.Path(args.paths[-1])
    lint = _sibling("check_script")
    try:
        aliases = parse_aliases(args.alias)
        if any(not tokens(k) for k in args.key):
            raise SetupError("--key needs a term with words in it")
        words, script = setup(args)
        owed = lint.key_terms(script) if script is not None else []
    except (SetupError, ValueError) as err:
        print(f"{media}: {err}", file=sys.stderr)
        return 2
    heard = " ".join(w["word"] for w in words)
    if script is None:
        if words:
            print(f"{media}: speech heard where none belongs: '{heard}'", file=sys.stderr)
            return 1
        print(f"{media}: ok, no speech")
        return 0
    script_path = pathlib.Path(args.paths[0])
    try:
        lines = lint.spoken_lines(script, args.version)
    except ValueError as err:
        print(f"{script_path}: {err} with --version", file=sys.stderr)
        return 2
    if args.segment:
        key = lint.segment_number(args.segment)
        lines = [ln for ln in lines if key is not None and ln[0] == key]
        if not lines:
            print(f"{script_path}: no segment {args.segment}", file=sys.stderr)
            return 2
    if not lines:
        print(f"{script_path}: no spoken lines found", file=sys.stderr)
        return 2
    expected = " ".join(text for _, text in lines)
    if args.segment:  # the script's key terms that this one segment does not say are not owed
        owed = [k for k in owed if contains(tokens(expected), tokens(k))]
    keys = list(dict.fromkeys(args.key + owed))
    unsaid = [k for k in keys if not contains(tokens(expected), tokens(k))]
    if unsaid:  # a script or flag error, found before any take is judged
        print(f"{script_path}: key terms no spoken line says: {', '.join(unsaid)}", file=sys.stderr)
        return 2
    problems = judge(expected, heard, keys, aliases, args.max_wer)
    for problem in problems:
        print(f"{media}: {problem}", file=sys.stderr)
    if not problems:
        print(f"{media}: ok, {len(tokens(expected))} words heard as written")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
