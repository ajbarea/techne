#!/usr/bin/env python3
"""Flag a LaTeX document that reads as lists of statements instead of connected prose.

Run with ``python cohesion_check.py <main.tex>``. The latex gate imports it.

Read from the source, so a section's structure is seen as the author wrote it
rather than as pdftotext sets it. Two checks per section, reported for the eye:

- ``no-opening``: a section split into parts (subsections, run-in heads such
  as ``\\paragraph{}``, long list items) whose prose before the first part is too
  short to say what the section is for and how its parts connect.
- ``bare-run``: three or more headed blocks in a row (a paragraph after a head
  belongs to its block, as in LaTeX) where fewer than half say why in their
  first sentence.

Accepted papers trip both now and then, so neither decides anything alone. One
check over the whole document, ``list-profile``, compares three measures with
the range of accepted papers in ``cohesion-calibration.csv`` beside this file
and warns when two fall outside it: the share of sections with no opening, the
share of sentences inside headed blocks, and numbers or symbols per sentence.
"""

from __future__ import annotations

import argparse
import csv
import pathlib
import re
import sys
from typing import NamedTuple

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import length_budget

RUN_IN = ("paragraph", "subparagraph")
# A paragraph (not a list item) that opens with a short bold, italic or small-caps run ending in
# `.` or `:` is a run-in head: \textbf{Context.} The study..., {\bf Context.}, or a heading macro
# whose body is such a run (\newcommand{\head}[1]{\textit{#1:}}). The calibration writes a
# LaTeXML page's font runs back as \textbf{...} and reads them with this same rule.
LEAD_FONTS = ("textbf", "textit", "emph", "textsc")
LEAD_MAX_WORDS = 8
# Spacing that may come before a run-in head.
_PREFIX = re.compile(
    r"^(?:\s*(?:\\(?:noindent|indent|par|smallskip|medskip|bigskip|looseness=-?\d+)(?![A-Za-z])"
    r"|\\[vh]space\*?\{[^}]*\}))+"
)
# {\bf Context.} and its kin: a group opened by a font switch.
_FONT_GROUP = re.compile(r"\{\\(?:bf|it|em|sc|sl|bfseries|itshape|scshape|slshape)(?![A-Za-z])")
LISTS = ("itemize", "enumerate", "description", "compactitem", "compactenum", "inparaenum")
# Environments that hold no running prose; their bodies are dropped.
SKIP_ENVS = (
    "figure",
    "figure*",
    "table",
    "table*",
    "tikzpicture",
    "algorithm",
    "algorithmic",
    "lstlisting",
    "verbatim",
    "minted",
    "comment",
    "thebibliography",
    "abstract",
    "IEEEkeywords",
    "CCSXML",
    "tabular",
    "tabularx",
)
MATH_ENVS = (
    "equation",
    "equation*",
    "align",
    "align*",
    "gather",
    "gather*",
    "multline",
    "eqnarray",
)
END_OF_BODY = re.compile(
    r"\\(?:appendix(?![A-Za-z])|bibliography\{|printbibliography|begin\{thebibliography\}|end\{document\})"
)

# no-opening: an opening shorter than this cannot say what the section is for and how its
# parts connect. Two sentences: one for purpose, one for how the parts relate.
OPENING_MIN_SENTENCES = 2
OPENING_MIN_WORDS = 40
# A section needs an opening once it has this many parts.
OPENING_MIN_PARTS = 2

# bare-run: this many headed blocks in a row...
RUN_MIN_BLOCKS = 3
# ...flag when fewer than this share give a reason in their first sentence.
RUN_MIN_REASON_SHARE = 0.5
# A list item counts as a block only when it is a paragraph in disguise.
ITEM_MIN_WORDS = 30

