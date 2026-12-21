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

#: A Gemini Omni clip in Vids runs at most 15 seconds (Omni 1.2 Flash).
MAX_SECONDS = 15
#: US conversational rate, about 150 words a minute; a spoken line is timed at it.
WORDS_PER_MINUTE = 150
#: Room a spoken line leaves in its clip for directed pauses and the cut.
HEADROOM_SECONDS = 1
#: Line-1 hook limit for YouTube descriptions: search and mobile previews cut around 100 to 150
#: characters (Touhfa 2026 / Wild and Free Tools 2026, via talks videos/youtube-director;
#: kept equal to HOOK_MAX in talks videos/youtube_check.py).
HOOK_MAX = 150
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
#: Markdown that can sit before a header list's label: a quote, a bullet, a number, a heading, a
#: table cell or an HTML comment.
_MARKS = r"^\s*(?:(?:[>*+|-]|<!--|\d+[.)]|#+)\s*)*(?:\*\*)?\s*"
#: A line that tries to be a header list (Key terms, Names, Known names) but may not be in its one
#: form: any line that starts like one. 'Key words' and the names lines need a colon or a quote
#: right after the label (a note in parentheses or a dash may sit between), so prose that starts
#: with the word ('Name ideas for later:'), or a YouTube 'Keywords:' field, is not taken for one.
LIST_NEAR = re.compile(
    _MARKS + r"(?:key[\s_-]*terms?\b|(?:key[\s_-]+words?|(?:known[\s_-]*)?names?)"
    r"\s*(?:\*\*)?\s*(?:\([^)]*\))?\s*(?:\*\*)?\s*[-—–]?(?:\s*:|\s+['‘]|(?<=[-—–])['‘]))",  # noqa: RUF001
    re.I,
)
#: A line that starts like a Key terms line: below the header still flagged, since the transcript
#: gate depends on the terms.
KEY_TERMS_NEAR = re.compile(_MARKS + r"key[\s_-]*terms?\b", re.I)
#: A line that starts like a Key terms line or its 'Key words' near miss: with the Names rule off,
#: the only header lists still read.
KEY_NEAR = re.compile(_MARKS + r"key[\s_-]*(?:terms?|words?)\b", re.I)
END = re.compile(r"^(#{1,6}\s|---\s*$)")
BULLET = re.compile(r"^[*-]\s+(.*)$")
LABEL = re.compile(
    r"^\*\*(.+?):\*\*\s*(.*)$|^\*\*(.+?)\*\*:\s*(.*)$|^([A-Za-z][^:`'\"*\d]{1,59}):\s*(.*)$"
)
DOUBLE = re.compile(r"[\"“”„‟«»″]")
QUOTED = re.compile(r"[\"“„]([^\"“”„]*)[\"”]")
WORD = re.compile(r"\w[\w'’-]*")  # noqa: RUF001
#: A header list in its one form: "Key terms: 'context rot', 'note'." names the terms a transcript
#: must keep; "Names: 'Heph'" the coined or in-house names the video says, each explained in the
#: YouTube description or on screen; "Known names: 'Claude'" public names that need no gloss.
LIST_LINE = re.compile(
    r"^\s*(?:[*-]\s+)?(?:\*\*)?(Key terms|Known names|Names)(?::\*\*|\*\*:|:)\s*(.*)$", re.I
)
LISTS = ("Key terms", "Names", "Known names")
#: Capitalised words a spoken line may use with no Names or Known names entry: days and months
#: are capitalised in English without being anyone's coinage.
COMMON_CAPS = frozenset(
    "i ok ai monday tuesday wednesday thursday friday saturday sunday january february march "
    "april may june july august september october november december".split()
)
#: Where a clause opens mid-line, so its first word is capitalised as a start, not as a name:
#: after sentence punctuation (and any closing quote or bracket), at a dash, after an opening
#: bracket, and at a nested quote that opens reported speech (at the start or after a comma:
#: "I said, 'Stop'"); a quoted word mid-clause ("my manager 'Heph'") is still read.
CLAUSE = re.compile(
    r"(?<=[.!?…:;])['’\"”)\]]*\s+|\s*[—–]\s*|\s+-\s+|[(\[]|(?:^|(?<=,\s))['‘]"  # noqa: RUF001
)
#: An acronym of up to three capitals said alone (API, CEO, GPUs, PhD) is not a coined name; a
#: longer one (LDQIS, SEELE) may be in-house, so it goes on Known names or Names.
ACRONYM = re.compile(r"[A-Z][A-Z0-9]{1,2}s?|(?=[^a-z]*[a-z])(?=(?:[^A-Z]*[A-Z]){2})[A-Za-z]{2,4}")
#: Quotes a written word can carry at either end: "'Heph'" is Heph.
QUOTES = "'’‘"  # noqa: RUF001
#: A word as written in a spoken line, apostrophes and hyphens kept.
WRITTEN = re.compile(r"[\w'’]+")  # noqa: RUF001  (a hyphen splits: 'Claude-powered')
#: One quoted term in straight or curly quotes. A quote inside a term must sit between letters
#: (an apostrophe: 'Heph's note'), so "'a' and 'b'" cannot read as one term.
KEY_TERM = re.compile(r"\s*['‘]((?:[^'‘’]|(?<=\w)['’](?=\w))+)['’]\s*(?:,|$)")  # noqa: RUF001
BACKREF = re.compile(r"\b(same as|as above|as before|see segment|segment s?\d+)\b", re.I)
#: A look: a set, outfit or camera described once in the header ('- **{desk}:** A tidy desk ...')
#: and named as {desk} in a segment's fields; --prompt writes it out in full in every clip.
LOOK = re.compile(r"^[*-]\s+\*\*\{([a-z][a-z0-9-]*)\}:\*\*\s*(.*)$")
LOOK_NEAR = re.compile(r"^\s*(?:[*+-]\s+)?(?:\*\*|__)?\{[^{}]*\}(?:\*\*|__)?\s*:")
LOOK_USE = re.compile(r"\{([^{}\n]*)\}")
#: What may sit right under a look: a 'Label: ...' line, a labelled bullet or markup. Any other
#: line there reads as more of the look, which would be dropped.
LOOK_NEXT = re.compile(r"(?:[*+-]\s+)?(?:[A-Z][^:]{0,60}|(?:\*\*|__)[^*_]+):|#|>|\||-->|---|===")
#: How a paragraph in a segment is marked as a note to people, never sent to Vids: all italic
#: (it may run over several lines), a quote, a table or a rule.
NOTE = re.compile(r"\*(?![*\s])[^*]*\*?\s*$|_(?![_\s])[^_]*_?\s*$|>|\||(?:-{3,}|\*{3,}|_{3,})\s*$")
#: The start of a note, or of emphasis, at the margin right under a field: too close to tell.
ASIDE = re.compile(r"\*(?![*\s])|_(?![_\s])|>|\|")
COMMENT = re.compile(r"<!--.*?-->", re.S)
#: The fields a look may stand in: what the clip shows, never what is said or drawn later.
LOOK_FIELDS = re.compile(r"environment|wardrobe|physicality", re.I)
#: What every clip's prompt says in place of its Visual Overlay, which is drawn after the take:
#: overlay text sent to Vids comes back as garbled lettering. Omni may cut between several shots
#: and generates sound by default, so both are stated (deepmind.google/models/gemini-omni/
#: prompt-guide and ai.google.dev/gemini-api/docs/omni, read 2026-12).
CLIP_RULES = (
    "Shot: one continuous shot, no scene cuts.",
    "Screen: a clean picture with no captions, titles, labels or logos added to it.",
    "Sound: the voice and the natural sound of the scene, no music.",
    "Speech: the quoted line below is said exactly once, and nothing else is said.",
)


