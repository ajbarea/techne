"""Lint a Google Vids script.

Every segment fits one clip and states what Vids would otherwise invent.

Usage: python3 check_script.py script.md [script.md ...]
       python3 check_script.py --prompt S2 script.md [--version Short]
           (print segment S2's paste-ready prompt; name the version when a script has several)
The rules it enforces are in ../references/vids-rules.md.
"""

from __future__ import annotations

import math
import pathlib
import re
import sys
from dataclasses import dataclass, field

#: A Gemini Omni clip in Vids runs at most 15 seconds (Omni 1.2 Flash, 2026-11-05; 10 before).
MAX_SECONDS = 15
#: US conversational rate, about 150 words a minute; a spoken line is timed at it.
WORDS_PER_MINUTE = 150
#: Room a spoken line leaves in its clip for directed pauses and the cut.
HEADROOM_SECONDS = 1
#: Each segment's required fields, matched against its bullet labels.
FIELDS = {
    "Environment & Lighting": re.compile(r"environment", re.I),
    "Avatar (Wardrobe & Physicality)": re.compile(r"wardrobe|physicality", re.I),
    "Visual Overlay": re.compile(r"overlay", re.I),
    "Spoken Script": re.compile(r"\bspoken", re.I),
    "Vocal Direction": re.compile(r"vocal", re.I),
}
#: Fields whose 'At m:ss' times must fall inside their segment.
TIMED = re.compile(r"wardrobe|physicality|overlay", re.I)
SEGMENT = re.compile(r"^#{2,4}\s+(?:Segment|Scene)\b", re.I)
NUMBER = re.compile(r"^#{2,4}\s+\w+\s+S?(\d+)\b", re.I)
SPAN = re.compile(r"\((\d+):(\d{2})\s*[–—-]\s*(\d+):(\d{2})\)")  # noqa: RUF001
AT = re.compile(r"\bAt (\d+):(\d{2})\b(?!\s*[AP]M)", re.I)
TOKEN = re.compile(r"[a-z0-9]+(?:'[a-z0-9]+)*")
ONES = (
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
    "fifteen sixteen seventeen eighteen nineteen"
).split()
TENS = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()
SCALES = ((10**9, "billion"), (10**6, "million"), (1000, "thousand"))
#: A '## ' heading that is not a segment names the version (cut) the segments under it belong to.
VERSION = re.compile(r"^##\s+(?!#)(.+)$")
#: A line that tries to be the Key terms line but is not in its one form.
#: Any line that starts (after markdown markers) like a key terms line, in whatever form.
KEY_NEAR = re.compile(r"^\s*(?:(?:[>*+-]|\d+[.)]|#+)\s*)*(?:\*\*)?\s*key[\s_-]*terms?\b", re.I)
END = re.compile(r"^(#{1,6}\s|---\s*$)")
BULLET = re.compile(r"^[*-]\s+(.*)$")
LABEL = re.compile(
    r"^\*\*(.+?):\*\*\s*(.*)$|^\*\*(.+?)\*\*:\s*(.*)$|^([A-Za-z][^:`'\"*\d]{1,59}):\s*(.*)$"
)
DOUBLE = re.compile(r"[\"“”„‟«»″]")
QUOTED = re.compile(r"[\"“„]([^\"“”„]*)[\"”]")
WORD = re.compile(r"\w[\w'’-]*")  # noqa: RUF001
#: The header line naming the terms a transcript must keep: "Key terms: 'context rot', 'note'."
KEY_LINE = re.compile(r"^\s*(?:[*-]\s+)?(?:\*\*)?Key terms(?::\*\*|\*\*:|:)\s*(.*)$", re.I)
#: One quoted term in straight or curly quotes. A quote inside a term must sit between letters
#: (an apostrophe: 'Heph's note'), so "'a' and 'b'" cannot read as one term.
KEY_TERM = re.compile(r"\s*['‘]((?:[^'‘’]|(?<=\w)['’](?=\w))+)['’]\s*(?:,|$)")  # noqa: RUF001
BACKREF = re.compile(r"\b(same as|as above|as before|see segment|segment s?\d+)\b", re.I)