# A reason or purpose stated: why a check or step exists, or what it decides.
REASON = re.compile(
    r"\b(?:because|since|so that|so as to|in order to|otherwise|therefore|thus|hence"
    r"|which means|as a result|for this reason|that is why|which is why|whether|lest"
    r"|ensures?|guarantees?|guards? against|rules? out|protects?|prevents?|avoids?"
    r"|purpose|aims?|goal|matters?|needed|requires?|depends? on"
    r"|to (?:test|check|show|ensure|guard|confirm|separate|tell|detect|catch|establish|answer"
    r"|decide|bound|prevent|verify|isolate|rule|keep|make sure|distinguish|measure|see|learn"
    r"|find out|know|avoid|exclude|control|estimate|compare|support|justify|motivate))\b"
    r"|, so\b|; so\b|\bso (?:it|a|an|the|that|we|they|each|no|any|this|these)\b",
    re.I,
)
# The opening of a one-argument macro definition, up to the `{` of its body; the body runs to
# the matching `}`, over as many lines as it takes.
_DEFINITION = re.compile(
    r"\\(?:(?:re)?newcommand|providecommand)\*?\s*\{?\s*\\(?P<new>[A-Za-z]+)\s*\}?\s*\[1\]\s*\{"
    r"|\\def\s*\\(?P<def>[A-Za-z]+)\s*#1\s*\{"
    r"|\\(?:New|Renew|Provide|Declare)DocumentCommand\s*\{?\s*\\(?P<doc>[A-Za-z]+)\s*\}?"
    r"\s*\{\s*m\s*\}\s*\{"
)
_SENTENCE_END = re.compile(r"(?<=[.!?])[\"')\]]*\s+(?=[A-Z(\[\\$0-9])")
_WORD = re.compile(r"[A-Za-z][A-Za-z'-]+")


class Finding(NamedTuple):
    kind: str
    section: str
    message: str
    where: str


def expand(path: pathlib.Path) -> str:
    """The root .tex as LaTeX reads it (graphe's length_budget.printed_source: inputs inlined
    from the root's folder, hidden blocks and comments dropped). Raises OSError when the root
    cannot be read."""
    return length_budget.printed_source(path)


# Expansion passes, so a macro whose body calls another macro is followed; a definition that
# calls itself stops here.
MACRO_PASSES = 5


def heading_macros(source: str) -> dict[str, str]:
    """{name: body} of every one-argument macro: each is expanded before the document is read,
    so a heading macro meets the same rules as the heading written out."""
    code = length_budget.printed_text(source)
    return {
        m["new"] or m["def"] or m["doc"]: code[m.end() : _braced(code, m.end()) - 1].strip()
        for m in _DEFINITION.finditer(code)
    }


def expand_macros(text: str, macros: dict[str, str]) -> str:
    """`text` with each heading macro replaced by its body around its argument, so
    \\head{Step one} reads as \\textit{Step one:} and meets the same lead-in rule."""
    if not macros:
        return text
    for _ in range(MACRO_PASSES):
        expanded = _expand_once(text, macros)
        if expanded == text:
            break
        text = expanded
    return text


def _expand_once(text: str, macros: dict[str, str]) -> str:
    call = re.compile(r"\\(?P<name>" + "|".join(map(re.escape, macros)) + r")\s*\{")
    out, pos = [], 0
    for m in call.finditer(text):
        if m.start() < pos:
            continue
        end = _braced(text, m.end())
        out += [text[pos : m.start()], macros[m["name"]].replace("#1", text[m.end() : end - 1])]
        pos = end
    return "".join(out) + text[pos:]


def _braced(text: str, start: int) -> int:
    """Index just past the `}` that closes a group whose content starts at `start` (just past its
    `{`), or len(text) when unbalanced. A backslash escapes the character after it."""
    depth, i = 1, start
    while i < len(text):
        ch = text[i]
        if ch == "\\":
            i += 2
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return len(text)


def _drop_envs(text: str, names: tuple[str, ...], placeholder: str) -> str:
    for name in names:
        pattern = re.compile(
            rf"\\begin\{{{re.escape(name)}\}}.*?\\end\{{{re.escape(name)}\}}", re.S
        )
        text = pattern.sub(placeholder, text)
    return text


def body(source: str) -> str:
    """The document body up to the bibliography or appendix, floats and display math dropped."""
    source = length_budget.printed_text(source)
    _, found, rest = source.partition("\\begin{document}")
    text = rest if found else source
    end = END_OF_BODY.search(text)
    if end:
        text = text[: end.start()]
    text = _drop_envs(text, SKIP_ENVS, "\n\n")
    text = _drop_envs(text, MATH_ENVS, " X ")
    text = re.sub(r"\\\[.*?\\\]|\$\$.*?\$\$", " X ", text, flags=re.S)
    return text