@dataclass
class Segment:
    line: int
    heading: str
    fields: list[tuple[str, int, str]] = field(default_factory=list)
    loose: list[tuple[int, str]] = field(default_factory=list)
    stray: list[int] = field(default_factory=list)  # first lines of paragraphs in no field
    version: str = ""  # the '## ' section holding it, such as 'Long version' or 'Short'
    block: int = 0  # which '## ' section, counted, so a repeated version name shows


def _label_parts(text: str) -> tuple[str, str] | None:
    """The (name, body) of a bullet or field label, or None when TEXT is not a labelled line."""
    label = LABEL.match(text)
    if not label:
        return None
    groups = label.groups()
    return next((groups[i].strip(), groups[i + 1]) for i in (0, 2, 4) if groups[i])


def uncommented(text: str) -> str:
    """TEXT without its HTML comments, every other line kept at its number."""
    return COMMENT.sub(lambda m: "\n" * m.group(0).count("\n"), text)


def _place(raw: str, last: str, mark: str) -> tuple[str, str]:
    """Where an unlabelled line of a segment belongs, and the mark that ends its note, if open.

    LAST is where the line above it went: 'field', 'note' or 'stray', or 'gap' after a blank line
    that follows a field, or 'top' before the first field. As in markdown, an indented line after
    a gap is more of the field. A line that is neither the field's nor a marked note is stray, so
    nothing is dropped unread."""
    if last == "field":
        return ("stray" if ASIDE.match(raw) or NOTE.match(raw) else "field"), ""
    if last == "gap" and raw[0].isspace():
        return ("stray" if NOTE.match(raw.lstrip()) else "field"), ""
    if last == "note" and mark:
        if mark in raw and not raw.rstrip().endswith(mark):
            return "stray", ""  # the note ends mid-line, so the rest would be lost
        return "note", "" if raw.rstrip().endswith(mark) else mark
    if last == "stray" or not NOTE.match(raw):
        return "stray", ""
    opened = raw[0] in "*_" and not raw.rstrip().endswith(raw[0])
    return "note", raw[0] if opened else ""