@dataclass
class Segment:
    line: int
    heading: str
    fields: list[tuple[str, int, str]] = field(default_factory=list)
    loose: list[tuple[int, str]] = field(default_factory=list)
    version: str = ""  # the '## ' section holding it, such as 'Long version' or 'Short'
    block: int = 0  # which '## ' section, counted, so a repeated version name shows


def segments(text: str) -> list[Segment]:
    """Each segment heading with its fields: (label, line, text), continuation lines folded in."""
    out: list[Segment] = []
    seg: Segment | None = None
    version, block = "", 0
    for n, raw in enumerate(text.splitlines(), 1):
        if SEGMENT.match(raw):
            seg = Segment(n, raw, version=version, block=block)
            out.append(seg)
            continue
        h2 = VERSION.match(raw)
        if h2:
            version, block = h2.group(1).strip(), block + 1
        if seg is None:
            continue
        if END.match(raw):
            seg = None
            continue
        bullet = BULLET.match(raw)
        label = LABEL.match(bullet.group(1)) if bullet else None
        if label:
            groups = label.groups()
            name, body = next((groups[i], groups[i + 1]) for i in (0, 2, 4) if groups[i])
            seg.fields.append((name.strip(), n, body))
        elif seg.fields and raw.strip():
            name, line, body = seg.fields[-1]
            seg.fields[-1] = (name, line, f"{body}\n{raw}")
        elif raw.strip():
            seg.loose.append((n, raw))
    return out


def clock(m: str, s: str) -> int:
    return int(m) * 60 + int(s)


def spoken_seconds(spoken: str) -> float:
    """A word takes one slot; a number takes one per two digits ('2025' is 'twenty twenty-five')."""
    slots = sum(math.ceil(len(w) / 2) if w.isdigit() else 1 for w in WORD.findall(spoken))
    return slots * 60 / WORDS_PER_MINUTE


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


def contains(haystack: list[str], needle: list[str]) -> int:
    """How many times NEEDLE occurs in HAYSTACK as a run of words."""
    k = len(needle)
    return sum(haystack[i : i + k] == needle for i in range(len(haystack) - k + 1)) if k else 0


def parse_key_terms(body: str) -> list[str]:
    """The terms of one 'Key terms:' line, which must read 'one', 'two' (a final period is fine);
    anything else is a ValueError, so a term is never dropped silently."""
    rest = body.strip().removesuffix(".").rstrip()
    terms, pos = [], 0
    while pos < len(rest):
        m = KEY_TERM.match(rest, pos)
        if not m or not m.group(1).strip():
            raise ValueError(
                f"Key terms must read 'one', 'two' (single quotes, commas between); "
                f"could not read from: {rest[pos:]!r}"
            )
        terms.append(m.group(1).strip())
        pos = m.end()
    if not terms:
        raise ValueError("Key terms names no terms")
    return terms


def header_end(text: str) -> int:
    """The number of the header's last line: the header runs to the first '## ' or segment."""
    for n, raw in enumerate(text.splitlines(), 1):
        if VERSION.match(raw) or SEGMENT.match(raw):
            return n - 1
    return len(text.splitlines())


def key_lines(text: str) -> list[tuple[int, str, str | None]]:
    """Every line that looks like a key terms line: (line, problem or '', body or None).

    The one form is a header line 'Key terms: 'one', 'two'', so a near miss or a stray line is
    a problem rather than a term dropped unread."""
    out = []
    end = header_end(text)
    for n, raw in enumerate(text.splitlines(), 1):
        if not KEY_NEAR.match(raw):
            continue
        strict = KEY_LINE.match(raw)
        if n > end:
            out.append(
                (n, "the Key terms line belongs in the header, before the first ## heading", None)
            )
        elif not strict:
            out.append((n, "write the key terms line as: Key terms: 'one', 'two'", None))
        else:
            out.append((n, "", strict.group(1)))
    return out