# Markers the walker splits on. Order matters only for readability.
_MARKER = re.compile(
    r"\\(?P<cmd>section|subsection|subsubsection|paragraph|subparagraph)\*?\s*(?:\[[^\]]*\])?\s*\{"
    r"|\\begin\{(?P<list>" + "|".join(LISTS) + r")\}(?:\[[^\]]*\])?"
    r"|\\end\{(?P<endlist>" + "|".join(LISTS) + r")\}"
    r"|\\item\b\s*(?:\[[^\]]*\])?"
    r"|(?P<blank>\n[ \t]*\n)"
)


def plain(tex: str) -> str:
    """LaTeX markup reduced to readable words; citations and math become placeholders."""
    tex = re.sub(
        r"\\(?:cite[tp]?|citeauthor|citeyear|autocite|parencite)\*?(?:\[[^\]]*\])*\{[^}]*\}",
        "[1]",
        tex,
    )
    tex = re.sub(r"\\(?:ref|eqref|autoref|cref|Cref|pageref)\{[^}]*\}", "1", tex)
    tex = re.sub(
        r"\\(?:label|bstctlcite|vspace|hspace|looseness|footnote)\*?(?:=-?\d+)?(?:\{[^}]*\})?",
        " ",
        tex,
    )
    tex = re.sub(r"\\url\{[^}]*\}|\\href\{[^}]*\}", " ", tex)
    tex = re.sub(r"(?<!\\)\$[^$]*\$", "X", tex)
    tex = re.sub(r"\\\(.*?\\\)", "X", tex, flags=re.S)
    tex = tex.replace("~", " ").replace("\\%", "%").replace("\\&", "&").replace("\\_", "_")
    tex = re.sub(r"``|''", '"', tex)
    tex = re.sub(r"---?", " - ", tex)
    # Unwrap \cmd{...} to its argument, repeatedly, innermost first.
    while True:  # each pass shortens the text, so this ends
        new = re.sub(r"\\[A-Za-z]+\*?(?:\[[^\]]*\])?\{([^{}]*)\}", r"\1", tex)
        if new == tex:
            break
        tex = new
    tex = re.sub(r"\\[A-Za-z]+\*?", " ", tex)
    tex = re.sub(r"\\.", " ", tex)
    tex = tex.replace("{", "").replace("}", "")
    return " ".join(tex.split())


def sentences(text: str) -> list[str]:
    """The sentences of plain text; an abbreviation's dot (e.g., Fig.) ends none."""
    text = re.sub(r"\b(e\.g|i\.e|et al|cf|vs|Fig|Sec|Eq|Tab|No)\.", lambda m: m[1] + "\u2024", text)
    return [s.replace("\u2024", ".") for s in _SENTENCE_END.split(text) if _WORD.search(s)]


class Block(NamedTuple):
    """One unit inside a section: an opening paragraph, a headed block, or a list item."""

    kind: str  # "prose", "head", "item", "sub"
    heading: str
    paragraphs: list[str]


class Section(NamedTuple):
    title: str
    blocks: list[Block]


def _run_in(paragraph: str) -> tuple[str, str] | None:
    """(heading, rest) when the paragraph opens with a short font run that ends in a stop."""
    stripped = _PREFIX.sub("", paragraph).lstrip()
    m = re.match(r"\\(?:" + "|".join(LEAD_FONTS) + r")\s*\{", stripped) or _FONT_GROUP.match(
        stripped
    )
    if not m:
        return None
    end = _braced(stripped, m.end())
    return lead_in(plain(stripped[m.end() : end - 1]), stripped[end:])


def lead_in(lead: str, rest: str) -> tuple[str, str] | None:
    """(heading, rest) when a bold or italic `lead` opening a paragraph reads as a run-in head:
    at most LEAD_MAX_WORDS words, ending in `.` or `:` itself or just after it."""
    after = rest.lstrip()
    if len(lead.split()) > LEAD_MAX_WORDS or not lead.strip():
        return None
    if lead.rstrip().endswith((".", ":")):
        return lead.strip(), rest
    if after.startswith((".", ":")):
        return lead.strip() + after[0], after[1:]
    return None