def segments(text: str) -> list[Segment]:
    """Each segment heading with its fields: (label, line, text), continuation lines folded in."""
    out: list[Segment] = []
    seg: Segment | None = None
    version, block = "", 0
    last, mark = "top", ""
    for n, raw in enumerate(uncommented(text).splitlines(), 1):
        if SEGMENT.match(raw):
            seg = Segment(n, raw, version=version, block=block)
            out.append(seg)
            last, mark = "top", ""
            continue
        h2 = VERSION.match(raw)
        if h2:
            version, block = h2.group(1).strip(), block + 1
        if seg is None:
            continue
        if END.match(raw):
            seg = None
            continue
        if not raw.strip():
            last, mark = ("gap" if seg.fields else "top"), ""
            continue
        bullet = BULLET.match(raw)
        parts = _label_parts(bullet.group(1)) if bullet else None
        if parts:
            name, body = parts
            seg.fields.append((name, n, body))
            last, mark = "field", ""
            continue
        was = last
        last, mark = _place(raw, last, mark)
        if last == "field":
            name, line, body = seg.fields[-1]
            seg.fields[-1] = (name, line, f"{body}\n{raw}")
            continue
        seg.loose.append((n, raw))
        if last == "stray" and was != "stray":
            seg.stray.append(n)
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


def parse_key_terms(body: str, label: str = "Key terms") -> list[str]:
    """The entries of one header list ('Key terms:', 'Names:' or 'Known names:'), which must read
    'one', 'two' (a final period is fine); anything else is a ValueError, so an entry is never
    dropped silently."""
    rest = body.strip().removesuffix(".").rstrip()
    terms, pos = [], 0
    while pos < len(rest):
        m = KEY_TERM.match(rest, pos)
        if not m or not m.group(1).strip():
            raise ValueError(
                f"{label} must read 'one', 'two' (single quotes, commas between); "
                f"could not read from: {rest[pos:]!r}"
            )
        terms.append(m.group(1).strip())
        pos = m.end()
    if not terms:
        raise ValueError(f"{label} names nothing")
    return terms


def header_end(text: str) -> int:
    """The number of the header's last line: the header runs to the first '## ' or segment."""
    for n, raw in enumerate(text.splitlines(), 1):
        if VERSION.match(raw) or SEGMENT.match(raw):
            return n - 1
    return len(text.splitlines())


def list_lines(text: str, names: bool = True) -> list[tuple[int, str, str, str | None]]:
    """Every line that looks like a header list: (line, list name, problem or '', body or None).

    The one form is a header line such as 'Key terms: 'one', 'two'', so a near miss or a stray
    line is a problem rather than an entry dropped unread."""
    out = []
    end = header_end(text)
    for n, raw in enumerate(text.splitlines(), 1):
        if not LIST_NEAR.match(raw) or not (names or KEY_NEAR.match(raw)):
            continue  # with NAMES off, a Names or Known names line is not read at all
        strict = LIST_LINE.match(raw)
        label = next(
            (x for x in LISTS if strict and strict.group(1).casefold() == x.casefold()), ""
        )
        shown = label or ("Key terms, Names or Known names" if names else "Key terms")
        quoted = bool(strict) and strict.group(2).lstrip()[:1] in ("'", "‘")  # noqa: RUF001
        if n > end and not (quoted or KEY_TERMS_NEAR.match(raw)):
            continue  # below the header, '- **Name:** Me avatar' is a field, not a misplaced list
        if n > end:
            out.append(
                (
                    n,
                    label,
                    f"the {shown} line belongs in the header, before the first ## heading",
                    None,
                )
            )
        elif not strict:
            out.append((n, label, f"write the line as: {shown}: 'one', 'two'", None))
        else:
            out.append((n, label, "", strict.group(2)))
    return out


def list_entries(text: str, label: str, names: bool = True) -> list[str]:
    """Every entry on the header's LABEL lines; a ValueError names a line that is not in the one
    form (any header list's, since a near miss could be meant for this one)."""
    entries = []
    for n, found, problem, body in list_lines(text, names):
        try:
            if problem:
                raise ValueError(problem)
            if found == label:
                entries += parse_key_terms(body or "", label)
        except ValueError as err:
            raise ValueError(f"line {n}: {err}") from None
    return entries


def key_terms(text: str) -> list[str]:
    """Every term on the header's 'Key terms:' line (a Names line is not this one's concern)."""
    return list_entries(text, "Key terms", names=False)


#: What a word may carry after a name: "Heph's", "Heph'll", "Heph'd".
SUFFIX = re.compile(r"['’](?:s|ll|d)$", re.I)  # noqa: RUF001


def unsuffixed(word: str) -> str:
    return SUFFIX.sub("", word)


def singular(word: str) -> str:
    return word[:-1] if len(word) > 1 and word[-1:] in "sS" else word