def key_terms(text: str) -> list[str]:
    """Every term on the header's 'Key terms:' line; a ValueError names a line that is not in
    the one form."""
    terms = []
    for n, problem, body in key_lines(text):
        try:
            if problem:
                raise ValueError(problem)
            terms += parse_key_terms(body or "")
        except ValueError as err:
            raise ValueError(f"line {n}: {err}") from None
    return terms


def check(text: str) -> list[tuple[int, str]]:
    """Every problem as (line, message); an empty list means the script passes."""
    problems: list[tuple[int, str]] = []
    said = [tokens(line) for _, line in all_spoken(text)]
    for n, problem, body in key_lines(text):
        if problem:
            problems.append((n, problem))
            continue
        try:
            terms = parse_key_terms(body or "")
        except ValueError as err:
            problems.append((n, str(err)))
            continue
        for term in terms:
            if not any(contains(words, tokens(term)) for words in said):
                problems.append((n, f"key term '{term}' is in no spoken line"))
    problems += numbering(segments(text))
    for n, raw in enumerate(text.splitlines(), 1):
        if not SEGMENT.match(raw) and (
            NUMBER.match(raw) or (SPAN.search(raw) and re.match(r"^(#|\*\*)", raw))
        ):
            problems.append(
                (n, "looks like a segment heading but is not '### Segment N (m:ss – m:ss): Title'")  # noqa: RUF001
            )
    segs = segments(text)
    if not segs:
        return problems or [(1, "no '### Segment N (m:ss – m:ss)' headings found")]  # noqa: RUF001
    previous_end: int | None = None
    for seg in segs:
        span = SPAN.search(seg.heading)
        start = end = None
        if span is None:
            problems.append((seg.line, "heading has no (m:ss – m:ss) span"))  # noqa: RUF001
        else:
            start, end = clock(*span.groups()[:2]), clock(*span.groups()[2:])
            if not 0 < end - start <= MAX_SECONDS:
                runs = f"runs {end - start} s" if end > start else "runs backwards or for 0 s"
                problems.append((seg.line, f"segment {runs}; a clip is 1 to {MAX_SECONDS} s"))
            number = NUMBER.match(seg.heading)
            first = number is not None and number.group(1) == "1"
            if not first and previous_end is not None and start != previous_end:
                problems.append(
                    (
                        seg.line,
                        f"segment starts at {start} s but the one before ends at {previous_end} s",
                    )
                )
        previous_end = end
        if DOUBLE.search(seg.heading):
            problems.append(
                (seg.line, "double quotes in the heading get voiced; use single quotes")
            )
        for name, rule in FIELDS.items():
            if not any(rule.search(label) and body.strip() for label, _, body in seg.fields):
                problems.append((seg.line, f"missing {name}"))
        for n, raw in seg.loose:
            if DOUBLE.search(raw):
                problems.append(
                    (n, "double quotes outside the spoken line get voiced; use single quotes")
                )
        for label, n, body in seg.fields:
            if BACKREF.search(body):
                problems.append(
                    (
                        n,
                        f"{label} points elsewhere; each clip is generated alone, "
                        "so say it in full",
                    )
                )
            if TIMED.search(label) and start is not None and end is not None:
                for at in AT.finditer(body):
                    if not start <= clock(*at.groups()) <= end:
                        problems.append((n, f"{label}: '{at.group(0)}' falls outside this segment"))
            if not FIELDS["Spoken Script"].search(label):
                if DOUBLE.search(body):
                    problems.append(
                        (n, f"double quotes in {label} get voiced; use single quotes or backticks")
                    )
                continue
            spans = QUOTED.findall(body)
            if len(DOUBLE.findall(body)) != 2 or len(spans) != 1:
                problems.append(
                    (n, "the spoken line needs exactly one double-quoted span; each one is voiced")
                )
            spoken = " ".join(spans)
            if "[" in spoken or "]" in spoken:
                problems.append(
                    (
                        n,
                        "a [direction] inside the spoken quotes is voiced; "
                        "move it to Vocal Direction",
                    )
                )
            need = spoken_seconds(spoken)
            length = end - start if span and start is not None and end is not None else MAX_SECONDS
            room = min(length, MAX_SECONDS) - HEADROOM_SECONDS
            if length > 0 and need > room:
                problems.append(
                    (
                        n,
                        f"spoken line needs {need:.1f} s at {WORDS_PER_MINUTE} wpm; "
                        f"it has {room} s",
                    )
                )
    return sorted(problems)