def parse(source: str) -> list[Section]:
    # Expanded before body() drops floats and math, so a macro that wraps one is dropped too.
    code = length_budget.printed_text(source)
    text = body(expand_macros(code, heading_macros(code)))
    sections: list[Section] = []
    blocks: list[Block] = []
    title = "(before the first section)"
    kind, heading, paras = "prose", "", []
    list_depth = 0

    def flush_para(raw: str) -> None:
        nonlocal kind, heading, paras
        raw = raw.strip()
        if not raw:
            return
        if list_depth == 0 and (run := _run_in(raw)):
            close_block()
            kind, heading = "head", run[0]
            raw = run[1]
        words = plain(raw)
        if _WORD.search(words):
            paras.append(words)

    def close_block() -> None:
        nonlocal kind, heading, paras
        if paras:
            blocks.append(Block(kind, heading, paras))
        kind, heading, paras = "prose", "", []  # an \item or a list's start sets "item"

    def close_section() -> None:
        nonlocal blocks
        close_block()
        if blocks or title != "(before the first section)":
            sections.append(Section(title, blocks))
        blocks = []

    # Every marker ends the paragraph before it; what it opens depends on the marker.
    pos = 0
    for m in _MARKER.finditer(text):
        flush_para(text[pos : m.start()])
        pos = m.end()
        if m["cmd"]:
            end = _braced(text, m.end())
            name = plain(text[m.end() : end - 1])
            pos = end
            if m["cmd"] == "section":
                close_section()
                title = name
            else:
                close_block()
                kind, heading = ("head" if m["cmd"] in RUN_IN else "sub"), name
        elif m["list"]:
            if list_depth == 0:
                close_block()
            list_depth += 1
            kind = "item"
        elif m["endlist"]:
            list_depth = max(0, list_depth - 1)
            if list_depth == 0:
                close_block()
        elif not m["blank"] and list_depth == 1:  # an \item of the outermost list
            close_block()
            kind = "item"
    flush_para(text[pos:])
    close_section()
    return sections


def _is_block(block: Block) -> bool:
    if block.kind in ("head", "sub"):
        return True
    return block.kind == "item" and sum(len(p.split()) for p in block.paragraphs) >= ITEM_MIN_WORDS


def _reason_up_front(block: Block) -> bool:
    """A reason in the heading or the block's first sentence (a stored paragraph has a word)."""
    first = sentences(block.paragraphs[0])[0]
    return bool(REASON.search(block.heading + " " + first))


def _short(text: str, n: int = 8) -> str:
    words = text.split()
    return " ".join(words[:n]) + (" ..." if len(words) > n else "")


def check_section(section: Section) -> list[Finding]:
    found: list[Finding] = []
    blocks = section.blocks
    parts = [b for b in blocks if _is_block(b)]
    opening: list[str] = []
    for b in blocks:
        if b.kind != "prose":
            break
        opening.extend(b.paragraphs)
    text = " ".join(opening)
    n_sent, n_words = len(sentences(text)), len(text.split())
    if len(parts) >= OPENING_MIN_PARTS and (
        n_sent < OPENING_MIN_SENTENCES or n_words < OPENING_MIN_WORDS
    ):
        found.append(
            Finding(
                "no-opening",
                section.title,
                f"{len(parts)} parts under an opening of {n_sent} sentence(s), {n_words} words; "
                "open with what the section is for and how its parts connect",
                _short(text) or "(no opening prose)",
            )
        )

    run: list[Block] = []

    def close_run() -> None:
        if len(run) >= RUN_MIN_BLOCKS:
            reasons = sum(_reason_up_front(b) for b in run)
            if reasons / len(run) < RUN_MIN_REASON_SHARE:
                found.append(
                    Finding(
                        "bare-run",
                        section.title,
                        f"{len(run)} headed blocks in a row, {reasons} saying why in their first "
                        "sentence; give each its reason before what it does",
                        ", ".join(_short(b.heading or b.paragraphs[0], 4) for b in run[:4]),
                    )
                )
        run.clear()

    for b in blocks:
        if _is_block(b):
            run.append(b)
        elif b.kind == "prose":
            close_run()
    close_run()

    return found