def forms(word: str) -> set[str]:
    """A written word and what it may be a form of: itself, without 's/'ll/'d, and without a
    plural s. The one rule for whether a word is a name's form, wherever names are matched."""
    base = unsuffixed(word)
    return {word, base, singular(base)}


def says(words: list[str], name: str) -> bool:
    """Whether WORDS (tokens) say NAME in any of its forms ("Heph's note" says Heph). Wide on
    purpose: a name taken as said only asks for its explanation."""
    want = tokens(name)
    bare = [unsuffixed(w) for w in words]
    return any(contains(form, want) for form in (words, bare, [singular(w) for w in bare]))


def looks(text: str) -> dict[str, str]:
    """Each look the header defines, by name."""
    text = uncommented(text)
    header = text.splitlines()[: header_end(text)]
    return {m.group(1): m.group(2).strip() for m in map(LOOK.match, header) if m}


def expand(body: str, defined: dict[str, str]) -> str:
    """BODY with each {name} written out; a full stop after it is the look's own."""
    return re.sub(LOOK_USE.pattern + r"\.?", lambda m: defined[m.group(1)], body)


def own_sentence(match: re.Match[str]) -> bool:
    """Whether a {name} stands alone, so its description reads as a sentence where it lands."""
    before, after = match.string[: match.start()].rstrip(), match.string[match.end() :]
    return (
        before[-1:] in ("", ".", "!", "?", "…", ")", "}")
        and re.match(r"\.?(\s|$)", after) is not None
    )


def look_problems(text: str, segs: list[Segment]) -> list[tuple[int, str]]:
    """Looks that are malformed, misplaced, repeated, unused or undefined."""
    out: list[tuple[int, str]] = []
    text = uncommented(text)
    end = header_end(text)
    defined: dict[str, int] = {}
    under = blank = False  # the last text line is a look or part of one; a blank came since
    for n, raw in enumerate(text.splitlines(), 1):
        match = LOOK.match(raw)
        if not match and not (n <= end and LOOK_NEAR.match(raw)):
            if not raw.strip():
                blank = True
                continue
            under = under and (raw[0].isspace() or not (blank or LOOK_NEXT.match(raw)))
            if under:
                out.append(
                    (n, "a look is one line: join this to it, or set it apart with a blank line")
                )
            blank = False
            continue
        under, blank = True, False
        if not match:
            out.append((n, "write a look as: - **{desk}:** its full description"))
            continue
        name, body = match.group(1), match.group(2).strip()
        if n > end:
            out.append((n, f"the look {{{name}}} belongs in the header, above the first ##"))
            continue
        if name in defined:
            out.append((n, f"the look {{{name}}} is already defined on line {defined[name]}"))
            continue
        defined[name] = n
        if not body:
            out.append((n, f"the look {{{name}}} has no description on its line"))
        elif not body.endswith((".", "!", "?")):
            out.append((n, f"the look {{{name}}} must end its sentence on its own line"))
        if DOUBLE.search(body):
            out.append((n, f"double quotes in the look {{{name}}} get voiced; use single quotes"))
        if "{" in body or "}" in body:
            out.append((n, f"the look {{{name}}} has a brace in it; write it out in words"))
        if AT.search(body):
            out.append((n, f"the look {{{name}}} has a gesture time; times go in the segment"))
        if BACKREF.search(body):
            out.append((n, f"the look {{{name}}} points elsewhere; say it in full"))
    used: set[str] = set()
    for seg in segs:
        for label, n, body in seg.fields:
            if FIELDS["Visual Overlay"].search(label):
                continue  # never sent to Vids
            if re.search(r"[{}]", LOOK_USE.sub("", body)):
                out.append((n, f"{label}: a stray brace would be sent to Vids; write it in words"))
            for match in LOOK_USE.finditer(body):
                name = match.group(1)
                if not LOOK_FIELDS.search(label):
                    out.append((n, f"{label}: a look goes in the set or avatar field only"))
                    continue
                used.add(name)
                if name not in defined:
                    out.append((n, f"{label}: no look {{{name}}} in the header"))
                elif not own_sentence(match):
                    out.append((n, f"{label}: {{{name}}} must stand as a sentence of its own"))
    out += [(n, f"no segment uses the look {{{x}}}") for x, n in defined.items() if x not in used]
    return out