def segment_number(text: str) -> int | None:
    """A segment number as a user or a heading writes it: '2', 'S2', 's02' are all 2."""
    m = re.fullmatch(r"\s*S?0*(\d+)\s*", text, re.I)
    return int(m.group(1)) if m else None


def heading_number(seg: Segment) -> int | None:
    number = NUMBER.match(seg.heading)
    return int(number.group(1)) if number else None


def all_spoken(text: str) -> list[tuple[int | None, str]]:
    """Every segment's spoken words, whatever its version."""
    return [
        (heading_number(seg), " ".join(QUOTED.findall(body)))
        for seg in segments(text)
        for label, _, body in seg.fields
        if FIELDS["Spoken Script"].search(label)
    ]


def numbering(segs: list[Segment]) -> list[tuple[int, str]]:
    """Within one version, segments number 1, 2, 3 in order, and a version name is used once.

    A cut's numbers restart only under a new '## ' version heading, so a repeated number means a
    version heading at the wrong level, a pasted duplicate, or a heading that split a cut."""
    problems: list[tuple[int, str]] = []
    first_block: dict[str, int] = {}
    expected: dict[int, int] = {}
    named = any(seg.version for seg in segs)
    for seg in segs:
        if named and not seg.version:
            problems.append(
                (seg.line, "a segment sits under no '## ' version heading; give it one")
            )
        block = first_block.setdefault(seg.version.casefold(), seg.block)
        if block != seg.block and seg.block not in expected:
            problems.append(
                (seg.line, f"version '{seg.version}' appears twice; name each version once")
            )
        n = heading_number(seg)
        want = expected.get(seg.block, 1)
        if n is not None and n != want:
            where = f"version '{seg.version}'" if seg.version else "the script"
            problems.append(
                (
                    seg.line,
                    f"segment {n} in {where} should be {want}: numbers run 1, 2, 3 in a version "
                    "and restart only under a new '## ' version heading",
                )
            )
        expected[seg.block] = (n or want) + 1
    return problems


def versions(text: str) -> list[str]:
    """The script's versions (cuts), in order: the '## ' sections that hold segments."""
    return list(dict.fromkeys(seg.version for seg in segments(text)))


def in_version(text: str, wanted: str | None) -> list[Segment]:
    """The segments of one version. With none named, a script must have only one version, since
    a Long and a Short each start their numbers again and say different lines."""
    segs, names = segments(text), versions(text)
    if wanted is None:
        if len(names) > 1:
            raise ValueError(f"the script has {len(names)} versions ({', '.join(names)}); name one")
        return segs
    key = wanted.strip().casefold()
    exact = [v for v in names if v.casefold() == key]
    hits = exact or [v for v in names if key in v.casefold()]
    if len(hits) != 1:
        found = "no version" if not hits else f"{len(hits)} versions"
        raise ValueError(f"{found} named like '{wanted}' (the script has: {', '.join(names)})")
    return [seg for seg in segs if seg.version == hits[0]]