CALIBRATION = pathlib.Path(__file__).resolve().parent / "cohesion-calibration.csv"
# The three measures list-profile compares, as named in the calibration file's header.
MEASURES = ("no_opening_share", "block_share", "numbers_per_sentence")
# Warn when this many measures fall outside the accepted range.
PROFILE_MIN_OUTSIDE = 2
# A document with fewer body sections is too small for a profile (an assignment, a note).
PROFILE_MIN_SECTIONS = 4
_NUMBER = re.compile(r"\b\d[\d.,%]*\b|\bX\b")


class Profile(NamedTuple):
    sections: int
    no_opening_share: float
    block_share: float
    numbers_per_sentence: float


def body_sections(source: str) -> list[Section]:
    return [s for s in parse(source) if s.title != "(before the first section)"]


def profile(sections: list[Section]) -> Profile:
    """The three list-profile measures of a parsed document."""
    no_opening = sum(any(f.kind == "no-opening" for f in check_section(s)) for s in sections)
    total = in_blocks = numbers = 0
    for section in sections:
        for block in section.blocks:
            sents = [x for para in block.paragraphs for x in sentences(para)]
            total += len(sents)
            numbers += sum(len(_NUMBER.findall(x)) for x in sents)
            if block.kind != "prose":
                in_blocks += len(sents)
    n = len(sections)
    return Profile(
        n,
        no_opening / n if n else 0.0,
        in_blocks / total if total else 0.0,
        numbers / total if total else 0.0,
    )


def envelope(path: pathlib.Path = CALIBRATION) -> dict[str, float]:
    """The largest value each measure takes in an accepted paper. Raises OSError or
    ValueError on a missing or malformed file; callers stay advisory."""
    lines = path.read_text(encoding="utf-8").splitlines()
    rows = list(csv.DictReader(line for line in lines if not line.startswith("#")))
    if not rows:
        raise ValueError(f"no rows in {path}")
    return {m: max(float(row[m]) for row in rows) for m in MEASURES}


def profile_finding(found: Profile, limits: dict[str, float]) -> Finding | None:
    """A list-profile finding when enough measures sit above every accepted paper's."""
    if found.sections < PROFILE_MIN_SECTIONS:
        return None
    outside = [m for m in MEASURES if getattr(found, m) > limits[m]]
    if len(outside) < PROFILE_MIN_OUTSIDE:
        return None
    detail = ", ".join(f"{m} {getattr(found, m):.2f} > {limits[m]:.2f}" for m in outside)
    return Finding(
        "list-profile",
        "(whole document)",
        f"{len(outside)} of {len(MEASURES)} measures above every accepted paper's ({detail}); "
        "the document reads as lists of statements",
        CALIBRATION.name,
    )


def check(source: str, limits: dict[str, float] | None = None) -> list[Finding]:
    """Section findings, then the document's list-profile finding when it has one; a note
    instead when no section was read, so an empty read never passes as clean."""
    sections = body_sections(source)
    if not sections:
        return [
            Finding(
                "no-sections",
                "(whole document)",
                "no \\section read, so nothing was checked; \\import and \\subfile are not "
                "followed",
                "",
            )
        ]
    found = [f for s in sections for f in check_section(s)]
    whole = profile_finding(profile(sections), envelope() if limits is None else limits)
    return found + ([whole] if whole else [])


def check_file(path: pathlib.Path, limits: dict[str, float] | None = None) -> list[Finding]:
    return check(expand(path), limits)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("path", type=pathlib.Path, help="the root .tex of a document")
    ap.add_argument(
        "--profile",
        action="store_true",
        help="print a cohesion-calibration.csv row: name, sections, the three measures",
    )
    args = ap.parse_args()
    if args.path.suffix != ".tex" or not args.path.is_file():
        print(f"cohesion_check: no .tex file at {args.path}", file=sys.stderr)
        return 2
    try:
        source = expand(args.path)
    except OSError as exc:
        print(f"cohesion_check: cannot read {args.path}: {exc}", file=sys.stderr)
        return 2
    if args.profile:
        found = profile(body_sections(source))
        values = (f"{getattr(found, m):.3f}" for m in MEASURES)
        print(",".join([args.path.stem, str(found.sections), *values]))
        return 0
    found = check(source)
    for f in found:
        print(f"{f.kind:<14} [{f.section}] {f.message}  ({f.where})")
    if not found:
        print("no cohesion findings")
    return 0


if __name__ == "__main__":
    sys.exit(main())