def check(text: str, names: bool = True) -> list[tuple[int, str]]:
    """Every problem as (line, message); an empty list means the script passes. NAMES=False leaves
    out the Names rule, which is about what viewers read, not what a take must say."""
    problems: list[tuple[int, str]] = []
    said = [tokens(line) for _, line in all_spoken(text)]
    lists: dict[str, list[tuple[int, str]]] = {label: [] for label in LISTS}
    for n, label, problem, body in list_lines(text, names):
        if problem:
            problems.append((n, problem))
            continue
        try:
            entries = parse_key_terms(body or "", label)
        except ValueError as err:
            problems.append((n, str(err)))
            continue
        for entry in entries:
            lists[label].append((n, entry))
            # a key term is heard word for word; a name also as "Heph's"
            exact = label == "Key terms"
            if not any(
                contains(words, tokens(entry)) if exact else says(words, entry) for words in said
            ):
                what = "key term" if label == "Key terms" else "name"
                problems.append((n, f"{what} '{entry}' is in no spoken line"))
    if names:
        problems += youtube_problems(text)
        problems += name_problems(text, lists)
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
    problems += look_problems(text, segs)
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
        problems += [
            (
                n,
                "this text is in no field, so Vids never sees it; indent it to join the field "
                "above, or make it an unindented *italic note* with a blank line above it",
            )
            for n in seg.stray
        ]
        filled: set[str] = set()
        for label, n, _ in seg.fields:
            kind = next((name for name, rule in FIELDS.items() if rule.search(label)), None)
            if kind is None:
                problems.append(
                    (n, f"'{label}' is not one of the five fields, so Vids never sees it")
                )
            elif kind in filled:
                problems.append((n, f"'{label}' is a second {kind}; join the two"))
            else:
                filled.add(kind)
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


def youtube_sections(text: str) -> list[dict[str, str]]:
    """Each '## ... YouTube ...' section: its fields ('- **Description:** ...', a field running on
    over indented lines) by lower-case label, its whole text as 'text' and its heading."""
    return _youtube_parse(text)[0]


def youtube_problems(text: str) -> list[tuple[int, str]]:
    """What makes a '## YouTube' section ambiguous to upload: a heading that names no single cut,
    a field given twice, or a '###' block inside it (one value per field, by construction)."""
    sections, problems, lines = _youtube_parse(text)
    cuts = [c for c in versions(text) if c]
    owner: dict[str | None, list[int]] = {}
    for section, n in zip(sections, lines):  # noqa: B905  appended together; 3.9 has no strict=
        try:
            owner.setdefault(section_cut(section["heading"], cuts), []).append(n)
        except ValueError:
            continue  # reported by the parse
    for cut, at in owner.items():
        if len(at) > 1:
            whose = f"the cut '{cut}'" if cut else "every cut"
            problems.append((at[1], f"{len(at)} '## YouTube' sections for {whose}: keep one"))
    return sorted(problems)


#: The uploaded fields: each may be given once per section.
UPLOADED = ("title", "description", "pinned comment")
#: A bold standalone line used as a subheading ('**Short**', '**Long version:**').
BOLD_BLOCK = re.compile(r"^(?:\*\*([^*]+?)\*\*|__([^_]+?)__)\s*:?\s*$")
#: A heading at level 3 or deeper ('### YouTube metadata (Short)').
DEEP_HEADING = re.compile(r"^#{3,6}\s+(.*)$")


def _is_youtube_heading(raw: str, cuts: set[str]) -> bool:
    """The one rule for whether a line opens a YouTube metadata block."""
    return (
        raw.startswith("## ")
        and "youtube" in raw.casefold()
        and not SEGMENT.match(raw)
        and raw[3:].strip() not in cuts
    )


def _bold_title(raw: str) -> str | None:
    """The inner text when RAW is a standalone bold line ('**Short**', '**Short:**'), else None."""
    m = BOLD_BLOCK.match(raw)
    return (m.group(1) or m.group(2) or "").strip().rstrip(":").strip() if m else None


def _next_label(lines: list[str], start: int) -> str:
    """The casefolded label of the first non-blank line from index START, bulleted or not."""
    for i in range(start, len(lines)):
        line = lines[i].strip()
        if line:
            bullet = BULLET.match(line)
            parts = _label_parts(bullet.group(1) if bullet else line)
            return parts[0].casefold() if parts else ""
    return ""


def metadata_heading(title: str, named: list[str]) -> str:
    """The '## YouTube metadata' heading a misplaced block titled TITLE should have been: its cut
    when TITLE names one ('Short', 'YouTube metadata (Short)'), else a placeholder."""
    if not named:
        return "'## YouTube metadata'"
    paren = re.search(r"\(([^()]*)\)\s*$", title)
    for wanted in ([paren.group(1)] if paren else []) + [title]:
        try:
            cut = resolve_name(named, wanted)
        except ValueError:
            continue
        # 'Long version (16:9)' cannot sit inside the heading's parentheses; its short form can
        for label in (re.sub(r"\s*\(.*\)\s*$", "", cut).strip(), cut):
            heading = f"## YouTube metadata ({label})"
            try:
                if label and "(" not in label and section_cut(heading, named) == cut:
                    return f"'{heading}'"
            except ValueError:
                continue
    return "'## YouTube metadata (cut)'"