def spoken_lines(text: str, version: str | None = None) -> list[tuple[int | None, str]]:
    """Each segment's number and its spoken words, in script order, for one version."""
    out = []
    for seg in in_version(text, version):
        for label, _, body in seg.fields:
            if FIELDS["Spoken Script"].search(label):
                out.append((heading_number(seg), " ".join(QUOTED.findall(body))))
    return out


def find_segment(text: str, wanted: str, version: str | None = None) -> Segment | None:
    """The segment of VERSION whose number matches WANTED ('2', 'S2' and 's02' are the same)."""
    key = segment_number(wanted)
    segs = in_version(text, version)
    return next((s for s in segs if key is not None and heading_number(s) == key), None)


def prompt(seg: Segment) -> str:
    """The segment's fields as one Vids prompt, its 'At m:ss' times made clip-relative.

    The script times gestures on the video's clock, but every clip Vids generates starts at 0:00.
    Only the timed fields (avatar and overlay) shift; the spoken line and the rest stay verbatim.
    """
    span = SPAN.search(seg.heading)
    start = clock(*span.groups()[:2]) if span else 0

    def shift(match: re.Match[str]) -> str:
        t = max(clock(*match.groups()) - start, 0)
        return f"{match.group(0)[:2]} {t // 60}:{t % 60:02d}"

    lines = []
    for name, rule in FIELDS.items():
        for label, _, body in seg.fields:
            if rule.search(label):
                text = " ".join(part.strip() for part in body.splitlines() if part.strip())
                # only the fields the lint times: a time inside the spoken line is said aloud
                lines.append(f"{name}: {AT.sub(shift, text) if TIMED.search(label) else text}")
                break
    return "\n".join(lines)


def checked(text: str) -> str:
    """TEXT when it passes the lint; a ValueError listing its problems otherwise. Every tool that
    reads a script (--prompt, the transcript gate) goes through here, so all of them hold it to
    the same grammar."""
    problems = check(text)
    if problems:
        listed = "; ".join(f"line {n}: {m}" for n, m in problems)
        raise ValueError(f"fix the script first (check_script.py): {listed}")
    return text


def print_prompt(path: pathlib.Path, wanted: str, version: str | None = None) -> int:
    text = path.read_text(encoding="utf-8")
    try:
        checked(text)
    except ValueError:
        for line, message in check(text):
            print(f"{path}:{line}: {message}", file=sys.stderr)
        print(f"{path}: fix the script before generating from it", file=sys.stderr)
        return 1
    try:
        seg = find_segment(text, wanted, version)
    except ValueError as err:
        print(f"{path}: {err} with --version", file=sys.stderr)
        return 2
    if seg is None:
        print(f"{path}: no segment {wanted}", file=sys.stderr)
        return 1
    print(prompt(seg))
    return 0


def main(argv: list[str]) -> int:
    if argv[:1] == ["--prompt"]:
        version = None
        if len(argv) == 5 and argv[3] == "--version":
            version, argv = argv[4], argv[:3]
        if len(argv) != 3 or not pathlib.Path(argv[2]).is_file():
            print(
                "usage: check_script.py --prompt SEGMENT script.md [--version NAME]",
                file=sys.stderr,
            )
            return 2
        return print_prompt(pathlib.Path(argv[2]), argv[1], version)
    paths = [pathlib.Path(a) for a in argv]
    if not paths:
        print("usage: check_script.py script.md [script.md ...]", file=sys.stderr)
        return 2
    failed = 0
    for path in paths:
        if not path.is_file():
            print(f"{path}: no such file", file=sys.stderr)
            failed += 1
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError as err:
            print(f"{path}: not UTF-8 text ({err.reason} at byte {err.start})", file=sys.stderr)
            failed += 1
            continue
        problems = check(text)
        for line, message in problems:
            print(f"{path}:{line}: {message}", file=sys.stderr)
        failed += bool(problems)
        if not problems:
            print(f"{path}: ok")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