def _outside_youtube_problem(
    raw: str, lines: list[str], n: int, cuts: set[str], named: list[str]
) -> str | None:
    """Flag a '###' heading or a bold line outside a '## YouTube' section that opens a metadata
    block: one whose next line is an uploaded field, or a 'YouTube metadata' title."""
    deep = DEEP_HEADING.match(raw)
    title = deep.group(1).strip() if deep else _bold_title(raw)
    if not title or SEGMENT.match(raw) or (deep and title in cuts):  # '### Short' holds a cut
        return None
    folded = title.casefold()
    if deep and "youtube" not in folded:
        return None
    if _next_label(lines, n) not in UPLOADED and not ("youtube" in folded and "metadata" in folded):
        return None
    what = f"'{raw.strip()}'" if deep else f"bold '{title}' block"
    return f"{what} is not a '## ' heading: write {metadata_heading(title, named)}"


def _inside_block_problem(title: str, named: list[str], deep: bool) -> str:
    """The message for a per-cut subheading ('**Short**', '### Short') inside a YouTube section."""
    what = "a '###' block" if deep else f"bold '{title}' block"
    return (
        f"{what} inside a YouTube section: give each cut its own "
        f"{metadata_heading(title, named)} section"
    )


def _youtube_parse(
    text: str,
) -> tuple[list[dict[str, str]], list[tuple[int, str]], list[int]]:
    out: list[dict[str, str]] = []
    problems: list[tuple[int, str]] = []
    lines: list[int] = []  # each section's heading line
    desc_lines: list[int | None] = []  # first non-empty line of each section's description
    current: dict[str, str] | None = None
    field_name: str | None = None
    named = [c for c in versions(text) if c]  # in order, so messages read the same every run
    cuts = set(versions(text))  # a cut's own heading ('## YouTube Short') holds segments
    raw_lines = text.splitlines()
    for n, raw in enumerate(raw_lines, 1):
        if re.match(r"^#{1,2}\s", raw):  # only a '## ' heading opens one; the title never does
            current = {"text": "", "heading": raw} if _is_youtube_heading(raw, cuts) else None
            if current is not None:
                out.append(current)
                lines.append(n)
                desc_lines.append(None)
                try:
                    section_cut(raw, named)
                except ValueError as err:
                    problems.append((n, f"'{raw.strip()}': {err}"))
            field_name = None
            continue
        if current is None:
            outside = _outside_youtube_problem(raw, raw_lines, n, cuts, named)
            if outside:
                problems.append((n, outside))
            continue
        current["text"] += raw + "\n"
        deep = DEEP_HEADING.match(raw) or re.match(r"^#{3,}()", raw)
        bullet = BULLET.match(raw)
        if deep:
            title = deep.group(1).strip() or raw.strip()
        else:  # '**Short**', '- **Short:**': a bold line counts when uploaded fields follow it
            title = _bold_title(raw) or (_bold_title(bullet.group(1)) if bullet else None)
            opens = _next_label(raw_lines, n) in UPLOADED
            if title and (title.casefold() in UPLOADED or not opens):
                title = None
        if title:
            problems.append((n, _inside_block_problem(title, named, bool(deep))))
            field_name = None
            continue
        parts = _label_parts(bullet.group(1)) if bullet else None
        if parts:
            name, body = parts
            # '- See https://x' parses as a field 'See https' whose value starts '//': a link
            if field_name in UPLOADED and body.lstrip().startswith("//"):
                problems.append(
                    (n, f"a link under '{field_name}' is not indented, so it is not part of it: "
                        "indent it to keep it")
                )  # fmt: skip
            field_name = name.casefold()
            if field_name in ("text", "heading"):
                problems.append((n, f"a field may not be called '{name}': rename it"))
                field_name = None
                continue
            if field_name in UPLOADED and field_name in current:
                problems.append((n, f"'{name}' is given twice in one YouTube section"))
            current[field_name] = body.strip()
            if field_name == "description" and body.strip() and desc_lines[-1] is None:
                desc_lines[-1] = n
        elif field_name and (not raw.strip() or raw[:1].isspace()):
            current[field_name] += "\n" + raw.strip()
            if field_name == "description" and raw.strip() and desc_lines[-1] is None:
                desc_lines[-1] = n
        else:
            plain = _label_parts(raw) if not raw[:1].isspace() else None
            if plain and plain[0].casefold() in UPLOADED:
                problems.append(
                    (
                        n,
                        f"'{plain[0]}:' inside a YouTube section must be a bullet "
                        f"('- **{plain[0]}:** ...')",
                    )
                )
                field_name = None
                continue
            if field_name in UPLOADED and raw.strip() and raw.strip() != "---":
                problems.append(
                    (n, f"a line under '{field_name}' is not indented, so it is not part of it: "
                        "indent it to keep it, or start a new field")
                )  # fmt: skip
            field_name = None
    for section, heading_line, desc_line in zip(out, lines, desc_lines):  # noqa: B905
        for key in section:
            section[key] = section[key].strip()
        desc = section.get("description", "")
        hook = desc.splitlines()[0].strip() if desc else ""
        if len(hook) > HOOK_MAX:
            problems.append(
                (
                    desc_line or heading_line,
                    f"YouTube description hook (line 1) is {len(hook)} characters; "
                    f"keep to {HOOK_MAX} (preview cut)",
                )
            )
    return out, problems, lines


def spoken_names(text: str) -> list[tuple[int, str]]:
    """Words a spoken line capitalises mid-clause, read as names: (line, word). The first word of
    a clause (CLAUSE) cannot be told from a name, so a name there needs its Names entry by hand;
    a lone acronym and day and month names are skipped."""
    out = []
    for seg in segments(text):
        for label, n, body in seg.fields:
            if not FIELDS["Spoken Script"].search(label):
                continue
            for line in QUOTED.findall(body):
                for clause in CLAUSE.split(line.replace("...", "… ")):
                    words = [w.strip(QUOTES) for w in WRITTEN.findall(clause)]
                    run: list[str] = []  # adjacent capitalised words are one name: 'Claude Code'
                    for word in [*[w for w in words if w][1:], ""]:
                        bare = unsuffixed(word)
                        if (
                            bare[:1].isupper()
                            and bare.casefold() not in COMMON_CAPS
                            and not re.match(r"^I['’]", word)  # noqa: RUF001
                        ):
                            run.append(bare)
                            if bare == word:
                                continue  # a possessive ends the name
                        if run and not (len(run) == 1 and ACRONYM.fullmatch(run[0])):
                            out.append((n, " ".join(run)))
                        run = []
    return out


def name_problems(text: str, lists: dict[str, list[tuple[int, str]]]) -> list[tuple[int, str]]:
    """A name a cut says must be explained where its viewers read: in that cut's overlays, or in
    the Description field (the text the upload publishes) of every '## YouTube' section that goes
    up with it (sections_for). Every cut is checked, so the lint and the upload (which runs it)
    give one verdict. A capitalised spoken word on no list is a name nobody decided about."""
    problems: list[tuple[int, str]] = []
    # Key terms do not count: a coined name taught as a key term still needs explaining
    named = lists["Names"] + lists["Known names"]
    declared = {t for _, e in named for t in tokens(e)}
    seen = set()
    for n, word in spoken_names(text):
        key = word.casefold()
        # an acronym (three capitals at most) needs no entry, alone or beside a declared name
        # ('Claude API'); 'START HERE' is no acronym, so it still needs its entry
        named_words = [w for w in word.split() if not ACRONYM.fullmatch(w)]
        if key in seen or all(forms(t) & declared for t in tokens(" ".join(named_words))):
            continue
        seen.add(key)
        problems.append(
            (
                n,
                f"'{word}' is spoken as a name: list it on Names: (a coined or in-house name, "
                "explained in the YouTube description or an overlay) or on Known names:",
            )
        )
    every = list(dict.fromkeys(seg.version or "" for seg in segments(text))) or [""]
    reported: set[str] = set()
    for cut in every:
        fields = [(label, body) for seg in segments(text) if (seg.version or "") == cut
                  for label, _, body in seg.fields]  # fmt: skip
        said = tokens(" ".join(" ".join(QUOTED.findall(body)) for label, body in fields
                               if FIELDS["Spoken Script"].search(label)))  # fmt: skip
        overlays = tokens(" ".join(body for label, body in fields
                                   if FIELDS["Visual Overlay"].search(label)))  # fmt: skip
        descriptions = [tokens(s.get("description", "")) for s in sections_for(text, cut or None)]
        for n, name in lists["Names"]:
            want = tokens(name)
            if name in reported or not says(said, name) or contains(overlays, want):
                continue  # this cut never says it, or shows it
            if descriptions and all(contains(d, want) for d in descriptions):
                continue
            reported.add(name)
            where = "every YouTube description" if descriptions else "a '## YouTube' description"
            in_cut = f" in the {cut} cut" if len(every) > 1 else ""
            problems.append(
                (
                    n,
                    f"name '{name}' is explained nowhere a viewer reads{in_cut}: say what it is "
                    f"in {where} or an overlay",
                )
            )
    return problems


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


def resolve_name(names: list[str], wanted: str) -> str:
    """The one cut name WANTED means: an exact name first, else the one name containing it."""
    key = wanted.strip().casefold()
    exact = [v for v in names if v and v.casefold() == key]
    hits = exact or [v for v in names if v and key in v.casefold()]
    if len(hits) != 1:
        found = "no version" if not hits else f"{len(hits)} versions"
        listed = ", ".join(v for v in names if v)
        raise ValueError(f"{found} named like '{wanted}' (the script has: {listed})")
    return hits[0]


def resolve_version(text: str, wanted: str | None) -> str | None:
    """The one version (cut) WANTED names (resolve_name's rule). With none named, a script must
    have only one version, since a Long and a Short each start their numbers again and say
    different lines. Every reader of a version name, a '## YouTube (cut)' heading included,
    comes here."""
    names = versions(text)
    if not wanted:  # a script with no '## ' version has one unnamed cut ('')
        if len(names) > 1:
            raise ValueError(f"the script has {len(names)} versions ({', '.join(names)}); name one")
        return (names[0] if names else None) or None
    if not any(names):
        raise ValueError(f"the script has one unnamed cut; leave out the version '{wanted}'")
    return resolve_name(names, wanted)


def in_version(text: str, wanted: str | None) -> list[Segment]:
    """The segments of one version (resolve_version's rules)."""
    cut = resolve_version(text, wanted)
    segs = segments(text)
    return segs if not wanted else [seg for seg in segs if seg.version == cut]


def section_cut(heading: str, cuts: list[str]) -> str | None:
    """The cut a '## YouTube ... (name)' heading names, by resolve_name's rule on the text in its
    closing parentheses; None for a heading that names no cut at all (or a script with no named
    cuts), which serves every cut. A ValueError when that text names no single cut, or when the
    heading names a cut anywhere else."""
    m = re.search(r"\(([^()]*)\)\s*$", heading)
    if cuts and m:
        return resolve_name(cuts, m.group(1))
    if any(says(tokens(heading), c) for c in cuts):  # 'Shorts' names Short; 'Ad' is no word here
        raise ValueError("it names a cut outside parentheses: end it with the cut, as (Short)")
    return None


def sections_for(text: str, cut: str | None, strict: bool = False) -> list[dict[str, str]]:
    """The '## YouTube' sections that go up with CUT: those naming it, else those naming no cut.
    STRICT raises on a heading whose name resolves to no single cut; otherwise it is skipped."""
    cuts = [v for v in versions(text) if v]
    named: list[tuple[str, dict[str, str]]] = []
    shared: list[dict[str, str]] = []
    for s in youtube_sections(text):
        try:
            c = section_cut(s["heading"], cuts)
        except ValueError as err:
            if strict:
                raise ValueError(f"{s['heading']!r}: {err}") from None
            continue
        if c is None:
            shared.append(s)
        else:
            named.append((c, s))
    return [s for c, s in named if c == cut] or shared


def youtube_section(text: str, cut: str | None) -> dict[str, str]:
    """The one '## YouTube' section that goes up with CUT (sections_for, strict)."""
    mine = sections_for(text, cut, strict=True)
    if len(mine) != 1:
        what = f"for the cut '{cut}'" if cut else "for this script"
        raise ValueError(
            f"{len(mine)} '## YouTube' sections {what}; give each cut one section headed "
            "'## YouTube metadata (cut)', or one plain '## YouTube metadata' for every cut"
        )
    return mine[0]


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


def prompt(seg: Segment, defined: dict[str, str] | None = None) -> str:
    """The segment as one Vids prompt: its looks (DEFINED) written out, its gesture times made
    clip-relative, and CLIP_RULES in place of its Visual Overlay.

    The script times gestures on the video's clock, but every clip Vids generates starts at 0:00.
    Only the avatar field's times shift; the spoken line and the rest stay verbatim.
    """
    span = SPAN.search(seg.heading)
    start = clock(*span.groups()[:2]) if span else 0

    def shift(match: re.Match[str]) -> str:
        t = max(clock(*match.groups()) - start, 0)
        return f"{match.group(0)[:2]} {t // 60}:{t % 60:02d}"

    lines = []
    for name, rule in FIELDS.items():
        if name == "Visual Overlay":
            lines += CLIP_RULES
            continue
        for label, _, body in seg.fields:
            if rule.search(label):
                if LOOK_FIELDS.search(label):
                    body = expand(body, defined or {})
                text = " ".join(part.strip() for part in body.splitlines() if part.strip())
                # only the fields the lint times: a time inside the spoken line is said aloud
                lines.append(f"{name}: {AT.sub(shift, text) if TIMED.search(label) else text}")
                break
    return "\n".join(lines)


def checked(text: str, names: bool = True) -> str:
    """TEXT when it passes the lint; a ValueError listing its problems otherwise. Every tool that
    reads a script (--prompt, the transcript gate, the upload) goes through here, so all of them
    hold it to the same grammar; only the upload, which publishes the description, also needs
    the Names rule (NAMES), so a script written before it can still be gated and prompted."""
    problems = check(text, names)
    if problems:
        listed = "; ".join(f"line {n}: {m}" for n, m in problems)
        raise ValueError(f"fix the script first (check_script.py): {listed}")
    return text


def print_prompt(path: pathlib.Path, wanted: str, version: str | None = None) -> int:
    text = path.read_text(encoding="utf-8")
    try:
        checked(text, names=False)
    except ValueError:
        for line, message in check(text, names=False):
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
    print(prompt(seg, looks(text)))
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
