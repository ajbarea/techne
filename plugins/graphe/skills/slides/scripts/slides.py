#!/usr/bin/env python3
"""Gate a deck before it is presented, and render it through the app that will show it.

    python slides.py check  <deck/index.html|deck.pptx|deck.pdf> [--level AAA|AA] [--min-pt 14]
                            [--jargon a,b] [--backup-from N] [--allow-dark]
    python slides.py render <deck/index.html|deck.pptx|deck.pdf> <out-dir>
                            [--renderer auto|powerpoint|libreoffice] [--dpi 80]
    python slides.py script <deck/index.html|deck.pptx> [--wpm 140]
    python slides.py pptx   <deck/index.html> <out.pptx> [--images <dir>] [--editable]
    python slides.py pdf    <deck/index.html> <out.pdf>
    python slides.py palette "#6a1b6e,#e66100,#33bbee" [--ground "#ffffff"] [--room 0.3]

A reveal.js web deck (``.html``) is checked and rendered in Chromium through Playwright,
with axe-core for contrast and alt text; it needs ``playwright`` and
``axe-playwright-python`` (pinned in PLAYWRIGHT and AXE below) and, for contact sheets,
Pillow. ``script`` reads a web deck in the same browser. ``pdf`` exports a web deck as a
vector PDF, one page per slide with every fragment shown. ``pptx`` exports a web deck for
PowerPoint, one picture per slide with every fragment shown and the script in the notes; it
also needs ``python-pptx`` (pinned in PPTX below, and part of WITH_BROWSER). ``pptx
--editable`` places native text and tables where Chromium lays them out instead (see
pptx_editable.py), for a reveal.js deck or a custom deck of ``section.slide`` elements.

A PDF (a Typst or Beamer deck, say) gets the gates its text can answer: titles, density,
figures, em-dashes and jargon, read page by page with poppler's ``pdftotext``. Contrast, alt
text and speaker notes live in the source, so they are reported as not checked.

A ``.pptx`` or PDF needs no Python dependencies. ``render`` needs poppler's ``pdftoppm``
plus either PowerPoint (native Windows, or Windows from WSL) or LibreOffice; with Pillow
importable it also writes 2x2 contact sheets.

The XML is parsed, never grepped. pptxgenjs writes ``<p:ph>`` with its
attributes on separate lines, so a one-line pattern for ``type="title"`` finds
nothing on a deck where every slide has a title.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import pathlib
import posixpath
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from html.parser import HTMLParser

# The install table and the PowerPoint lookup ship in the plugin's _shared/ directory.
sys.dont_write_bytecode = True  # a missing-tool exit leaves no file behind in the plugin cache
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[3] / "_shared"))
import doctor_lib  # noqa: E402  # ty: ignore[import-not-found]

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import pptx_editable  # noqa: E402

SETUP = "/graphe:setup"

ERROR, BLOCK, WARN, REVIEW, INFO = "ERROR", "BLOCK", "WARN", "REVIEW", "INFO"
RANK = {ERROR: 0, BLOCK: 1, WARN: 2, REVIEW: 3, INFO: 4}

NS = {
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "pr": "http://schemas.openxmlformats.org/package/2006/relationships",
    "dc": "http://purl.org/dc/elements/1.1/",
}
_R_ID = f"{{{NS['r']}}}id"

# (normal, large) minimum ratios. Large = 18pt+, or 14pt+ bold (WCAG 2.x definition).
LEVELS = {"AAA": (7.0, 4.5), "AA": (4.5, 3.0)}

# Families that render in both PowerPoint and Google Slides without substitution.
PORTABLE_FONTS = {
    "arial",
    "calibri",
    "cambria",
    "consolas",
    "courier new",
    "georgia",
    "times new roman",
    "trebuchet ms",
    "verdana",
}

# A figure, as opposed to a label: percentages, ratios, decimals, "x of y", long numbers.
# A thousands-separated number is one figure, not two; a four-digit year is a label.
_FIGURE = re.compile(
    r"\d+(?:\.\d+)?\s?%|\b\d+\s?/\s?\d+\b|\b\d+\.\d+\b|\b\d+ of \d+\b"
    r"|\b\d{1,3}(?:,\d{3})+\b|(?<![\w,])(?!(?:19|20)\d\d\b)\d{3,}\b"
)
# Only a divider titled exactly like one; a talk about backups is not a divider.
_BACKUP_TITLE = re.compile(r"^\s*(?:backup|appendix)(?:\s+slides?)?\s*$", re.I)
_WORD = re.compile(r"[\w\u2019'-]+")
# A page counter in a PDF footer ("3 / 19"), never part of a slide's text.
_PAGE_COUNTER = re.compile(r"^\s*\d+\s*/\s*\d+\s*$")


def jargon_hits(text: str, terms: tuple[str, ...]) -> list[str]:
    """The listed terms that appear in the text as whole words, case-insensitively."""
    return [
        term for term in terms if re.search(rf"(?<![\w-]){re.escape(term)}(?![\w-])", text, re.I)
    ]


class Finding:
    __slots__ = ("gate", "message", "severity", "slide")

    def __init__(self, severity: str, gate: str, message: str, slide: int | None = None) -> None:
        self.severity = severity
        self.gate = gate
        self.message = message
        self.slide = slide

    def __str__(self) -> str:
        where = f"slide {self.slide:>2}  " if self.slide else ""
        return f"{self.severity:<6} {self.gate:<15} {where}{self.message}"


# ------------------------------------------------------------------ colour --


def luminance(hex6: str) -> float:
    out = []
    for i in (0, 2, 4):
        c = int(hex6[i : i + 2], 16) / 255
        out.append(c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4)
    return 0.2126 * out[0] + 0.7152 * out[1] + 0.0722 * out[2]


def contrast(fg: str, bg: str) -> float:
    hi, lo = sorted((luminance(fg), luminance(bg)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def is_large(size_pt: float | None, bold: bool) -> bool:
    if size_pt is None:
        return False
    return size_pt >= 18 or (bold and size_pt >= 14)


# ---------------------------------------------------------------- package --


class Package:
    """Read-only view of the parts a check needs. Slide order comes from sldIdLst."""

    def __init__(self, path: pathlib.Path) -> None:
        self.zip = zipfile.ZipFile(path)
        self.names = set(self.zip.namelist())
        self._xml: dict[str, ET.Element] = {}
        self._rels: dict[str, dict[str, tuple[str, str]]] = {}

    def xml(self, part: str) -> ET.Element:
        if part not in self._xml:
            self._xml[part] = ET.fromstring(self.zip.read(part))
        return self._xml[part]

    def rels(self, part: str) -> dict[str, tuple[str, str]]:
        """Relationship id -> (type suffix, absolute part name)."""
        if part in self._rels:
            return self._rels[part]
        folder, name = posixpath.split(part)
        rels_part = posixpath.join(folder, "_rels", name + ".rels")
        out: dict[str, tuple[str, str]] = {}
        if rels_part in self.names:
            for rel in self.xml(rels_part).findall("pr:Relationship", NS):
                if rel.get("TargetMode") == "External":
                    continue
                target = rel.get("Target", "")
                # A target starting with "/" is from the package root (Open XML SDK style).
                absolute = (
                    posixpath.normpath(target.lstrip("/"))
                    if target.startswith("/")
                    else posixpath.normpath(posixpath.join(folder, target))
                )
                out[rel.get("Id", "")] = (rel.get("Type", "").rsplit("/", 1)[-1], absolute)
        self._rels[part] = out
        return out

    def related(self, part: str, kind: str) -> str | None:
        for rel_type, target in self.rels(part).values():
            if rel_type == kind:
                return target
        return None

    def slides(self) -> list[str]:
        pres = "ppt/presentation.xml"
        rels = self.rels(pres)
        order = self.xml(pres).findall("p:sldIdLst/p:sldId", NS)
        return [rels[s.get(_R_ID, "")][1] for s in order if s.get(_R_ID, "") in rels]

    def doc_title(self) -> str:
        """The deck's Title property (File > Info), from the package's core properties."""
        try:  # a property, never a reason the deck cannot be checked
            core = self.related("", "core-properties")
            if not core or core not in self.names:
                return ""
            el = self.xml(core).find("dc:title", NS)
        except (ET.ParseError, KeyError):
            return ""
        return " ".join((el.text or "").split()) if el is not None else ""

    def theme_fonts(self, slide: str) -> dict[str, str]:
        """`+mj-lt` / `+mn-lt` references resolved through the slide's master theme."""
        layout = self.related(slide, "slideLayout")
        master = self.related(layout, "slideMaster") if layout else None
        theme = self.related(master, "theme") if master else None
        if not theme or theme not in self.names:
            return {}
        scheme = self.xml(theme).find("a:themeElements/a:fontScheme", NS)
        out = {}
        for ref, role in (("+mj-lt", "majorFont"), ("+mn-lt", "minorFont")):
            latin = scheme.find(f"a:{role}/a:latin", NS) if scheme is not None else None
            if latin is not None and latin.get("typeface"):
                out[ref] = latin.get("typeface", "")
        return out


# A surface whose colour is not one opaque sRGB value: a picture, gradient,
# pattern, theme-styled or translucent fill. Text over it is not measured.
UNKNOWN = "?"
_PAINTS = ("a:gradFill", "a:blipFill", "a:pattFill", "a:grpFill")


def solid_fill(parent: ET.Element | None) -> str | None:
    """Opaque sRGB solid fill of a run or cell property block, else None."""
    if parent is None:
        return None
    clr = parent.find("a:solidFill/a:srgbClr", NS)
    if clr is None or clr.find("a:alpha", NS) is not None:
        return None
    return clr.get("val", "").upper()


def fill_of(sppr: ET.Element | None, style: ET.Element | None = None) -> str | None:
    """Opaque sRGB fill, UNKNOWN for any other paint, None for no fill."""
    if sppr is not None:
        if sppr.find("a:noFill", NS) is not None:
            return None
        solid = sppr.find("a:solidFill", NS)
        if solid is not None:
            return solid_fill(sppr) or UNKNOWN
        if any(sppr.find(paint, NS) is not None for paint in _PAINTS):
            return UNKNOWN
    ref = style.find("a:fillRef", NS) if style is not None else None
    if ref is not None and ref.get("idx", "0") != "0":
        return UNKNOWN
    return None


def background(pkg: Package, slide: str) -> str | None:
    """The first level (slide, layout, master) that defines a background decides it.

    A theme-referenced (bgRef), picture or gradient background is not a colour
    this check can measure against, so it yields None rather than falling
    through to a solid colour further up that is not what the audience sees.
    """
    part: str | None = slide
    for next_kind in ("slideLayout", "slideMaster", None):
        if part is None:
            return None
        bg = pkg.xml(part).find("p:cSld/p:bg", NS)
        if bg is not None:
            fill = fill_of(bg.find("p:bgPr", NS))
            return fill if fill not in (None, UNKNOWN) else None
        part = pkg.related(part, next_kind) if next_kind else None
    return None


_TITLE_TYPES = ("title", "ctrTitle")


# Placeholders whose text is chrome, never the slide's message: dates, footers, headers, numbers.
_CHROME_TYPES = ("dt", "ftr", "hdr", "sldNum")


def _points(sz: str | None) -> float | None:
    """A size attribute (hundredths of a point) in points; None when unset or not an integer."""
    try:
        return int(sz) / 100 if sz else None
    except (ValueError, OverflowError):
        return None


def inherited_size(
    pkg: Package, slide: str, ph_type: str = "title", idx: str | None = None
) -> float | None:
    """The point size a placeholder's run with no size of its own shows: the layout's placeholder
    with the same idx (else the same type), then the master's title or body style. None when
    neither sets one."""
    layout = pkg.related(slide, "slideLayout")
    kind_of = ph_type
    if layout and layout in pkg.names:
        held = [
            (ph, sp)
            for sp in pkg.xml(layout).iter(f"{{{NS['p']}}}sp")
            if (ph := sp.find("p:nvSpPr/p:nvPr/p:ph", NS)) is not None
        ]
        match = next((h for h in held if idx is not None and h[0].get("idx") == idx), None)
        if match is None:
            match = next((h for h in held if h[0].get("type", "body") == ph_type), None)
        if match is not None:
            kind_of = match[0].get("type", "body")
            rpr = match[1].find("p:txBody/a:lstStyle/a:lvl1pPr/a:defRPr", NS)
            if rpr is not None and (size := _points(rpr.get("sz"))) is not None:
                return size
    master = pkg.related(layout, "slideMaster") if layout else None
    if master and master in pkg.names:
        style = "titleStyle" if kind_of in _TITLE_TYPES else "bodyStyle"
        rpr = pkg.xml(master).find(f"p:txStyles/p:{style}/a:lvl1pPr/a:defRPr", NS)
        if rpr is not None:
            return _points(rpr.get("sz"))
    return None


def inherited_title_size(pkg: Package, slide: str) -> float | None:
    """The point size a title run with no size of its own shows."""
    return inherited_size(pkg, slide)


def title_size(pkg: Package, slide: str) -> float:
    """Title point size for the contrast threshold; titles inherit it when unset.

    Every stock title style is 32pt or larger, so without one a title is large text.
    """
    size = inherited_title_size(pkg, slide)
    return size if size is not None else 18.0


class Run:
    __slots__ = ("bold", "color", "effective", "field", "font", "size", "text")

    def __init__(self, el: ET.Element, field: bool) -> None:
        rpr = el.find("a:rPr", NS)
        self.text = "".join(t.text or "" for t in el.findall("a:t", NS))
        self.field = field
        sz = rpr.get("sz") if rpr is not None else None
        self.size = _points(sz)
        self.effective = self.size  # size for the contrast threshold, after inheritance
        self.bold = rpr is not None and rpr.get("b") in ("1", "true")
        self.color = solid_fill(rpr)
        latin = rpr.find("a:latin", NS) if rpr is not None else None
        self.font = latin.get("typeface") if latin is not None else None


def _hidden(pr: ET.Element | None) -> bool:
    return pr is not None and pr.get("hidden") in ("1", "true")


def _local(el: ET.Element) -> str:
    return el.tag.rsplit("}", 1)[-1]


def runs(body: ET.Element | None) -> list[Run]:
    if body is None:
        return []
    out = [Run(r, False) for r in body.iter(f"{{{NS['a']}}}r")]
    out += [Run(f, True) for f in body.iter(f"{{{NS['a']}}}fld")]
    return out


def text_of(body: ET.Element | None, fields: bool = True) -> str:
    """Visible text, one line per paragraph, with line breaks as spaces."""
    if body is None:
        return ""
    return "\n".join(_para_text(p, fields) for p in body.findall("a:p", NS)).strip()


def _para_text(para: ET.Element, fields: bool = True) -> str:
    bits = []
    for child in para:
        tag = _local(child)
        if tag == "r" or (tag == "fld" and fields):
            bits.append("".join(t.text or "" for t in child.findall("a:t", NS)))
        elif tag == "br":
            bits.append(" ")
    return "".join(bits)


def _coord(raw: str | None) -> int | None:
    """An OOXML coordinate attribute in EMUs (0 when omitted); None when not an integer."""
    if raw is None:
        return 0
    try:
        return int(raw)
    except (ValueError, OverflowError):
        return None


def box(el: ET.Element) -> tuple[int, int, int, int] | None:
    xfrm = el.find("p:spPr/a:xfrm", NS)
    if xfrm is None:
        xfrm = el.find("p:xfrm", NS)
    if xfrm is None:
        return None
    off, ext = xfrm.find("a:off", NS), xfrm.find("a:ext", NS)
    if off is None or ext is None:
        return None
    x, y = _coord(off.get("x")), _coord(off.get("y"))
    cx, cy = _coord(ext.get("cx")), _coord(ext.get("cy"))
    if x is None or y is None or cx is None or cy is None:
        return None
    return x, y, cx, cy


def contains(outer: tuple[int, int, int, int], inner: tuple[int, int, int, int]) -> bool:
    cx, cy = inner[0] + inner[2] / 2, inner[1] + inner[3] / 2
    return outer[0] <= cx <= outer[0] + outer[2] and outer[1] <= cy <= outer[1] + outer[3]


Surface = tuple[tuple[int, int, int, int], str]


def _font_scale(raw: str | None) -> float:
    """normAutofit's fontScale as a fraction: thousandths of a percent ("62500") or, in Strict
    OOXML, a percent string ("62.5%"). A missing or out-of-range value reads as no scaling."""
    try:
        value = float(raw[:-1]) / 100 if raw and raw.endswith("%") else int(raw or 100000) / 1e5
    except (ValueError, OverflowError):
        return 1.0
    return value if 0 < value <= 1 else 1.0


class Slide:
    """Everything the gates read from one slide, in z-order."""

    def __init__(self, pkg: Package, part: str, number: int) -> None:
        self.number = number
        self.bg = background(pkg, part)
        self.title_pt = title_size(pkg, part)
        self._pkg, self._part = pkg, part
        # Per visible text shape, for the title slide: (is the title placeholder, its lines as
        # (text, known point sizes as shown)).
        self.blocks: list[tuple[bool, list[tuple[str, list[float]]]]] = []
        self.fonts = pkg.theme_fonts(part)
        self.title = ""
        self.has_title = False
        self.body_text: list[str] = []
        self.text_runs: list[tuple[Run, str | None]] = []  # (run, colour behind it)
        self.pictures: list[bool] = []  # has alt text or is marked decorative
        tree = pkg.xml(part).find("p:cSld/p:spTree", NS)
        if tree is not None:
            self._walk(tree, [], in_group=False)
        notes = pkg.related(part, "notesSlide")
        self.notes = _notes_text(pkg, notes) if notes else ""

    def _walk(
        self, container: ET.Element, filled: list[Surface], in_group: bool, hidden: bool = False
    ) -> None:
        for el in container:
            tag = _local(el)
            if tag == "sp":
                self._shape(el, filled, in_group, hidden)
            elif tag == "pic":
                pr = el.find("p:nvPicPr/p:cNvPr", NS)
                descr = (pr.get("descr") or "").strip() if pr is not None else ""
                decorative = b'decorative val="1"' in ET.tostring(el)
                self.pictures.append(bool(descr) or decorative)
                rect = box(el)
                if rect is not None and not in_group:
                    filled.append((rect, UNKNOWN))
            elif tag == "graphicFrame":
                self._table(el, filled, in_group)
            elif tag == "grpSp":
                # Child offsets are in the group's own coordinate space.
                self._walk(el, filled, True, hidden or _hidden(el.find("p:nvGrpSpPr/p:cNvPr", NS)))
            elif tag == "AlternateContent" and len(el):
                self._walk(el[0], filled, in_group, hidden)

    def _behind(self, el: ET.Element, filled: list[Surface], in_group: bool) -> str | None:
        if in_group:
            return UNKNOWN
        rect = box(el)
        if rect is not None:
            for outer, fill in reversed(filled):
                if contains(outer, rect):
                    return fill
        return self.bg

    def _shape(
        self, el: ET.Element, filled: list[Surface], in_group: bool, hidden: bool = False
    ) -> None:
        ph = el.find("p:nvSpPr/p:nvPr/p:ph", NS)
        ph_type = ph.get("type", "body") if ph is not None else None
        hidden = hidden or _hidden(el.find("p:nvSpPr/p:cNvPr", NS))
        body = el.find("p:txBody", NS)
        found = runs(body)
        own = fill_of(el.find("p:spPr", NS), el.find("p:style", NS))
        behind = own if own is not None else self._behind(el, filled, in_group)
        if ph_type in ("title", "ctrTitle"):
            text = text_of(body)
            self.has_title = self.has_title or bool(text)
            self.title = self.title or " ".join(text.split())
            for r in found:
                r.effective = r.size if r.size is not None else self.title_pt
            if not hidden:
                self._block(True, body, ph, ph_type, found)
        elif ph_type != "sldNum":
            text = text_of(body, fields=False)
            if text:
                self.body_text.append(text)
                if not hidden and ph_type not in _CHROME_TYPES:
                    self._block(False, body, ph, ph_type, found)
        self.text_runs += [(r, behind) for r in found if r.text.strip()]
        rect = box(el)
        if own is not None and rect is not None and not in_group:
            filled.append((rect, own))

    def _block(
        self,
        is_title: bool,
        body: ET.Element | None,
        ph: ET.Element | None,
        ph_type: str | None,
        found: list[Run],
    ) -> None:
        """Record a text shape's lines with the sizes they show: inherited sizes resolved, and
        PowerPoint's shrink-on-overflow scale applied."""
        if body is None or self.number != 1:
            return
        inherit = (
            inherited_size(self._pkg, self._part, ph_type, ph.get("idx"))
            if ph is not None and ph_type and any(r.size is None for r in found)
            else None
        )
        fit = body.find("a:bodyPr/a:normAutofit", NS)
        scale = _font_scale(fit.get("fontScale")) if fit is not None else 1.0
        lines = []
        for para in body.findall("a:p", NS):
            # A line break (Shift+Enter) starts a new line inside the paragraph.
            line: list[ET.Element] = []
            for child in [*para, None]:
                if child is not None and _local(child) != "br":
                    line.append(child)
                    continue
                text = "".join(
                    "".join(t.text or "" for t in c.findall("a:t", NS))
                    for c in line
                    if _local(c) in ("r", "fld")
                )
                shown = [
                    r.size if r.size is not None else inherit
                    for c in line
                    if _local(c) == "r"
                    for r in [Run(c, False)]
                    if r.text.strip()
                ]
                lines.append((text, [z * scale for z in shown if z is not None]))
                line = []
        self.blocks.append((is_title, lines))

    def _table(self, el: ET.Element, filled: list[Surface], in_group: bool) -> None:
        frame_bg = self._behind(el, filled, in_group)
        for cell in el.iter(f"{{{NS['a']}}}tc"):
            own = fill_of(cell.find("a:tcPr", NS))
            fill = own if own is not None else frame_bg
            body = cell.find("a:txBody", NS)
            text = text_of(body)
            if text:
                self.body_text.append(text)
            self.text_runs += [(r, fill) for r in runs(body) if r.text.strip()]


def is_backup_divider(title: str) -> bool:
    """True for the slide that ends the talk; it and every slide after it are backup."""
    return bool(_BACKUP_TITLE.match(title))


def _notes_text(pkg: Package, part: str) -> str:
    out = []
    for sp in pkg.xml(part).iter(f"{{{NS['p']}}}sp"):
        ph = sp.find("p:nvSpPr/p:nvPr/p:ph", NS)
        if ph is not None and ph.get("type") == "body":
            out.append(text_of(sp.find("p:txBody", NS), fields=False))
    return "\n".join(t for t in out if t).strip()


# ------------------------------------------------------------------ gates --


def check(
    path: pathlib.Path,
    level: str = "AAA",
    min_pt: float = 14,
    dense_words: int = 60,
    title_words: int = 14,
    jargon: tuple[str, ...] = (),
    backup_from: int | None = None,
    allow_dark: bool = False,
) -> list[Finding]:
    if path.suffix.lower() == ".pdf":
        return check_pdf(path, dense_words, title_words, jargon, backup_from)
    if path.suffix.lower() in HTML:
        return check_html(
            path, level, min_pt, dense_words, title_words, jargon, backup_from, allow_dark
        )
    try:
        pkg = Package(path)
        parts = pkg.slides()
    except (zipfile.BadZipFile, KeyError, ET.ParseError, OSError) as exc:
        return [Finding(ERROR, "unreadable", f"{path}: {exc}")]
    if not parts:
        return [Finding(ERROR, "unreadable", f"{path}: no slides in sldIdLst")]

    normal, large = LEVELS[level]
    found: list[Finding] = []
    titles: dict[str, list[int]] = {}
    fonts: dict[str, set[int]] = {}
    no_notes: list[int] = []
    said: list[tuple[int, str]] = []
    unchecked = 0
    in_backup = False
    doc_title = pkg.doc_title()

    for number, part in enumerate(parts, 1):
        try:
            s = Slide(pkg, part, number)
        except (KeyError, ET.ParseError) as exc:
            found.append(Finding(ERROR, "unreadable", f"{part}: {exc}", number))
            continue
        if not s.has_title:
            found.append(
                Finding(
                    BLOCK,
                    "no-title",
                    "no title placeholder with text; screen readers see an untitled slide",
                    number,
                )
            )
        else:
            titles.setdefault(s.title.casefold(), []).append(number)
        in_backup = (
            in_backup
            or is_backup_divider(s.title)
            or (backup_from is not None and number >= backup_from)
        )

        pairs: dict[tuple[str, str, bool], str] = {}
        for run, behind in s.text_runs:
            font = s.fonts.get(run.font, run.font) if run.font else None
            if font and not font.startswith("+"):
                fonts.setdefault(font, set()).add(number)
            if not run.field and run.size is not None and run.size < min_pt:
                found.append(
                    Finding(
                        WARN,
                        "small-text",
                        f"{run.size:g}pt < {min_pt:g}pt: {run.text.strip()[:40]!r}",
                        number,
                    )
                )
            if run.color is None or behind in (None, UNKNOWN):
                unchecked += 1
                continue
            big = is_large(run.effective, run.bold)
            if contrast(run.color, behind) < (large if big else normal):
                pairs.setdefault((run.color, behind, big), run.text.strip()[:40])
        for (fg, bg, big), sample in pairs.items():
            need = large if big else normal
            kind = "large" if big else "normal"
            found.append(
                Finding(
                    BLOCK,
                    "contrast",
                    f"#{fg} on #{bg} = {contrast(fg, bg):.2f}:1, {kind} text needs {need}:1 "
                    f"({level}): {sample!r}",
                    number,
                )
            )

        missing = s.pictures.count(False)
        if missing:
            found.append(
                Finding(
                    BLOCK,
                    "alt-text",
                    f"{missing} picture(s) with no alt text and not marked decorative",
                    number,
                )
            )

        if number == 1:
            found += title_hierarchy(s.blocks, doc_title)

        visible = " ".join([s.title, *s.body_text])
        if not s.notes and not in_backup:
            no_notes.append(number)
        said.append((number, "\n".join([s.notes or "", s.title, *s.body_text])))
        found += text_gates(
            number,
            s.title,
            visible,
            visible,
            sum(len(_WORD.findall(t)) for t in s.body_text),
            in_backup,
            dense_words,
            title_words,
            jargon,
            "{words} words of body text (> {limit}); move the rest to the script",
        )

    found += duplicate_titles(titles)
    found += interrupt_invites(said)
    odd = {f: sorted(n) for f, n in fonts.items() if f.casefold() not in PORTABLE_FONTS}
    for font, numbers in odd.items():
        found.append(
            Finding(
                WARN,
                "font",
                f"{font!r} may be substituted in PowerPoint or Google Slides "
                f"(slides {numbers[:8]})",
            )
        )
    if no_notes:
        found.append(
            Finding(WARN, "no-notes", f"no script in the speaker notes on slides {no_notes}")
        )
    if unchecked:
        found.append(
            Finding(
                INFO,
                "contrast",
                f"{unchecked} text run(s) inherit their colour or sit on a picture, "
                "gradient, theme or grouped surface; not checked",
            )
        )
    found.append(
        Finding(
            INFO,
            "render",
            "overflow and overlap are invisible to this check; render and look at every slide",
        )
    )
    return sorted(found, key=lambda f: (RANK[f.severity], f.slide or 0))


# 2026-12, on a talk deck that passed every gate and two reviews with the presenter's name in the
# title placeholder and the talk's title set smaller beneath it.
_QUOTES = str.maketrans({"\u2018": "'", "\u2019": "'"})


def _words(text: str) -> list[str]:
    """Casefolded words; dashes, colons and other punctuation between them are not words."""
    found = _WORD.findall(text.translate(_QUOTES))
    return [w.casefold() for w in found if re.search(r"\w", w)]


def _piece(got: list[str], want: list[str]) -> bool:
    """True when GOT is a run of WANT's words in order."""
    n = len(got)
    return any(want[k : k + n] == got for k in range(len(want) - n + 1))


def _title_lines(words: list[list[str]], want: list[str]) -> set[int]:
    """The lines that read the deck's Title: each run of consecutive lines (blank lines skipped)
    whose words together are the whole Title, or a run of three or more of its words in order.
    So a short head over its subtitle ("Pharos" / "Calibrated triage for model outputs") counts
    whole, and so does an event name before the talk's; a two-word wordmark alone does not."""
    found: set[int] = set()
    for i in range(len(words)):
        run: list[str] = []
        held: list[int] = []
        for j in range(i, len(words)):
            if not words[j]:
                continue
            if not _piece(run + words[j], want):
                break
            run += words[j]
            held.append(j)
            if run == want or len(run) >= 3:
                found.update(held)
    return found


def title_hierarchy(
    blocks: list[tuple[bool, list[tuple[str, list[float]]]]], doc_title: str
) -> list[Finding]:
    """Slide 1 sets the talk's title larger than any other text on it.

    Judged line by line (paragraphs and line breaks). The title's lines are the runs of consecutive
    lines that read the deck's Title property, whole or three or more of its words in order; when
    the deck has no Title, or no line reads it, the title placeholder's lines. Any other line set
    larger than the largest title line blocks. Sizes are as shown (inherited from the layout or
    master, autofit applied); a size nothing sets, hidden shapes, dates, footers, slide numbers
    and lines with no words are not compared.
    """
    want = _words(doc_title)
    lines = [(ph, text, sizes) for ph, block in blocks for text, sizes in block]
    title = sorted(_title_lines([_words(t) for _, t, _ in lines], want)) if want else []
    named = bool(title)
    if not named:
        title = [i for i, (ph, text, _) in enumerate(lines) if ph and text.strip()]
    found: list[Finding] = []
    if not named:
        why = (
            "the deck has no Title property (File > Info)"
            if not want
            else f"no text on slide 1 reads the deck's Title ({doc_title[:40]!r})"
        )
        found.append(
            Finding(
                INFO,
                "title-hierarchy",
                f"{why}, so slide 1 was judged by its title placeholder; set the Title to the "
                "talk's title so its name and title can be told apart",
                1,
            )
        )
    elif not any(lines[i][0] for i in title):
        found.append(
            Finding(
                REVIEW,
                "title-hierarchy",
                "the talk's title sits outside the title placeholder, which the outline, screen "
                "readers and a PDF export read as the slide's heading",
                1,
            )
        )
    sized = [max(lines[i][2]) for i in title if lines[i][2]]
    if not sized:
        return found
    top = max(sized)
    head = " ".join(
        lines[next(i for i in title if lines[i][2] and max(lines[i][2]) == top)][1].split()
    )
    bigger = [
        (max(z), " ".join(t.split()), ph)
        for i, (ph, t, z) in enumerate(lines)
        if i not in title and z and max(z) > top and _words(t)
    ]
    if bigger:
        size, other, in_placeholder = max(bigger)
        hint = (
            "; or, if the deck's Title names something else (an event, a series), correct it"
            if in_placeholder
            else ""
        )
        found.append(
            Finding(
                BLOCK,
                "title-hierarchy",
                f"{other[:40]!r} at {size:g}pt is larger than the talk's title at {top:g}pt "
                f"({head[:40]!r}); set the title largest{hint}",
                1,
            )
        )
    return found


def text_gates(
    number: int,
    title: str,
    visible: str,
    figure_text: str,
    words: int,
    in_backup: bool,
    dense_words: int,
    title_words: int,
    jargon: tuple[str, ...],
    dense: str,
) -> list[Finding]:
    """The gates a slide's text alone can answer, shared by every deck format."""
    found: list[Finding] = []
    if "\u2014" in visible:
        found.append(Finding(BLOCK, "em-dash", "em-dash in slide text", number))
    if len(title.split()) > title_words:
        found.append(
            Finding(
                REVIEW, "long-title", f"{len(title.split())}-word title (> {title_words})", number
            )
        )
    if not in_backup:
        found += _jargon(visible, jargon, number)
    # The title slide carries dates, venues and author lists by design, and
    # backup slides hold the tables the talk left out.
    if in_backup or number == 1:
        return found
    figures = sorted({m.group(0) for m in _FIGURE.finditer(figure_text)})
    if figures:
        found.append(
            Finding(
                REVIEW,
                "figures",
                f"figures on a talk slide: {', '.join(figures[:6])}; "
                "keep only the ones this audience needs",
                number,
            )
        )
    if words > dense_words:
        found.append(Finding(REVIEW, "dense", dense.format(words=words, limit=dense_words), number))
    return found


# The first slide that may carry the contribution: the title is slide 1, the agenda slide 2.
CONTRIBUTION_LATEST = 5


def contribution_findings(marked: list[tuple[int, bool]]) -> list[Finding]:
    """The structure of "what we did and why you should care", never its wording.

    `marked` is (slide number, has notes) for each slide carrying `data-contribution`. The
    claim and the stakes are the author's to write and the reviewer's to read; this checks
    only that one marked slide exists, sits early, and has a script to say the stakes aloud.
    """
    if not marked:
        return [
            Finding(
                BLOCK,
                "contribution",
                "no slide carries data-contribution; mark the one slide, among the first few "
                "after the agenda, that says what we did and why this audience should care",
            )
        ]
    out: list[Finding] = []
    if len(marked) > 1:
        out.append(
            Finding(
                BLOCK,
                "contribution",
                f"data-contribution on slides {[n for n, _ in marked]}; one slide states it",
            )
        )
    number, has_notes = marked[0]
    if number > CONTRIBUTION_LATEST:
        out.append(
            Finding(
                BLOCK,
                "contribution",
                f"the contribution slide is slide {number}; move it to slide "
                f"{CONTRIBUTION_LATEST} or earlier (title, agenda, then the first content slides)",
                number,
            )
        )
    if not has_notes:
        out.append(
            Finding(
                BLOCK,
                "contribution",
                "no script on the contribution slide; the notes say the why-you-should-care "
                "line aloud",
                number,
            )
        )
    return out


# A topic word where the closing claim belongs; every headline is a claim, the conclusion's too.
_TOPIC_CONCLUSION = re.compile(
    r"^\s*(?:in\s+)?(?:summary|conclusions?|concluding\s+remarks|wrap[\s-]?up|recap"
    r"|(?:(?:key|main)\s+)?take-?aways?|take-?home(?:\s+messages?)?)"
    r"(?:\s*(?:and|&|/)\s*(?:conclusions?|future\s+(?:work|directions)|next\s+steps|outlook))?"
    r"\s*[.:!]?\s*$",
    re.I,
)


def conclusion_findings(
    marked: list[tuple[int, str]], last_main: int, divider: bool = True
) -> list[Finding]:
    """The place of the closing summary, never its wording.

    `marked` is (slide number, title) for each slide carrying `data-conclusion`, and
    `last_main` is the last slide before the backup (`divider` says whether a divider or
    `--backup-from` set it): the closing slide. The conclusion is the slide right before it.
    A title that only names the topic warns.
    """
    if not marked:
        return [
            Finding(
                BLOCK,
                "conclusion",
                "no slide carries data-conclusion; mark the short slide, right before the "
                "closing slide, that restates the main point, its key results and what is open",
            )
        ]
    out: list[Finding] = []
    if len(marked) > 1:
        out.append(
            Finding(
                BLOCK,
                "conclusion",
                f"data-conclusion on slides {[n for n, _ in marked]}; one slide sums up the talk",
            )
        )
    number, title = marked[0]
    if last_main < 2 or number == last_main:
        out.append(
            Finding(
                BLOCK,
                "conclusion",
                f"the conclusion slide is slide {number}, and the talk has no closing slide "
                "after it; end the talk on the conclusion, then a Thank you slide",
                number,
            )
        )
    elif number != last_main - 1:
        where = (
            "the last before the backup"
            if divider
            else "the last slide, since none is titled Backup or Appendix"
        )
        out.append(
            Finding(
                BLOCK,
                "conclusion",
                f"the conclusion slide is slide {number}; it goes right before the closing "
                f"slide (slide {last_main}, {where}), as slide {last_main - 1}",
                number,
            )
        )
    if _TOPIC_CONCLUSION.match(title):
        out.append(
            Finding(
                WARN,
                "conclusion",
                f"the conclusion slide is titled {title!r}; title it with the main point, "
                "restated in fresh words",
                number,
            )
        )
    return out


# Footnotes on more than this share of talk slides: most of them are probably padding.
FOOTNOTE_SHARE = 0.5


def dark_findings(
    grounds: list[tuple[int, str | None]], closing: int, allow_dark: bool
) -> list[Finding]:
    """A deck whose talk slides are mostly dark, naming them. A slide over a picture counts as
    a talk slide but never as dark, since its colour cannot be read."""
    if allow_dark:
        return []
    talk = [(n, c) for n, c in grounds if n != closing]
    dark = [n for n, c in talk if c is not None and luminance(c) < DARK_GROUND]
    if len(dark) * 2 <= len(talk):
        return []
    return [
        Finding(
            WARN,
            "dark-slides",
            f"{len(dark)} of {len(talk)} talk slides are dark, and dark slides wash out under a "
            f"lit room's lights: slides {dark}. Use a light ground (a dark title or closing "
            "slide is fine), or pass --allow-dark for a deck the presenter asked to be dark",
        )
    ]


def starter_tokens() -> list[list[str]]:
    """The starter's values for LOOK_TOKENS as [name, value] pairs, or [] when unreadable."""
    try:
        css = STARTER_CSS.read_text()
    except OSError:
        return []
    found = dict(re.findall(r"^\s*(--[a-z-]+):\s*(#[0-9a-fA-F]{6})\s*;", css, re.M))
    if not all(k in found for k in LOOK_TOKENS):
        return []
    return [[k, found[k].lower()] for k in LOOK_TOKENS]


def own_look_findings(look: dict) -> list[Finding]:
    """Review a deck that kept the starter's colours or has no real title illustration."""
    found = []
    if look["same"]:
        found.append(
            Finding(
                REVIEW,
                "own-look",
                "still the starter's colours; give this talk its own look (ground, type, colours, "
                "chrome) from its subject, see The look in SKILL.md",
            )
        )
    if look["placeholder"]:
        found.append(
            Finding(
                REVIEW, "own-look", "the title slide still shows the placeholder illustration", 1
            )
        )
    elif not look["art"]:
        found.append(
            Finding(
                REVIEW,
                "own-look",
                f"the title slide has no picture at {ART_MIN_SHARE:.0%} of the slide's height or "
                "more; a talk's title slide carries a real illustration of its subject",
                1,
            )
        )
    return found


def footnote_findings(with_footnote: list[int], talk_slides: int) -> list[Finding]:
    """A review when a footnote sits on most talk slides, since each must earn its place."""
    if talk_slides < 2 or len(with_footnote) <= talk_slides * FOOTNOTE_SHARE:
        return []
    return [
        Finding(
            REVIEW,
            "footnotes",
            f"footnotes on {len(with_footnote)} of {talk_slides} talk slides "
            f"{with_footnote}; keep one only where the room would miss it (a source behind "
            "a number, a term they need, a caveat), and move the rest to the script or backup",
        )
    ]


# Vertical balance, as shares of the band between the title block and the foot. Calibrated
# 2026-12 on the talks decks against the owner's eye: slides read top-heavy at whole-body gaps of
# 0.47 to 0.60, or 0.28 beside a column ending at 0.53, and balanced at 0.37 (column 0.40) and
# below. The body is cut into BALANCE_STRIPS columns of its own width, so a short column beside a
# tall one counts.
BALANCE_STRIPS = 4
# The whole body ends this far above the foot: an empty band across the slide.
TOP_HEAVY_BAND = 0.40
# Or the shortest column ends this far above it while the whole body leaves more than
# TOP_HEAVY_CORNER: an empty corner under a short column.
TOP_HEAVY_COLUMN = 0.45
TOP_HEAVY_CORNER = 0.25
# The gap below must also be this many times the gap above, or the body is centred, not high.
TOP_HEAVY_OVER_TOP = 2
# A body filling less than this share of the band, centred, could grow.
SPARSE_FILL = 0.5


def balance_gaps(m: dict) -> dict[str, float] | None:
    """Shares of the band: above the body, below it, below its shortest column, and filled.

    The fill is read against the band plus `lift`, the margin reveal.js's center option left
    above the section and so below it too: a centred body fills only part of the whole slide.
    """
    band = m["foot"] - m["title"]
    boxes = m["boxes"]
    if band <= 0 or not boxes:
        return None
    top = min(b[1] for b in boxes)
    bottom = max(b[3] for b in boxes)
    left = min(b[0] for b in boxes)
    width = (max(b[2] for b in boxes) - left) / BALANCE_STRIPS
    ends = []
    for k in range(BALANCE_STRIPS):
        a, z = left + k * width, left + (k + 1) * width
        # A box counts in a strip it covers a quarter of, so a border grazing it does not.
        ys = [b[3] for b in boxes if min(b[2], z) - max(b[0], a) > width / 4]
        if ys:
            ends.append(max(ys))
    return {
        "above": (top - m["title"]) / band,
        "below": (m["foot"] - bottom) / band,
        "column": (m["foot"] - min(ends, default=bottom)) / band,
        "fill": (bottom - top) / (band + m.get("lift", 0)),
    }


def balance_findings(
    measured: list[tuple[int, dict | None, bool]], last_main: int
) -> list[Finding]:
    """Top-heavy and sparse slides, from (slide number, _BALANCE reading, in backup) per slide.

    The title slide and the closing slide (`last_main`) are laid out on their own terms and a
    slide marked data-balance="top" sits high on purpose; none is judged. Backup slides, mostly
    reference tables, are reviewed together in one line, not blocked. A deck whose every read
    slide has an empty band (the foot at or above the title) is blocked, since the gate then
    judged nothing it should have.
    """
    found: list[Finding] = []
    backup: list[str] = []
    candidates = 0
    judged = 0
    for number, m, in_backup in measured:
        # No reading (None) means no visible title or nothing under it, as on a divider: there
        # is nothing to judge, so only a slide that was read counts toward the guard below.
        if m is None or number in (1, last_main) or m.get("balance") == "top":
            continue
        candidates += 1
        gaps = balance_gaps(m)
        if gaps is None:
            continue
        judged += 1
        above, below, column = gaps["above"], gaps["below"], gaps["column"]
        band = below > TOP_HEAVY_BAND
        corner = column > TOP_HEAVY_COLUMN and below > TOP_HEAVY_CORNER
        if (band or corner) and below > TOP_HEAVY_OVER_TOP * above:
            if in_backup:
                backup.append(f"{number} ({max(below, column):.0%})")
                continue
            where = (
                f"empty band below the content = {below:.0%} of the space under the title"
                if band
                else f"empty band below the shortest column = {column:.0%} of the space under "
                f"the title (below all content: {below:.0%})"
            )
            found.append(
                Finding(
                    BLOCK,
                    "top-heavy",
                    f"{where}, {above:.0%} above it; grow the figure or text, or centre the body "
                    'between the title and the foot; data-balance="top" on the <section> if it '
                    "sits high on purpose",
                    number,
                )
            )
        elif gaps["fill"] < SPARSE_FILL and not in_backup:
            found.append(
                Finding(
                    REVIEW,
                    "sparse",
                    f"the content fills {gaps['fill']:.0%} of the space under the title; "
                    "the figure or text could grow",
                    number,
                )
            )
    if candidates and not judged:
        found.append(
            Finding(
                BLOCK,
                "top-heavy",
                "no slide could be measured for balance (its foot sits at or above its title)",
            )
        )
    if backup:
        found.append(
            Finding(
                REVIEW,
                "top-heavy",
                f"backup slides whose content ends high (largest empty band under the title): "
                f"{', '.join(backup)}; fill or centre the ones you will show",
            )
        )
    return found


def duplicate_titles(titles: dict[str, list[int]]) -> list[Finding]:
    return [
        Finding(WARN, "duplicate-title", f"slides {numbers} share the title {title!r}")
        for title, numbers in titles.items()
        if len(numbers) > 1
    ]


# An invitation to interrupt, in the script or on a slide: an imperative at the start of a
# sentence or after a comma ("Stop me any time", "If it's unclear, interrupt me", "You can
# stop me"), a welcoming phrase ("feel free to interrupt"), or questions asked for mid-talk
# ("questions are welcome throughout"). Narration ("the pipeline can stop us at any point"),
# polls ("raise your hand if you've used it") and questions at the end ("Feel free to ask
# questions.") pass.
_WHEN = (
    r"(?:any\s*time|at any (?:point|moment|time)|whenever|as (?:we|you) go|along the way"
    r"|throughout(?:\s+the\s+talk)?(?!\s*\w)|during the talk|mid-?talk"
    r"|while I (?:talk|speak|present)|as they come up|right away)"
)
# Every quantifier in the lead-in is bounded, so a long run of commas cannot backtrack.
_LEAD = (
    r"(?:^|[,;])[^\w,;]{0,3}(?:(?:so|also|now|okay|ok|but|just)\b[,\s]{0,3}){0,3}"
    r"(?:(?:and\s+)?please\b[,\s]{0,3})?(?:do\s+|just\s+|you\s+(?:can|may)\s+(?:always\s+)?)?"
)
_ASK = r"ask(?:\s+(?:me|us|your|any|questions?|anything|away)){0,3}\s+"
_HESITATE = r"(?:feel free|(?:don['\u2019]t|do not) hesitate|you(?:['\u2019]re| are) welcome)"
_INTERRUPT_INVITE = re.compile(
    rf"{_LEAD}(?:"
    r"(?:stop|interrupt)\s+(?:me|us)\b(?!\s+from\b)"
    rf"|interrupt\b(?=\s*(?:[.!]|if\b|freely\b|{_WHEN}\s*(?:[.!]|$|you\b)))"
    rf"|(?:jump|chime)\s+in\b(?=\s*(?:[.!]|with\b|if\b|{_WHEN}))"
    rf"|(?:cut\s+in|hands?\s+up|speak\s+up|questions?)\s+{_WHEN}"
    rf"|let\s+me\s+know\s+{_WHEN}"
    rf"|(?:{_ASK}|raise\s+your\s+hands?\s+){_WHEN}"
    r"|shout\s+(?:out\s+)?(?:if\s+(?:anything|something)|whenever|any\s*time)\b"
    r")"
    r"|\b(?:don['\u2019]t|do not)\s+wait\s+(?:until|till|for)\s+the\s+end\b"
    rf"|\b{_HESITATE}\s+to\s+(?:interrupt|stop\s+(?:me|us)|jump\s+in|chime\s+in|cut\s+in)\b"
    rf"|\b{_HESITATE}\s+to\s+(?:{_ASK}|raise\s+your\s+hands?\s+|speak\s+up\s+){_WHEN}"
    rf"|\b(?:happy|glad)\s+to\s+(?:take|answer|field)\s+questions\b[^,;]{{0,20}}?\b{_WHEN}"
    rf"|\b(?:questions?\s+(?:are\s+|is\s+)?(?:welcome|encouraged)|(?:welcome|encourage)\s+(?:your\s+)?questions)"
    rf"\b[^,;]{{0,20}}?\b{_WHEN}"
    rf"|\b(?:let\s+me\s+know|if\s+you\s+have|bring|send\s+me)\b[^.;]{{0,30}}?\bquestions?\b"
    rf"[^.;]{{0,30}}?\b{_WHEN}",
    re.IGNORECASE,
)
_SENTENCE_END = re.compile(r"(?<=[.?!])\s+|\n+")


# A sentence that sends questions to the end is not an invitation to interrupt.
_AT_THE_END = re.compile(
    r"\b(?:after(?:wards?)?\s+(?:the|this|my)\s+(?:talk|session|presentation|slides?)"
    r"|at the end|afterwards?)\b",
    re.IGNORECASE,
)


_CLAUSE_END = re.compile(r"[,;:\u2013\u2014]|\s-\s")
# "After the talk, ask me any time": the whole sentence is about the end.
_OPENS_WITH_END = re.compile(rf"\W{{0,3}}(?:{_AT_THE_END.pattern})\s*,", re.IGNORECASE)
_PUNCT = re.compile(r"[\s,;:\u2013\u2014-]{0,4}")


def _sends_to_end(part: str, at: int) -> bool:
    """Whether the end is named right after `at` (past punctuation) or in the rest of its clause."""
    skip = _PUNCT.match(part, at)
    if _AT_THE_END.match(part, skip.end() if skip else at):
        return True
    stop = _CLAUSE_END.search(part, at)
    return bool(_AT_THE_END.search(part, at, stop.start() if stop else len(part)))


def _invites_interruption(text: str) -> bool:
    """An invitation counts unless the sentence opens with the end ("After the talk, ask me
    any time") or the invitation goes on to name it ("Ask me any time, after the talk")."""
    for part in (p.strip() for p in _SENTENCE_END.split(text)):
        # An opening "After the talk," covers the clause right after it, not later ones.
        covered = 0
        if opener := _OPENS_WITH_END.match(part):
            stop = _CLAUSE_END.search(part, opener.end())
            covered = stop.start() if stop else len(part)
        for match in _INTERRUPT_INVITE.finditer(part):
            if match.start() >= covered and not _sends_to_end(part, match.end()):
                return True
    return False


def interrupt_invites(notes: list[tuple[int, str]]) -> list[Finding]:
    """A script line or slide inviting the room to interrupt; questions come after the end."""
    hits = [number for number, text in notes if _invites_interruption(text or "")]
    if not hits:
        return []
    return [
        Finding(
            BLOCK,
            "interrupt-invite",
            f"slides {hits} invite interruptions in the script or on the slide "
            '("stop me any time"); '
            "cut the line: questions come after the closing slide",
        )
    ]


def _jargon(text: str, terms: tuple[str, ...], number: int) -> list[Finding]:
    hits = jargon_hits(text, terms)
    if not hits:
        return []
    return [
        Finding(
            REVIEW,
            "jargon",
            f"{', '.join(hits)} on a talk slide; use the plain word, the term in a muted footnote",
            number,
        )
    ]


def pdf_pages(path: pathlib.Path) -> list[str]:
    """Each page's text, in reading order, through poppler's pdftotext."""
    if not shutil.which("pdftotext"):
        raise OSError(doctor_lib.missing_message([("pdftotext", "poppler")], SETUP, one_line=True))
    out = subprocess.run(
        ["pdftotext", str(path), "-"], capture_output=True, text=True, check=True
    ).stdout
    pages = out.split("\f")
    if pages and not pages[-1].strip():
        pages.pop()
    return pages


def check_pdf(
    path: pathlib.Path,
    dense_words: int = 60,
    title_words: int = 14,
    jargon: tuple[str, ...] = (),
    backup_from: int | None = None,
) -> list[Finding]:
    """The gates a PDF's text can answer: a page's first line stands for its title."""
    try:
        pages = pdf_pages(path)
    except (OSError, subprocess.CalledProcessError) as exc:
        return [Finding(ERROR, "unreadable", f"{path}: {exc}")]
    if not pages:
        return [Finding(ERROR, "unreadable", f"{path}: no pages")]
    found: list[Finding] = []
    titles: dict[str, list[int]] = {}
    in_backup = False
    for number, page in enumerate(pages, 1):
        lines = [ln.strip() for ln in page.splitlines() if ln.strip()]
        lines = [ln for ln in lines if not _PAGE_COUNTER.match(ln)]
        title = lines[0] if lines else ""
        body = lines[1:]
        if title:
            titles.setdefault(title.casefold(), []).append(number)
        in_backup = (
            in_backup
            or is_backup_divider(title)
            or (backup_from is not None and number >= backup_from)
        )
        visible = " ".join(lines)
        found += text_gates(
            number,
            title,
            visible,
            " ".join(body),
            sum(len(_WORD.findall(t)) for t in body),
            in_backup,
            dense_words,
            title_words,
            jargon,
            "{words} words on the page (> {limit}), figure labels included; "
            "if they are prose, move it to the script or a figure",
        )
    found += duplicate_titles(titles)
    found.append(
        Finding(
            INFO,
            "pdf",
            "contrast, alt text, fonts and speaker notes live in the source; not checked from a "
            "PDF. A page's first line is read as its title",
        )
    )
    found.append(
        Finding(
            INFO,
            "render",
            "overflow and overlap are invisible to this check; render and look at every slide",
        )
    )
    return sorted(found, key=lambda f: (RANK[f.severity], f.slide or 0))


def verdict(found: list[Finding]) -> tuple[int, str]:
    errors = sum(f.severity == ERROR for f in found)
    blocks = sum(f.severity == BLOCK for f in found)
    if errors:
        return 1, f"UNREADABLE: {errors} error(s)."
    if blocks:
        return 2, f"NOT READY: {blocks} blocker(s)."
    reviews = sum(f.severity == REVIEW for f in found)
    return 0, f"READY to render: 0 blockers, {reviews} item(s) to review."


def script(path: pathlib.Path, wpm: int = 140) -> tuple[int, str]:
    """The speaker notes as a read-aloud script in Markdown, with a talk-time estimate."""
    if wpm <= 0:
        return 1, f"--wpm must be positive, not {wpm}"
    pairs: list[tuple[str, str]] = []
    try:
        if path.suffix.lower() in HTML:
            try:
                pairs = html_slides(path)
            except DeckError as exc:
                return 1, f"{path}: {exc}"
        else:
            pkg = Package(path)
            parts = pkg.slides()
            if not parts:
                return 1, f"{path}: no slides in sldIdLst"
            for number, part in enumerate(parts, 1):
                try:
                    s = Slide(pkg, part, number)
                except (KeyError, ET.ParseError) as exc:
                    return 1, f"{part}: {exc}"
                pairs.append((s.title, s.notes))
    except (zipfile.BadZipFile, KeyError, ET.ParseError, OSError, UnicodeDecodeError) as exc:
        return 1, f"{path}: {exc}"
    if not pairs:
        return 1, f"{path}: no slides"
    talk: list[str] = []
    backup: list[str] = []
    words = 0
    in_backup = False
    for number, (title, notes) in enumerate(pairs, 1):
        in_backup = in_backup or is_backup_divider(title)
        heading = f"## {number}. {title or '(untitled)'}"
        body = notes or "_No script on this slide._"
        (backup if in_backup else talk).append(f"{heading}\n\n{body}\n")
        if not in_backup:
            words += len(_WORD.findall(notes))
    minutes = words / wpm
    head = [
        f"# Script: {path.name}\n",
        f"{words} words on the talk slides, about {minutes:.1f} minutes at {wpm} words a minute.\n",
    ]
    tail = ["# Backup slides\n", *backup] if backup else []
    return 0, "\n".join(head + talk + tail)


# ------------------------------------------------------------------- html --

# A web deck is reveal.js HTML, checked and rendered in Chromium through Playwright,
# with axe-core for contrast and alt text. Pinned here so the commands in SKILL.md and
# the error messages agree.
PLAYWRIGHT = "playwright==1.63.0"
AXE = "axe-playwright-python==0.1.8"
# python-pptx writes the .pptx `pptx` exports; one command serves every subcommand.
PPTX = "python-pptx==1.0.2"
WITH_BROWSER = (
    f"uv run --no-project --quiet --with {PLAYWRIGHT} --with {AXE} --with pillow --with {PPTX}"
)
CANVAS = {"width": 1280, "height": 720}
SCREEN = {"width": 1920, "height": 1080}
PHONE = {"width": 390, "height": 844}
# A ground reads dark below this relative luminance: there black and white text contrast equally.
DARK_GROUND = 0.179
# A picture on slide 1 counts as the title illustration at this share of the slide's height or
# more; a QR code or a logo is smaller.
ART_MIN_SHARE = 0.25
# The starter's placeholder colours, read from the starter so a change there moves this check.
STARTER_CSS = pathlib.Path(__file__).resolve().parent.parent / "templates" / "web" / "deck.css"
LOOK_TOKENS = ("--paper", "--ink", "--ours", "--risk", "--fix", "--neutral")
# Room light added at 30% of projector white (references/look.md).
ROOM_LIGHT = 0.3
VISIONS = (None, "protanomaly", "deuteranomaly", "tritanomaly")
# WCAG 2.2 SC 1.4.11: a mark needs 3:1 against what is next to it, through a fill or an outline.
MARK_CONTRAST = 3.0
COLORSPACIOUS = "colorspacious==1.1.2"
WITH_PALETTE = f"uv run --no-project --quiet --with {COLORSPACIOUS} --with numpy"
# The narrowest phones still sold; content must fit here too.
SMALL_PHONE = {"width": 360, "height": 780}
# Below this many CSS pixels on a phone, body text is unreadable at arm's length.
PHONE_MIN_PX = 12
AXE_ALT = ["image-alt", "svg-img-alt", "role-img-alt", "input-image-alt", "object-alt"]
# axe's 7:1 rule reports only text that passes 4.5:1, so AAA runs both.
AXE_CONTRAST = {"AAA": ["color-contrast", "color-contrast-enhanced"], "AA": ["color-contrast"]}
# What AAA asks of text that axe's 4.5:1 rule failed, by the ratio that rule expected.
_AAA_NEED = {"3:1": "4.5:1", "4.5:1": "7:1"}

HTML = (".html", ".htm")

# The slides, as reveal.js orders and shows them, leaving out the wrapper of a vertical stack,
# which scroll view lists as a slide with a NaN horizontal index.
_SLIDES = (
    "window.__deckSlides = () => Reveal.getSlides().filter((s) => "
    "Number.isInteger(Reveal.getIndices(s).h))"
)
# Sections that are not where reveal.js expects slides: inside a slide's content, reveal.js
# turns the slide holding them into a vertical stack and shows each one as its own slide.
_NESTED = """() => [...document.querySelectorAll('.reveal .slides section')]
  .filter((s) => !s.parentElement.matches('.slides, .slides > section'))
  .map((s) => (s.textContent || '').trim().replace(/\\s+/g, ' ').slice(0, 40))"""
_COUNT = "__deckSlides().length"
# window.DECK_DATA ships beside the deck, so whatever it holds is published even when no slide
# shows it. A path is bound when a data-* attribute's value resolves in it, as the deck's lookup
# splits on dots, or names an ancestor of it. Values are read from the page as built and from its
# source (a deck drops a data-if block that is false, and the bindings in it). reveal.js's own
# attributes are not bindings. A value that throws when read counts as unbound.
_REVEAL_ATTRIBUTES = (
    "data-state",
    "data-transition",
    "data-transition-speed",
    "data-background",
    "data-background-color",
    "data-background-image",
    "data-background-video",
    "data-background-iframe",
    "data-background-gradient",
    "data-auto-animate",
    "data-auto-animate-id",
    "data-auto-animate-easing",
    "data-id",
    "data-chapter",
    "data-visibility",
    "data-notes",
    "data-markdown",
    "data-fragment-index",
    "data-autoslide",
)
_UNBOUND = r"""([source, skip]) => {
  const data = window.DECK_DATA;
  if (!data || typeof data !== 'object') return [];
  const read = (node, k) => { try { return node[k]; } catch (e) { return undefined; } };
  const has = (node, k) => node !== null && typeof node === 'object'
    && Object.prototype.hasOwnProperty.call(node, k);
  const resolves = (path) => {
    let node = data;
    for (const k of path.split('.')) { if (!has(node, k)) return false; node = read(node, k); }
    return true;
  };
  const bound = new Set();
  const live = [...document.querySelectorAll('*')].flatMap((el) => [...el.attributes]
    .filter((a) => a.name.startsWith('data-') && !skip.includes(a.name)).map((a) => a.value));
  for (const raw of [...live, ...source]) {
    const v = raw.trim();
    if (v && resolves(v)) bound.add(v);
  }
  const out = [];
  const walk = (node, path) => {
    if (bound.has(path)) return;
    const below = [...bound].some((b) => b.startsWith(path + '.'));
    if (!below || node === null || typeof node !== 'object') { out.push(path); return; }
    let keys;
    try { keys = Object.keys(node); } catch (e) { out.push(path); return; }
    for (const k of keys) walk(read(node, k), `${path}.${k}`);
  };
  for (const k of Object.keys(data)) walk(read(data, k), k);
  return out;
}"""

_STILL = "*, *::before, *::after { transition: none !important; animation: none !important; }"
# Scroll view shows fragments by scroll position and hides them again on the next scroll,
# so the phone pass shows every one outright.
_ALL_FRAGMENTS = (
    _STILL + " .reveal .fragment { opacity: 1 !important; visibility: inherit !important; }"
)
# A note's text with its line breaks: innerText needs a laid-out element, so the note's HTML
# is placed off-screen for the read.
_NOTE_TEXT = """const noteText = (s) => {
  const scratch = document.createElement('div');
  scratch.style.cssText = 'position:absolute;left:-99999px;top:0;width:800px';
  scratch.innerHTML = Reveal.getSlideNotes(s) || '';
  document.body.appendChild(scratch);
  const text = scratch.innerText.trim();
  scratch.remove();
  return text;
};"""

# Every slide's title and notes, for script.
_NOTES = (
    "() => { "
    + _NOTE_TEXT
    + """
  return __deckSlides().map((s) => {
    const h = [...s.querySelectorAll('h1, h2, h3')].find((el) => !el.closest('aside.notes'));
    return [h ? h.innerText.replace(/\\s+/g, ' ').trim() : '', noteText(s)];
  });
}"""
)

_SCROLL_TO = """(i) => {
  const s = __deckSlides()[i];
  (s.closest('.scroll-page') || s).scrollIntoView({block: 'start', behavior: 'instant'});
}"""

# The slide canvas on screen (config size times scale), not the section, whose box follows its
# content in a stock deck; and screen-reader-only text: the element or an ancestor is a box of 1px
# or less that hides or clips what it holds. A clip on a full-size box is a shape, not hiding.
_FRAME = """const slideFrame = (s) => {
  const config = Reveal.getConfig(), scale = Reveal.getScale();
  const w = config.width * scale, h = config.height * scale;
  if (Reveal.isScrollView()) {
    const page = (s.closest('.scroll-page-content') || s).getBoundingClientRect();
    return {left: page.left + (page.width - w) / 2, top: page.top + (page.height - h) / 2, w, h};
  }
  const slides = document.querySelector('.reveal .slides').getBoundingClientRect();
  return {left: slides.left, top: slides.top, w, h};
};
const srOnly = (el, s) => {
  for (let a = el; a && a !== s; a = a.parentElement) {
    const st = getComputedStyle(a), r = a.getBoundingClientRect();
    const clips = st.overflow !== 'visible' || (st.clip && st.clip !== 'auto')
      || st.clipPath !== 'none';
    if (r.width <= 1 && r.height <= 1 && clips) return true;
  }
  return false;
};"""

# Show slide i with every fragment, then read it. A spill is an element drawn past the frame,
# clipped or not; only content inside a container that scrolls sideways is exempt, and those
# containers are counted as pans.
_READ_SLIDE = (
    "(i) => { "
    + _NOTE_TEXT
    + _FRAME
    + """
  const s = __deckSlides()[i];
  const at = Reveal.getIndices(s);
  Reveal.slide(at.h, at.v);
  while (Reveal.nextFragment()) {}
  // Scroll view reveals fragments by scroll position, not by nextFragment.
  for (const f of s.querySelectorAll('.fragment')) f.classList.add('visible');
  const inNotes = (el) => el.closest('aside.notes');
  const heading = [...s.querySelectorAll('h1, h2, h3')].find((h) => !inNotes(h));
  const {left, top, w, h} = slideFrame(s);
  const pans = (el) => {
    for (let a = el.parentElement; a && a !== s; a = a.parentElement) {
      if (['auto', 'scroll'].includes(getComputedStyle(a).overflowX)) return true;
    }
    return false;
  };
  const hidden = (el) => srOnly(el, s);
  const out = [];
  for (const el of s.querySelectorAll('*')) {
    if (inNotes(el) || pans(el) || hidden(el)) continue;
    const r = el.getBoundingClientRect();
    if (!r.width || !r.height) continue;
    const st = getComputedStyle(el);
    if (st.visibility !== 'visible' || st.display === 'none' || st.opacity === '0') continue;
    if (r.right > left + w + 2 || r.bottom > top + h + 2 || r.left < left - 2
        || r.top < top - 2) out.push(el);
  }
  const spill = out.filter((el) => !out.some((o) => o !== el && el.contains(o)))
    .map((el) => (el.textContent || el.tagName).trim().replace(/\\s+/g, ' ').slice(0, 40));
  const panned = [...s.querySelectorAll('*')].filter((el) =>
    ['auto', 'scroll'].includes(getComputedStyle(el).overflowX)
    && el.scrollWidth > el.clientWidth + 1).length;
  return {
    title: heading ? heading.innerText.trim() : '',
    text: s.innerText,
    notes: noteText(s),
    contribution: s.hasAttribute('data-contribution'),
    conclusion: s.hasAttribute('data-conclusion'),
    footnote: [...s.querySelectorAll('.footnote')].some((el) => !inNotes(el)),
    spill,
    panned,
  };
}"""
)

# Where slide i's content sits between its title and its foot, read after _READ_SLIDE showed it
# with every fragment, in canvas pixels. The title block is the first visible heading and what
# precedes it at its level (a kicker). The foot is the top of a .footnote or .back link that is
# pinned or laid out at the bottom, else the canvas bottom less the section's bottom padding and
# any margin reveal.js's center option put above the section. The body is what paints below the
# title: text, a picture, an SVG or canvas, a box with a fill, border or shadow; a wrapper that
# only lays out paints nothing, so it cannot stretch the body. Null when the slide has no visible
# title or nothing below it.
_BALANCE = (
    "(i) => { "
    + _FRAME
    + """
  const s = __deckSlides()[i];
  const inNotes = (el) => el.closest('aside.notes');
  const shows = (el) => el.checkVisibility({opacityProperty: true, visibilityProperty: true});
  const heading = [...s.querySelectorAll('h1, h2, h3')].find((h) => !inNotes(h) && shows(h));
  if (!heading) return null;
  const frame = slideFrame(s), scale = Reveal.getScale();
  const titleBlock = [heading];
  for (let e = heading.previousElementSibling; e; e = e.previousElementSibling) titleBlock.push(e);
  const T = Math.max(...titleBlock.filter(shows).map((el) => el.getBoundingClientRect().bottom));
  const pad = parseFloat(getComputedStyle(s).paddingBottom) || 0;
  // reveal.js's center option moves the section down; the same margin is left below it.
  const lift = Math.max(0, s.getBoundingClientRect().top - frame.top);
  const bottom = frame.top + frame.h - pad * scale - lift;
  // A footnote or back link, pinned or laid out in the flow at the bottom, is never body content;
  // it is the foot only when body content sits above it (one pinned near the title is not).
  const feet = [...s.querySelectorAll('.footnote, .back')].filter((el) => !inNotes(el)
    && shows(el) && (['absolute', 'fixed'].includes(getComputedStyle(el).position)
      || el.getBoundingClientRect().bottom >= bottom - 2));
  const skip = (el) => inNotes(el) || titleBlock.some((t) => t.contains(el))
    || feet.some((p) => p.contains(el)) || srOnly(el, s);
  const clear = (c) => !c || c === 'transparent' || /rgba\\(.*,\\s*0\\)$/.test(c);
  const media = ['IMG', 'SVG', 'CANVAS', 'VIDEO', 'IFRAME', 'OBJECT', 'EMBED', 'PICTURE'];
  const paints = (el, st) => media.includes(el.tagName.toUpperCase())
    || !clear(st.backgroundColor) || st.backgroundImage !== 'none' || st.boxShadow !== 'none'
    || ['Top', 'Right', 'Bottom', 'Left'].some((side) =>
      parseFloat(st[`border${side}Width`]) > 0 && st[`border${side}Style`] !== 'none'
      && !clear(st[`border${side}Color`]));
  const rects = [];
  const range = document.createRange();
  for (const el of s.querySelectorAll('*')) {
    // An SVG is one picture; its parts are inside its own box.
    if (el.parentElement && el.parentElement.closest('svg')) continue;
    if (skip(el) || !shows(el)) continue;
    const st = getComputedStyle(el);
    const r = el.getBoundingClientRect();
    // A box behind the whole slide is a ground, not content.
    if (r.width >= frame.w * 0.9 && r.height >= frame.h * 0.9) continue;
    if (paints(el, st)) rects.push(r);
    else {
      for (const n of el.childNodes) {
        if (n.nodeType !== 3 || !n.textContent.trim()) continue;
        range.selectNodeContents(n);
        rects.push(range.getBoundingClientRect());
      }
    }
  }
  const inBand = rects.filter((r) => r.width > 1 && r.height > 1 && r.bottom > T + 1
    && r.top < bottom - 1 && r.right > frame.left && r.left < frame.left + frame.w);
  const pinned = feet.filter((el) => {
    const top = el.getBoundingClientRect().top;
    return inBand.some((r) => r.top < top - 1);
  });
  const tops = pinned.map((el) => el.getBoundingClientRect().top);
  const F = tops.length ? Math.min(...tops) : bottom;
  const below = inBand.filter((r) => r.top < F - 1);
  if (!below.length) return null;
  const y = (v) => (Math.min(F, Math.max(T, v)) - frame.top) / scale;
  const x = (v) => (Math.min(frame.left + frame.w, Math.max(frame.left, v)) - frame.left) / scale;
  return {title: (T - frame.top) / scale, foot: (F - frame.top) / scale,
          lift: tops.length ? 0 : lift / scale, balance: s.getAttribute('data-balance'),
          boxes: below.map((r) => [x(r.left), y(r.top), x(r.right), y(r.bottom)])};
}"""
)

# reveal.js paints slide backgrounds on a layer beside the slides, which axe reads as an
# element overlapping the text and gives up on. For the run the layer is hidden and its
# colour is painted on .slides, under the section. Over an image, a gradient or a video (on
# the layer or the section) the contrast rules are skipped and the slide's text is counted as
# unchecked.
# reveal.js puts an image or gradient on a child of the background element, and a video or
# iframe inside it, so the whole subtree is searched.
_SLIDE_PICTURE = """const pictureBehind = (s, painted) => {
  const media = ['VIDEO', 'IFRAME', 'IMG'];
  return getComputedStyle(s).backgroundImage !== 'none' || (!!painted
    && [painted, ...painted.querySelectorAll('*')].some((el) =>
      getComputedStyle(el).backgroundImage !== 'none' || media.includes(el.tagName)));
};"""
_AXE_SLIDE = (
    "async ([i, rules]) => { "
    + _SLIDE_PICTURE
    + """
  const s = __deckSlides()[i];
  const layer = document.querySelector('.reveal .backgrounds');
  const painted = Reveal.getSlideBackground(s);
  const paint = painted ? getComputedStyle(painted) : null;
  const own = getComputedStyle(s);
  const picture = pictureBehind(s, painted);
  const run = picture ? rules.filter((r) => !r.startsWith('color-contrast')) : rules;
  const clear = (c) => !c || c === 'transparent' || /rgba\\(.*,\\s*0\\)$/.test(c);
  // The layer's colour goes on .slides, under the section, so a section with its own
  // background (opaque or see-through) is blended over the colour that is really behind it.
  const under = document.querySelector('.reveal .slides');
  const before = under.style.backgroundColor;
  if (paint && !picture && !clear(paint.backgroundColor)) {
    under.style.backgroundColor = paint.backgroundColor;
  }
  if (layer && !picture) layer.style.display = 'none';
  try {
    const r = await axe.run(s, {runOnly: {type: 'rule', values: run},
                                 resultTypes: ['violations', 'incomplete']});
    const nodes = (list) => list.flatMap((v) => v.nodes.map((n) => ({
      rule: v.id,
      target: String(n.target[0] || ''),
      data: (n.any[0] || n.all[0] || n.none[0] || {}).data || null,
    })));
    const text = picture ? [...s.querySelectorAll('*')].filter((el) => !el.closest('aside')
      && [...el.childNodes].some((c) => c.nodeType === 3 && c.textContent.trim())).length : 0;
    return {violations: nodes(r.violations),
            unchecked: text + nodes(r.incomplete)
              .filter((n) => n.rule.startsWith('color-contrast')).length};
  } finally {
    under.style.backgroundColor = before;
    if (layer) layer.style.display = '';
  }
}"""
)

# The colour behind a slide, composited bottom to top: page, reveal.js's layers, the slide's own
# background layer and section, then any child drawn over nearly all of the slide. Alpha is honoured
# and a gradient as its stops averaged by opacity. None when an image or video is in the stack.
_SLIDE_GROUND = """(i) => {
  const s = __deckSlides()[i];
  const painted = Reveal.getSlideBackground(s);
  const inner = painted ? [...painted.querySelectorAll('*')] : [];
  if (inner.some((el) => ['VIDEO', 'IFRAME', 'IMG'].includes(el.tagName))) return null;
  const ctx = document.createElement('canvas').getContext('2d', {willReadFrequently: true});
  const read = (css) => {
    ctx.clearRect(0, 0, 1, 1);
    ctx.fillStyle = '#000000';
    ctx.fillStyle = css;
    ctx.fillRect(0, 0, 1, 1);
    return [...ctx.getImageData(0, 0, 1, 1).data];
  };
  const blend = (under, [r, g, b, a]) => {
    const k = a / 255;
    return [r, g, b].map((v, n) => v * k + under[n] * (1 - k));
  };
  const layer = (el) => {
    if (['IMG', 'VIDEO', 'CANVAS', 'IFRAME', 'SVG'].includes(el.tagName.toUpperCase())) return null;
    const st = getComputedStyle(el);
    const image = st.backgroundImage;
    if (image.includes('url(')) return null;
    if (image === 'none') return [read(st.backgroundColor)];
    const stops = image.match(/(?:rgba?|color|oklab|oklch|hsla?)\\([^)]*\\)/g) || [];
    if (!stops.length) return null;
    const colours = stops.map(read);
    // Each stop's colour counts by its opacity, so a transparent stop adds no colour.
    const opacity = colours.reduce((sum, c) => sum + c[3], 0);
    const mean = [0, 1, 2].map((n) =>
      opacity ? colours.reduce((sum, c) => sum + c[n] * c[3], 0) / opacity : 0);
    return [read(st.backgroundColor), [...mean, opacity / colours.length]];
  };
  const frame = document.querySelector('.reveal .slides').getBoundingClientRect();
  const covers = (el) => {
    const r = el.getBoundingClientRect();
    return r.width >= frame.width * 0.9 && r.height >= frame.height * 0.9;
  };
  const stack = [document.documentElement, document.body,
    document.querySelector('.reveal-viewport'), document.querySelector('.reveal'),
    document.querySelector('.reveal .backgrounds'), painted, ...inner, s,
    ...[...s.querySelectorAll('*')].filter((el) => !el.closest('aside.notes') && covers(el))];
  let colour = [255, 255, 255];
  for (const el of new Set(stack.filter(Boolean))) {
    const parts = layer(el);
    if (parts === null) return null;
    for (const part of parts) colour = blend(colour, part);
  }
  return colour.map((v) => Math.round(v).toString(16).padStart(2, '0')).join('');
}"""
# Whether slide 1 still wears the starter's placeholder art or has any picture large enough to be
# its illustration, and whether the page's colour tokens are still the starter's.
_OWN_LOOK = """([tokens, share]) => {
  const root = getComputedStyle(document.documentElement);
  const same = tokens.length > 0
    && tokens.every(([k, v]) => root.getPropertyValue(k).trim().toLowerCase() === v);
  const s = __deckSlides()[0];
  const config = Reveal.getConfig();
  const tall = typeof config.height === 'number' ? config.height * Reveal.getScale() : innerHeight;
  const floor = tall * share;
  const big = (el) => {
    const r = el.getBoundingClientRect();
    return r.width >= floor && r.height >= floor;
  };
  const inSlide = [...s.querySelectorAll('*')].filter((el) => !el.closest('aside.notes'));
  const pics = inSlide.filter(
    (el) => ['IMG', 'SVG', 'CANVAS', 'VIDEO'].includes(el.tagName.toUpperCase()));
  const placeholder = pics.some((el) => el.closest('[data-placeholder]'));
  const hasImage = (el) => getComputedStyle(el).backgroundImage.includes('url(');
  const painted = Reveal.getSlideBackground(s);
  const behind = hasImage(s) || (!!painted && [painted, ...painted.querySelectorAll('*')]
    .some((el) => hasImage(el) || ['VIDEO', 'IFRAME', 'IMG'].includes(el.tagName)));
  const art = behind || pics.some((el) => !el.closest('[data-placeholder]') && big(el))
    || inSlide.some((el) => hasImage(el) && big(el));
  return {same, placeholder, art};
}"""
# Animations on slide i still running a quarter second after it opens, with reduced motion
# requested. A loop driven by requestAnimationFrame or a timer is invisible to this.
_MOVING = """async (i) => {
  const s = __deckSlides()[i];
  const at = Reveal.getIndices(s);
  Reveal.slide(at.h, at.v);
  Reveal.nextFragment();
  await new Promise((r) => setTimeout(r, 250));
  return s.getAnimations({subtree: true}).filter((a) => a.playState === 'running').length;
}"""

# The smallest text on slide i, in screen pixels: reveal.js scales the slide, and an SVG's
# viewBox scales its text again, which getScreenCTM includes. Divided by `per`: the
# screen-to-canvas ratio on the desktop pass, the layout-to-phone width ratio on the phone.
_SMALLEST_TEXT = """([i, per]) => {
  const s = __deckSlides()[i];
  const scale = s.getBoundingClientRect().width / (s.offsetWidth || 1);
  let px = Infinity, sample = '';
  for (const el of s.querySelectorAll('*')) {
    if (el.closest('aside.notes') || el.closest('.slide-number')) continue;
    const own = [...el.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim());
    if (!own || !el.getClientRects().length) continue;
    const st = getComputedStyle(el);
    if (st.visibility !== 'visible' || st.opacity === '0') continue;
    const ctm = el instanceof SVGElement && el.getScreenCTM && el.getScreenCTM();
    const size = parseFloat(st.fontSize) * (ctm ? Math.hypot(ctm.c, ctm.d) : scale) / per;
    if (size < px) { px = size; sample = el.textContent.trim().slice(0, 40); }
  }
  return {px, sample};
}"""

# What the reader sees is the visual viewport: innerWidth grows to the content width on a
# phone, and a page with no viewport tag is zoomed out to fit, so neither scrolls sideways.
# A deck that wraps each slide's body in .slide-body may resize it after its fonts load, then
# marks the page html[data-layout="fit"]; geometry is read after that mark, or after FIT_WAIT_MS.
_FITS_LATER = "!!document.querySelector('.slide-body')"
_FITTED = "document.documentElement.dataset.layout === 'fit'"
FIT_WAIT_MS = 5000
# How long reveal.js gets to start.
READY_WAIT_MS = 15000
_SIDEWAYS = "document.documentElement.scrollWidth > visualViewport.width + 1"
_VIEWPORT_META = "!!document.querySelector('meta[name=viewport]')"
# Chromium logs this for every failed load, which the asset gate already reports by URL.
_LOAD_FAILED = "Failed to load resource"


def _first_line(exc: BaseException) -> str:
    lines = str(exc).splitlines()
    return lines[0] if lines else type(exc).__name__


class DeckError(Exception):
    """A page that never started reveal.js, with what its console said."""


def _playwright():
    try:
        from playwright.sync_api import sync_playwright  # ty: ignore[import-not-found]
    except ImportError:
        sys.exit(f"a web deck needs Playwright: run this command through `{WITH_BROWSER}`")
    return sync_playwright


def _axe_source() -> str:
    from importlib import resources

    try:
        return (resources.files("axe_playwright_python") / "axe.min.js").read_text()
    except ModuleNotFoundError:
        sys.exit(f"a web deck needs axe-core: run this command through `{WITH_BROWSER}`")


def _launch(pw):
    try:
        return pw.chromium.launch()
    except Exception as exc:  # playwright raises its own Error type, not importable here
        sys.exit(
            f"Chromium did not start ({_first_line(exc)}). Install it once with "
            f"`uv run --no-project --with {PLAYWRIGHT} playwright install chromium`"
        )


class _Watch:
    """What a page asked the network and the console for while it loaded and ran."""

    def __init__(self, page) -> None:
        self.errors: list[str] = []
        self.missing: list[str] = []
        self.hosts: set[str] = set()
        self.local: set[str] = set()
        page.on("console", self._console)
        page.on("pageerror", lambda e: self.errors.append(str(e)))
        page.on("requestfailed", self._failed)
        page.on("response", lambda r: r.status >= 400 and self.missing.append(r.url))
        page.on("request", self._request)

    def _console(self, message) -> None:
        if message.type == "error" and not message.text.startswith(_LOAD_FAILED):
            self.errors.append(message.text)

    def _failed(self, request) -> None:
        # reveal.js drops an iframe or video src when it leaves the slide; that is no miss.
        if "ERR_ABORTED" not in (request.failure or ""):
            self.missing.append(request.url)

    def _request(self, request) -> None:
        if request.url.startswith(("http:", "https:")):
            self.hosts.add(request.url.split("/")[2])
        elif request.url.startswith("file:"):
            self.local.add(request.url)


def _untracked(deck: pathlib.Path, urls: set[str]) -> list[str]:
    """Files the deck loaded from inside its git work tree that git does not track, as paths
    relative to the deck. One git call; a deck outside a work tree has nothing to report."""
    root = subprocess.run(
        ["git", "-C", str(deck.resolve().parent), "rev-parse", "--show-toplevel"],
        capture_output=True,
        text=True,
    )
    if root.returncode != 0:
        return []
    top = pathlib.Path(root.stdout.strip()).resolve()
    files = set()
    for url in urls:
        local = pathlib.Path(urllib.request.url2pathname(urllib.parse.urlsplit(url).path)).resolve()
        if local.is_file() and local.is_relative_to(top):
            files.add(local.relative_to(top).as_posix())
    if not files:
        return []
    tracked = subprocess.run(
        ["git", "-C", str(top), "ls-files", "-z", "--", *sorted(files)],
        capture_output=True,
        text=True,
    )
    if tracked.returncode != 0:
        return []
    known = set(filter(None, tracked.stdout.split("\0")))
    base = deck.resolve().parent
    return [os.path.relpath(top / f, base) for f in sorted(files - known)]


def _open(
    browser,
    deck: pathlib.Path,
    viewport: dict,
    query: str = "",
    during: str = "",
    seen: bool = False,
    init: str = "",
    **context,
):
    """A page with the deck loaded and reveal.js ready, or DeckError saying why not.

    `seen` marks a later pass on a deck that already started once, so a failure there is
    reported as that pass failing rather than as a page that is not a deck.
    """
    page = browser.new_context(viewport=viewport, bypass_csp=True, **context).new_page()
    watch = _Watch(page)
    if init:
        page.add_init_script(init)
    try:
        page.goto(deck.resolve().as_uri() + query)
        ready = "window.Reveal && Reveal.isReady && Reveal.isReady()"
        page.wait_for_function(ready, timeout=READY_WAIT_MS)
    except Exception as exc:
        if seen:
            # Files that failed on the desktop too did not stop it there; only errors explain.
            said = "; ".join(dict.fromkeys(watch.errors))[:300] or _first_line(exc)
            raise DeckError(f"the deck started on the desktop but not{during} ({said})") from exc
        said = [*dict.fromkeys(watch.errors), *(f"failed to load {u}" for u in watch.missing)]
        if said:
            raise DeckError(
                f"reveal.js never became ready{during}: {'; '.join(said)[:300]}"
            ) from exc
        raise DeckError(
            f"not a reveal.js deck: window.Reveal never became ready{during} "
            f"(a deck that imports reveal.js as a module must set window.Reveal; "
            f"{_first_line(exc)})"
        ) from exc
    page.evaluate(_SLIDES)
    if page.evaluate(_FITS_LATER):
        try:
            page.wait_for_function(_FITTED, timeout=FIT_WAIT_MS)
        except Exception as exc:  # a deck that never marks its fit is read as it stands
            if type(exc).__name__ != "TimeoutError":
                raise
    return page, watch


class _DataAttributes(HTMLParser):
    """data-* values outside reveal.js's own attributes and outside a slide hidden with
    data-visibility="hidden", which reveal.js removes from the page."""

    def __init__(self) -> None:
        super().__init__()
        self.values: list[str] = []
        self.sections = 0
        self.hidden_at: int | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "section":
            self.sections += 1
            if self.hidden_at is None and dict(attrs).get("data-visibility") == "hidden":
                self.hidden_at = self.sections
        if self.hidden_at is None:
            self.values += [
                v for k, v in attrs if k.startswith("data-") and k not in _REVEAL_ATTRIBUTES and v
            ]

    def handle_endtag(self, tag: str) -> None:
        if tag == "section":
            if self.hidden_at == self.sections:
                self.hidden_at = None
            self.sections -= 1


def _data_attributes(path: pathlib.Path) -> list[str]:
    """Every data-* value in the deck's source, before its script adds or drops anything."""
    parser = _DataAttributes()
    parser.feed(path.read_text(encoding="utf-8", errors="replace"))
    return parser.values


def check_html(
    path: pathlib.Path,
    level: str = "AAA",
    min_pt: float = 14,
    dense_words: int = 60,
    title_words: int = 14,
    jargon: tuple[str, ...] = (),
    backup_from: int | None = None,
    allow_dark: bool = False,
) -> list[Finding]:
    """Gate a reveal.js deck in Chromium: text, accessibility, assets, motion and phone fit."""
    if not path.is_file():
        return [Finding(ERROR, "unreadable", f"{path}: no such file")]
    with _playwright()() as pw:
        browser = _launch(pw)
        try:
            found = _check_in(
                browser,
                path,
                level,
                min_pt,
                dense_words,
                title_words,
                jargon,
                backup_from,
                allow_dark,
            )
        except DeckError as exc:
            return [Finding(ERROR, "unreadable", f"{path}: {exc}")]
        except Exception as exc:  # a Playwright error mid-check, not a verdict on the deck
            return [Finding(ERROR, "unreadable", f"{path}: the browser failed: {exc}")]
        finally:
            browser.close()
    found.append(
        Finding(
            INFO,
            "render",
            "a figure that reads wrong is invisible to this check; render and look at every slide",
        )
    )
    return sorted(found, key=lambda f: (RANK[f.severity], f.slide or 0))


def _check_in(
    browser,
    path: pathlib.Path,
    level: str,
    min_pt: float,
    dense_words: int,
    title_words: int,
    jargon: tuple[str, ...],
    backup_from: int | None,
    allow_dark: bool = False,
) -> list[Finding]:
    rules = [*AXE_CONTRAST[level], *AXE_ALT]
    found: list[Finding] = []
    page, watch = _open(browser, path, CANVAS)
    page.add_style_tag(content=_STILL)
    page.add_script_tag(content=_axe_source())
    count = page.evaluate(_COUNT)
    if not count:
        return [Finding(ERROR, "unreadable", f"{path}: no slides")]
    nested = page.evaluate(_NESTED)
    if nested:
        found.append(
            Finding(
                WARN,
                "nested-section",
                f"{len(nested)} <section> inside slide content, which reveal.js shows as "
                f"slides of their own in a vertical stack: {', '.join(map(repr, nested[:3]))}; "
                "use a <div>",
            )
        )
    unbound = page.evaluate(_UNBOUND, [_data_attributes(path), list(_REVEAL_ATTRIBUTES)])
    if unbound:
        more = f" and {len(unbound) - 6} more" if len(unbound) > 6 else ""
        found.append(
            Finding(
                WARN,
                "unbound-data",
                f"in the deck's data but bound on no slide: {', '.join(unbound[:6])}{more}; "
                "the data file is published with the deck, so cut what no slide shows",
            )
        )
    # Text sizes are judged on the slide's own canvas, the way a pptx point size is judged
    # on a 13.33-inch slide: the threshold scales with the deck's configured width.
    scale = page.evaluate("Reveal.getScale()")
    size = page.evaluate("[Reveal.getConfig().width, Reveal.getConfig().height]")
    canvas = f"{size[0]}x{size[1]}" if all(isinstance(v, int | float) for v in size) else "slide"
    wide = size[0] if isinstance(size[0], int | float) else CANVAS["width"]
    min_px = min_pt * 96 / 72 * wide / CANVAS["width"]
    titles: dict[str, list[int]] = {}
    no_notes: list[int] = []
    said: list[tuple[int, str]] = []
    contribution: list[tuple[int, bool]] = []
    conclusion: list[tuple[int, str]] = []
    footnoted: list[int] = []
    grounds: list[tuple[int, str | None]] = []
    look: dict = {}
    last_main = 0
    unchecked = 0
    balance: list[tuple[int, dict | None, bool]] = []
    in_backup = False
    for i in range(count):
        number = i + 1
        slide = page.evaluate(_READ_SLIDE, i)
        if slide["contribution"]:
            contribution.append((number, bool(slide["notes"])))
        if slide["conclusion"]:
            conclusion.append((number, slide["title"]))
        title = slide["title"]
        if title:
            titles.setdefault(title.casefold(), []).append(number)
        else:
            found.append(
                Finding(
                    BLOCK, "no-title", "no h1, h2 or h3; the outline sees an untitled slide", number
                )
            )
        in_backup = (
            in_backup
            or is_backup_divider(title)
            or (backup_from is not None and number >= backup_from)
        )
        lines = [ln.strip() for ln in slide["text"].splitlines() if ln.strip()]
        body = [ln for ln in lines if ln != title]
        visible = " ".join(lines)
        if not slide["notes"] and not in_backup:
            no_notes.append(number)
        said.append((number, f"{slide['notes'] or ''}\n{slide['text']}"))
        if not in_backup:
            last_main = number
            if slide["footnote"] and number > 1:
                footnoted.append(number)
            if number > 1:
                grounds.append((number, page.evaluate(_SLIDE_GROUND, i)))
        if number == 1:
            look = page.evaluate(_OWN_LOOK, [starter_tokens(), ART_MIN_SHARE])
        balance.append((number, page.evaluate(_BALANCE, i), in_backup))
        found += text_gates(
            number,
            title,
            visible,
            visible,
            sum(len(_WORD.findall(t)) for t in body),
            in_backup,
            dense_words,
            title_words,
            jargon,
            "{words} words on the slide (> {limit}), figure labels included; "
            "if they are prose, move it to the script or a figure",
        )
        if slide["spill"]:
            found.append(
                Finding(
                    WARN,
                    "overflow",
                    f"drawn past the slide's edge: {', '.join(map(repr, slide['spill'][:3]))}",
                    number,
                )
            )
        text = page.evaluate(_SMALLEST_TEXT, [i, scale])
        if text["px"] < min_px:
            found.append(
                Finding(
                    WARN,
                    "small-text",
                    f"{text['px']:.0f}px < {min_px:.0f}px ({min_pt:g}pt) on the "
                    f"{canvas} canvas: {text['sample']!r}",
                    number,
                )
            )
        axe = page.evaluate(_AXE_SLIDE, [i, rules])
        unchecked += axe["unchecked"]
        # One finding per colour pair on a slide, as the pptx path reports it.
        pairs: dict[tuple, list[str]] = {}
        for node in axe["violations"]:
            if node["rule"].startswith("color-contrast"):
                d = node["data"] or {}
                need = d.get("expectedContrastRatio")
                if level == "AAA" and node["rule"] == "color-contrast":
                    need = _AAA_NEED.get(need, need)
                key = (d.get("fgColor"), d.get("bgColor"), d.get("contrastRatio"), need)
                pairs.setdefault(key, []).append(node["target"])
            else:
                found.append(
                    Finding(
                        BLOCK,
                        "alt-text",
                        f"{node['target']} has no text alternative ({node['rule']})",
                        number,
                    )
                )
        for (fg, bg, ratio, need), targets in pairs.items():
            more = f" and {len(targets) - 1} more" if len(targets) > 1 else ""
            found.append(
                Finding(
                    BLOCK,
                    "contrast",
                    f"{fg} on {bg} = {ratio}:1, needs {need} ({level}): {targets[0]}{more}",
                    number,
                )
            )
    found += duplicate_titles(titles)
    found += interrupt_invites(said)
    if no_notes:
        found.append(
            Finding(WARN, "no-notes", f"no script in the speaker notes on slides {no_notes}")
        )
    found += contribution_findings(contribution)
    found += conclusion_findings(conclusion, last_main, in_backup or backup_from is not None)
    found += footnote_findings(footnoted, last_main - 1)
    found += balance_findings(balance, last_main)
    found += dark_findings(grounds, last_main, allow_dark)
    found += own_look_findings(look)
    if unchecked:
        found.append(
            Finding(
                INFO,
                "contrast",
                f"{unchecked} text element(s) inside an SVG figure, or over an image, "
                "gradient or overlap, that axe cannot resolve; not checked",
            )
        )

    watches = [watch]
    for run_pass in (_motion_pass, _phone_pass):
        try:
            watches.append(run_pass(browser, path, found))
        except DeckError as exc:
            # A pass that cannot start is its own finding; the desktop results still stand.
            found.append(Finding(ERROR, "unreadable", f"{path}: {exc}"))

    errors = [e for w in watches for e in w.errors]
    missing = {u for w in watches for u in w.missing}
    hosts = {h for w in watches for h in w.hosts}
    for url in sorted(missing):
        found.append(Finding(BLOCK, "asset", f"failed to load: {url}"))
    local = {u for w in watches for u in w.local} - missing
    untracked = _untracked(path, local)
    if untracked:
        more = f" and {len(untracked) - 5} more" if len(untracked) > 5 else ""
        shown = ", ".join(untracked[:5]) + more
        found.append(
            Finding(
                WARN,
                "untracked",
                f"loads files git does not track, so a fresh clone opens without them: {shown}; "
                "commit them, or check a .gitignore rule that catches them",
            )
        )
    for message in dict.fromkeys(errors):
        found.append(Finding(BLOCK, "script", f"console error: {message[:160]}"))
    if hosts:
        found.append(
            Finding(
                WARN,
                "offline",
                f"needs the network to present: {', '.join(sorted(hosts))}; "
                "vendor the files so the deck opens with no connection",
            )
        )
    return found


def _motion_pass(browser, path: pathlib.Path, found: list[Finding]) -> _Watch:
    moving, watch = _open(
        browser,
        path,
        CANVAS,
        during=" with reduced motion requested",
        seen=True,
        reduced_motion="reduce",
    )
    count = moving.evaluate(_COUNT)
    restless = [i + 1 for i in range(count) if moving.evaluate(_MOVING, i)]
    if restless:
        found.append(
            Finding(
                WARN,
                "motion",
                f"still animating with reduced motion requested, on slides {restless}; "
                "honour prefers-reduced-motion",
            )
        )
    return watch


def _small_phone_spill(browser, path: pathlib.Path) -> list[int]:
    """Slides with content past the edge on the narrowest phone."""
    page, _ = _open(
        browser,
        path,
        SMALL_PHONE,
        during=" on a small phone",
        seen=True,
        is_mobile=True,
        has_touch=True,
    )
    page.add_style_tag(content=_ALL_FRAGMENTS)
    spilled = []
    for i in range(page.evaluate(_COUNT)):
        page.evaluate(_SCROLL_TO, i)
        if page.evaluate(_READ_SLIDE, i)["spill"]:
            spilled.append(i + 1)
    return spilled


def _phone_pass(browser, path: pathlib.Path, found: list[Finding]) -> _Watch:
    # Scroll view loads slides near the viewport only, so each is read after scrolling to it.
    phone, watch = _open(
        browser, path, PHONE, during=" on a phone", seen=True, is_mobile=True, has_touch=True
    )
    phone.add_style_tag(content=_ALL_FRAGMENTS)
    # Without a viewport meta tag a phone lays the page out 980px wide and shrinks it; content
    # wider than the phone widens innerWidth without shrinking the page, so read the zoom itself.
    per = 1 / phone.evaluate("visualViewport.scale")
    spilled: list[int] = []
    panned: list[int] = []
    least: dict = {"px": float("inf"), "sample": ""}
    for i in range(phone.evaluate(_COUNT)):
        phone.evaluate(_SCROLL_TO, i)
        slide = phone.evaluate(_READ_SLIDE, i)
        if slide["spill"]:
            spilled.append(i + 1)
        if slide["panned"]:
            panned.append(i + 1)
        text = phone.evaluate(_SMALLEST_TEXT, [i, per])
        if text["px"] < least["px"]:
            least = text
    if not phone.evaluate(_VIEWPORT_META):
        found.append(
            Finding(
                WARN,
                "phone",
                'no <meta name="viewport">; a phone lays the page out 980px wide and shrinks it',
            )
        )
    if phone.evaluate(_SIDEWAYS):
        found.append(Finding(WARN, "phone", "the page scrolls sideways on a phone"))
    if least["px"] < PHONE_MIN_PX:
        found.append(
            Finding(
                WARN,
                "phone",
                f"text renders at {least['px']:.1f}px on a {PHONE['width']}px-wide phone "
                f"(< {PHONE_MIN_PX}px): {least['sample']!r}",
            )
        )
    small = _small_phone_spill(browser, path)
    for width, slides in ((PHONE["width"], spilled), (SMALL_PHONE["width"], small)):
        if slides:
            found.append(
                Finding(
                    BLOCK,
                    "phone-clip",
                    f"content drawn past the slide's edge on a {width}px-wide phone, slides "
                    f"{slides}: reflow it or scale it to fit; a phone cannot pan to it",
                )
            )
    if panned:
        found.append(
            Finding(
                INFO,
                "phone",
                f"figures pan sideways on a phone on slides {panned}; check the phone render "
                "shows the mark each one is about",
            )
        )
    return watch


def html_slides(path: pathlib.Path) -> list[tuple[str, str]]:
    """(title, notes) per slide, read from reveal.js in Chromium, as check reads them.

    The notes are what reveal.js's speaker view shows (Reveal.getSlideNotes), so data-notes,
    asides and markdown slides read exactly as they present. Raises DeckError.
    """
    if not path.is_file():
        raise DeckError("no such file")
    with _playwright()() as pw:
        browser = _launch(pw)
        try:
            page, _ = _open(browser, path, CANVAS)
            return [tuple(pair) for pair in page.evaluate(_NOTES)]
        except DeckError:
            raise
        except Exception as exc:  # a Playwright error, not a verdict on the deck
            raise DeckError(f"the browser failed: {_first_line(exc)}") from exc
        finally:
            browser.close()


# ---------------------------------------------------------------- print PDF --


# An export is a picture of what the room sees, so whatever the deck says, it starts with
# reveal.js's `showNotes` off: a deck that sets it draws its script beside or over each slide.
# The override covers `Reveal.initialize` and any later `Reveal.configure`.
def _start_with(overrides: dict) -> str:
    """An init script that applies `overrides` over the deck's own reveal.js config."""
    return """(() => {
  const force = FORCE;
  // reveal.js's initialize copies its whole API onto Reveal, replacing these wrappers, so each
  // call wraps again.
  const wrap = (value) => {
    for (const name of ['initialize', 'configure']) {
      const call = value[name];
      if (typeof call !== 'function' || call.forced) continue;
      const forced = (config) => {
        const out = call.call(value, { ...config, ...force });
        wrap(value);
        return out;
      };
      forced.forced = true;
      value[name] = forced;
    }
  };
  let deck;
  Object.defineProperty(window, 'Reveal', {
    configurable: true,
    get: () => deck,
    set: (value) => {
      deck = value;
      if (value) wrap(value);
    },
  });
})()""".replace("FORCE", json.dumps(overrides))


_EXPORT_START = _start_with({"showNotes": False})
# A module deck may call initialize before it sets window.Reveal, out of the init script's
# reach; once the deck is ready, a configure through the wrapper applies the override. Only a
# deck with notes still on is touched: configure also restarts autoSlide and reshuffles.
_FORCE_NOW = """() => window.Reveal && typeof Reveal.configure === 'function'
  && Reveal.getConfig().showNotes && Reveal.configure({})"""


def _open_export(browser, deck: pathlib.Path, viewport: dict, **kw):
    """_open for a picture of the deck: reveal.js's showNotes off, whatever the deck says."""
    page, watch = _open(browser, deck, viewport, init=_EXPORT_START, **kw)
    page.evaluate(_FORCE_NOW)
    return page, watch


# The print PDF is reveal.js's own `?print-pdf` layout printed by Chromium: vector, text
# selectable, links live. Four things in it need help on any deck:
# - reveal.js starts one page per fragment unless `pdfSeparateFragments` is false, so the
#   export sets it false as the deck starts, whatever the deck says;
# - a slide taller than its page (a footnote pinned to the slide's bottom) is cut to the page,
#   or its bottom is cut off;
# - reveal.js's own navigation and `.web-only` text mean nothing on paper;
# - the file is what goes to a reader or a submission, so the speaker notes stay out of it, even
#   in a deck that sets reveal.js's `showNotes` (a box over each slide, or a page after it):
#   the deck starts with it off, and any notes page left is removed.
# reveal.js's own navigation: PowerPoint has its own, so the pictures and the PDF leave it out;
# the PDF hides it before reveal.js paginates, so a hidden note cannot add a page.
# `.web-only` marks text that only makes sense in a browser (a "hover for a summary" note);
# the export hides it, so the picture and the alt text both leave it out.
_NO_NAVIGATION = (
    ".reveal .controls, .reveal .progress, .reveal .slide-number, .web-only"
    " { display: none !important; }"
)
_PDF_START = (
    _start_with({"showNotes": False, "pdfSeparateFragments": False})
    + ";document.addEventListener('DOMContentLoaded', () => { "
    "const s = document.createElement('style'); "
    f"s.textContent = {json.dumps(_NO_NAVIGATION)}; "
    "document.head.appendChild(s); });"
)
# `#/id` is reveal.js's link to a slide by id; on paper the browser needs plain `#id` to make
# a link of it.
_PDF_FIT = """() => {
  for (const notes of document.querySelectorAll('.speaker-notes-pdf')) notes.remove();
  for (const a of document.querySelectorAll('a[href^="#/"]')) {
    const id = decodeURIComponent(a.getAttribute('href').slice(2));
    if (id && document.getElementById(id)) a.setAttribute('href', `#${id}`);
  }
  const slideH = Reveal.getConfig().height;
  for (const page of document.querySelectorAll('.pdf-page')) {
    const slide = page.querySelector(':scope > section');
    if (!slide) continue;
    const pageRect = page.getBoundingClientRect();
    const slideRect = slide.getBoundingClientRect();
    const over = slideRect.bottom - pageRect.bottom;
    let fit = slideRect.height - (over > 0.5 ? over : 0);
    if (slideH && pageRect.height < slideH * 1.5 && fit > slideH + 0.5) fit = slideH;
    if (fit < slideRect.height - 0.5) slide.style.height = `${Math.max(0, fit)}px`;
  }
}"""
_PDF_OPTIONS = {"print_background": True, "prefer_css_page_size": True}


def _open_print(browser, deck: pathlib.Path, count: int):
    """The deck in reveal.js's print layout, one page per slide, ready to print, or DeckError."""
    page, _ = _open(
        browser,
        deck,
        CANVAS,
        query="?print-pdf",
        during=" for print",
        seen=True,
        init=_PDF_START,
    )
    try:
        page.wait_for_function("document.querySelectorAll('.pdf-page').length > 0")
    except Exception as exc:
        raise DeckError(f"the print layout never appeared ({_first_line(exc)})") from exc
    page.add_style_tag(content=_STILL + " " + _NO_NAVIGATION)
    pages = page.evaluate("document.querySelectorAll('.pdf-page').length")
    if pages != count:
        raise DeckError(f"the print layout has {pages} pages for {count} slides")
    page.evaluate(_PDF_FIT)
    return page


def pdf_html(deck: pathlib.Path, target: pathlib.Path) -> int:
    """Export a web deck as a PDF: one page per slide, every fragment shown, vector text you
    can select and search, links that work. The slides are the ones the browser shows, so
    elements with the class `web-only` are left out, as in `pptx`."""
    if not deck.is_file():
        sys.exit(f"{deck}: no such file")
    if deck.suffix.lower() not in HTML:
        sys.exit(f"{deck}: pdf exports a web deck (.html); a PDF already is one")
    if target.suffix.lower() != ".pdf":
        sys.exit(f"{target}: the output must be a .pdf file")
    if target.is_dir():
        sys.exit(f"{target} is a folder; pass the .pdf file to write")
    if any(p.exists() and not p.is_dir() for p in target.resolve().parents):
        sys.exit(f"{target}: a folder on its path is a file")
    with _playwright()() as pw:
        browser = _launch(pw)
        try:
            page, _ = _open(browser, deck, SCREEN)
            count = page.evaluate(_COUNT)
            if not count:
                raise DeckError("no slides")
            printed = _open_print(browser, deck, count)
            target.parent.mkdir(parents=True, exist_ok=True)
            partial = target.with_name(target.name + ".partial")
            printed.pdf(path=str(partial), **_PDF_OPTIONS)
            partial.replace(target)
        except DeckError as exc:
            sys.exit(f"{deck}: {exc}")
        except Exception as exc:  # a Playwright error mid-export
            sys.exit(f"{deck}: the browser failed: {_first_line(exc)}")
        finally:
            browser.close()
    print(f"pdf: {target}")
    print(f"pages: {count}, one per slide, every fragment shown")
    return 0


def render_html(deck: pathlib.Path, out: pathlib.Path) -> int:
    """One PNG per slide at 1920x1080, the deck on a phone, and the print PDF."""
    if not deck.is_file():
        sys.exit(f"{deck}: no such file")
    with _playwright()() as pw:
        browser = _launch(pw)
        try:
            pngs, phones, pdf = _render_in(browser, deck, out)
        except DeckError as exc:
            sys.exit(f"{deck}: {exc}")
        except Exception as exc:  # a Playwright error mid-render
            sys.exit(f"{deck}: the browser failed: {_first_line(exc)}")
        finally:
            browser.close()
    sheets = contact_sheets(pngs, out) + contact_sheets(phones, out, "phone-sheet", 4)
    print("renderer: chromium")
    print(f"pdf: {pdf}")
    print(f"slides: {len(pngs)} png at {SCREEN['width']}x{SCREEN['height']} in {out}")
    print(f"phone: {len(phones)} png at {PHONE['width']}x{PHONE['height']}")
    for sheet in sheets:
        print(f"  {sheet}")
    return 0


def _render_in(browser, deck: pathlib.Path, out: pathlib.Path):
    # Every pass must start before render claims the folder, so a deck that fails in any of
    # them leaves no marker and no half-written render.
    page, _ = _open_export(browser, deck, SCREEN)
    count = page.evaluate(_COUNT)
    if not count:
        raise DeckError("no slides")
    phone, _ = _open_export(
        browser,
        deck,
        PHONE,
        during=" on a phone",
        seen=True,
        is_mobile=True,
        has_touch=True,
    )
    printed = _open_print(browser, deck, count)
    prepare_out(out)
    page.add_style_tag(content=_STILL)
    pngs = []
    for i in range(count):
        page.evaluate(_READ_SLIDE, i)
        target = out / f"slide-{i + 1:02d}.png"
        page.screenshot(path=str(target))
        pngs.append(target)
    phone.add_style_tag(content=_ALL_FRAGMENTS)
    phones = []
    for i in range(phone.evaluate(_COUNT)):
        phone.evaluate(_SCROLL_TO, i)
        phone.wait_for_timeout(150)
        target = out / f"phone-{i + 1:02d}.png"
        phone.screenshot(path=str(target))
        phones.append(target)
    pdf = out / (deck.stem + ".pdf")
    printed.pdf(path=str(pdf), **_PDF_OPTIONS)
    return pngs, phones, pdf


# ------------------------------------------------------------------- pptx --

# A web deck for PowerPoint: each slide a full-bleed picture of it fully built, its script in
# the speaker notes.
# PowerPoint's widescreen slide, 13.333 by 7.5 inches, in EMU; the same 16:9 as SCREEN.
SLIDE_EMU = (12192000, 6858000)
# The "Title Only" layout of python-pptx's default template.
_TITLE_ONLY = 5
# The picture is the slide's text, so its alt text carries that text; past this many
# characters it is cut at a word, as screen readers and PowerPoint's alt pane cope badly
# with more.
ALT_MAX = 1000


def _alt_text(title: str, text: str, number: int) -> str:
    """The slide's visible text on one line, title first, cut at `ALT_MAX` at a word."""
    body = " ".join(text.split())
    if title and not body.startswith(title):
        body = f"{title}. {body}" if body else title
    body = body or f"Slide {number}"
    if len(body) <= ALT_MAX:
        return body
    return body[: ALT_MAX - 1].rsplit(" ", 1)[0].rstrip(".,;:") + "\u2026"


def pptx_html(
    deck: pathlib.Path,
    target: pathlib.Path,
    images: pathlib.Path | None = None,
    editable: bool = False,
) -> int:
    """Export a web deck as a .pptx: one picture per slide, every fragment shown, the script
    in the speaker notes.

    Each slide keeps its title in the title placeholder, placed just above the slide, where
    it is not shown but PowerPoint's outline, slide list and screen readers still read it;
    the picture's alt text is the slide's visible text, title first, read from the same page
    (elements with the class `web-only` are hidden for the export). With `images`, the slide
    pictures are also written there as PNGs, in a folder render's rules govern.
    """
    if not deck.is_file():
        sys.exit(f"{deck}: no such file")
    if deck.suffix.lower() not in HTML:
        sys.exit(f"{deck}: pptx exports a web deck (.html); a .pptx or PDF already is one")
    if target.suffix.lower() != ".pptx":
        sys.exit(f"{target}: the output must be a .pptx file")
    if target.is_dir():
        sys.exit(f"{target} is a folder; pass the .pptx file to write")
    if any(p.exists() and not p.is_dir() for p in target.resolve().parents):
        sys.exit(f"{target}: a folder on its path is a file")
    if images is not None and target.resolve().is_relative_to(images.resolve()):
        sys.exit(f"{images}: the images folder cannot hold the .pptx it exports")
    try:
        from pptx import Presentation  # ty: ignore[import-not-found]
        from pptx.util import Emu  # ty: ignore[import-not-found]
    except ImportError:
        sys.exit(f"exporting a .pptx needs python-pptx: run this command through `{WITH_BROWSER}`")
    if editable:
        return _pptx_editable(deck, target, images)
    with _playwright()() as pw:
        browser = _launch(pw)
        try:
            page, _ = _open_export(browser, deck, SCREEN)
            count = page.evaluate(_COUNT)
            if not count:
                raise DeckError("no slides")
            page.add_style_tag(content=_STILL + " " + _NO_NAVIGATION)
            shots = []
            for i in range(count):
                read = page.evaluate(_READ_SLIDE, i)
                title = " ".join(read["title"].split())
                alt = _alt_text(title, read["text"], i + 1)
                shots.append((title, alt, read["notes"], page.screenshot()))
        except DeckError as exc:
            sys.exit(f"{deck}: {exc}")
        except Exception as exc:  # a Playwright error mid-export
            sys.exit(f"{deck}: the browser failed: {_first_line(exc)}")
        finally:
            browser.close()

    prs = Presentation()
    prs.slide_width, prs.slide_height = Emu(SLIDE_EMU[0]), Emu(SLIDE_EMU[1])
    layout = prs.slide_layouts[_TITLE_ONLY]
    for number, (title, alt, notes, png) in enumerate(shots, 1):
        slide = prs.slides.add_slide(layout)
        heading = slide.shapes.title
        heading.text = title or f"Slide {number}"
        heading.left, heading.top = Emu(0), Emu(-SLIDE_EMU[1] // 6)
        heading.width, heading.height = prs.slide_width, Emu(SLIDE_EMU[1] // 6)
        picture = slide.shapes.add_picture(io.BytesIO(png), 0, 0, prs.slide_width, prs.slide_height)
        picture.name = f"Slide {number}"
        picture._element.nvPicPr.cNvPr.set("descr", alt)
        if notes:
            slide.notes_slide.notes_text_frame.text = notes
    if images is not None:
        prepare_out(images)
        for number, (_, _, _, png) in enumerate(shots, 1):
            (images / f"slide-{number:02d}.png").write_bytes(png)
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(target.name + ".partial")
    prs.save(str(partial))
    partial.replace(target)
    print(f"pptx: {target}")
    size = f"{SCREEN['width']}x{SCREEN['height']}"
    print(f"slides: {len(shots)}, each a {size} picture, notes from the script")
    if images is not None:
        print(f"images: {images}")
    return 0


def _open_any(browser, deck: pathlib.Path, viewport: dict, **context):
    """A reveal.js deck through _open, or a custom deck of section.slide elements; each with
    __deckSlides, __deckShow, __deckFrame and __deckNotes defined. Raises DeckError."""
    page = browser.new_context(viewport=viewport, bypass_csp=True, **context).new_page()
    try:
        page.goto(deck.resolve().as_uri())
        custom = pptx_editable.is_custom(page)
    except Exception as exc:
        raise DeckError(f"the page did not load ({_first_line(exc)})") from exc
    if custom:
        page.evaluate(pptx_editable.CUSTOM_SLIDES)
        return page
    reveal = page.evaluate("!!document.querySelector('.reveal')")
    page.context.close()
    if not reveal:
        raise DeckError(
            'not a deck: no reveal.js (.reveal .slides) and no <section class="slide"> elements'
        )
    page, _ = _open_export(browser, deck, viewport, **context)
    page.evaluate(pptx_editable.REVEAL_SLIDES)
    return page


def _pptx_editable(deck: pathlib.Path, target: pathlib.Path, images: pathlib.Path | None) -> int:
    """Export a web deck as a .pptx whose text and tables can be edited: see pptx_editable."""
    try:
        import PIL  # noqa: F401  # ty: ignore[import-not-found]
    except ImportError:
        sys.exit(f"--editable needs Pillow: run this command through `{WITH_BROWSER}`")
    with _playwright()() as pw:
        browser = _launch(pw)
        try:
            page = _open_any(browser, deck, SCREEN, device_scale_factor=pptx_editable.PICTURE_SCALE)
            count = page.evaluate(_COUNT)
            if not count:
                raise DeckError("no slides")
            slides = pptx_editable.capture(
                page, count, _STILL + " " + _NO_NAVIGATION, keep_images=images is not None
            )
        except (DeckError, ValueError) as exc:
            sys.exit(f"{deck}: {exc}")
        except Exception as exc:  # a Playwright error mid-export
            sys.exit(f"{deck}: the browser failed: {_first_line(exc)}")
        finally:
            browser.close()

    try:
        prs, tally = pptx_editable.build(
            slides, _TITLE_ONLY, lambda words, number: _alt_text("", words, number)
        )
    except Exception as exc:  # python-pptx refusing a shape, never a bare traceback
        sys.exit(f"{deck}: building the .pptx failed: {type(exc).__name__}: {exc}")
    if images is not None:
        prepare_out(images)
        for number, cap in enumerate(slides, 1):
            (images / f"slide-{number:02d}.png").write_bytes(cap.image or b"")
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(target.name + ".partial")
    prs.save(str(partial))
    partial.replace(target)
    print(f"pptx: {target}")
    print(
        f"slides: {len(slides)}, editable: {tally['text']} text boxes, {tally['table']} tables, "
        f"{tally['picture']} figures and equations as pictures"
    )
    print(
        f"backgrounds: {tally['solid']} one colour, {tally['backdrop']} pictures "
        "(cards, rules and decoration, behind the text)"
    )
    if tally["cut"]:
        shown = ", ".join(str(n) for n in tally["cut"])
        print(
            f"  slides {shown} have another shape than slide 1; a .pptx has one slide size, so "
            "they are placed to its width and anything past its height is off the slide"
        )
    if tally["offscreen"]:
        shown = ", ".join(str(n) for n in tally["offscreen"])
        print(
            f"  slides {shown} lie partly off screen however large the window grows; what "
            "showed is exported, the rest of their background is filled with the edge colour"
        )
    fonts = sorted(tally["fonts"], key=str.lower)
    if fonts:
        print(f"fonts: {', '.join(fonts)}")
    for font in fonts:
        generic = sorted(n for n in tally["fonts"][font] if n.lower() != font.lower())
        if generic:
            print(f"  {', '.join(generic)} has no font of that name in PowerPoint: set as {font}")
    missing = [f for f in fonts if f.lower() not in PORTABLE_FONTS]
    if missing:
        print(
            f"  not installed with PowerPoint: {', '.join(missing)}. Install them where the deck "
            "is presented, or PowerPoint substitutes a font of other widths and lines rewrap."
        )
    if images is not None:
        print(f"images: {images}")
    return 0


# ----------------------------------------------------------------- render --


_HEX6 = re.compile(r"#[0-9a-fA-F]{6}$")


def _hexes(values: str) -> list[str]:
    colours = [v.strip().lower() for v in values.split(",") if v.strip()]
    bad = [c for c in colours if not _HEX6.match(c)]
    if bad:
        sys.exit(f"palette: not a #rrggbb colour: {', '.join(bad)}")
    return colours


def palette_scores(colours: list[str], room: float) -> dict[str, tuple[float, str, str]]:
    """For each vision type, the closest pair of COLOURS in CAM02-UCS with room light added at
    ROOM of projector white, as (distance, colour, colour)."""
    try:
        import numpy as np  # ty: ignore[import-not-found]
        from colorspacious import cspace_convert  # ty: ignore[import-not-found]
    except ImportError:
        sys.exit(f"palette needs colorspacious: run this command through `{WITH_PALETTE}`")

    def jab(colour: str, vision: str | None):
        rgb = np.array([int(colour[i : i + 2], 16) / 255 for i in (1, 3, 5)])
        linear = cspace_convert(rgb, "sRGB1", "sRGB1-linear")
        # Room light adds to every colour; scaling keeps projector white at 1.
        lit = cspace_convert((linear + room) / (1 + room), "sRGB1-linear", "sRGB1")
        if vision:
            lit = cspace_convert(
                lit, {"name": "sRGB1+CVD", "cvd_type": vision, "severity": 100}, "sRGB1"
            )
        return cspace_convert(lit, "sRGB1", "CAM02-UCS")

    scores: dict[str, tuple[float, str, str]] = {}
    for vision in VISIONS:
        points = {c: jab(c, vision) for c in colours}
        pairs = [
            (float(np.linalg.norm(points[a] - points[b])), a, b)
            for i, a in enumerate(colours)
            for b in colours[i + 1 :]
        ]
        scores[vision or "normal"] = min(pairs)
    return scores


def _lit_contrast(fg: str, bg: str, room: float) -> float:
    a, b = ((luminance(c[1:]) + room) / (1 + room) for c in (fg, bg))
    hi, lo = max(a, b), min(a, b)
    return (hi + 0.05) / (lo + 0.05)


def palette(values: str, ground: str, room: float) -> int:
    """Print how far apart a candidate set of colours stays under room light."""
    colours = _hexes(values)
    if len(colours) < 2 or len(set(colours)) < len(colours):
        sys.exit("palette: give at least two different colours")
    grounds = _hexes(ground)
    if len(grounds) != 1:
        sys.exit("palette: --ground takes one colour")
    if not 0 <= room <= 1:
        sys.exit(f"palette: --room is a share of projector white from 0 to 1, not {room}")
    scores = palette_scores(colours, room)
    print(f"room light: {room:.0%} of projector white")
    print("closest pair in CAM02-UCS (farther apart reads easier; compare candidate sets):")
    for vision, (distance, a, b) in scores.items():
        print(f"  {vision:<14}{distance:5.1f}  {a} / {b}")
    print(f"worst: {min(v[0] for v in scores.values()):.1f}")
    print(f"against the ground {grounds[0]} (WCAG 1.4.11 asks 3:1 of a mark):")
    for c in colours:
        on_screen = contrast(c[1:], grounds[0][1:])
        pale = "  pale: give it a darker outline" if on_screen < MARK_CONTRAST else ""
        lit = _lit_contrast(c, grounds[0], room)
        print(f"  {c}  {on_screen:.1f}:1 on screen, {lit:.1f}:1 lit{pale}")
    return 0


def powerpoint_available() -> bool:
    platform = doctor_lib.detect_platform()
    if sys.platform == "win32":
        shell = shutil.which("powershell")
    elif platform.wsl:
        shell = shutil.which("powershell.exe")
    else:
        return False
    return bool(shell and doctor_lib.powerpoint_exes(doctor_lib.office_roots(platform.wsl)))


def libreoffice() -> str | None:
    """A LibreOffice that runs here: on WSL a copy found only on the Windows side is no use."""
    platform = doctor_lib.detect_platform()
    return doctor_lib.native_which("soffice", platform) or doctor_lib.native_which(
        "libreoffice", platform
    )


def pick_renderer(preference: str = "auto") -> str:
    if preference in ("auto", "powerpoint") and powerpoint_available():
        return "powerpoint"
    if preference == "powerpoint":
        sys.exit(
            "PowerPoint is not reachable from here (needs Windows, or WSL with Office installed)"
        )
    if libreoffice():
        return "libreoffice"
    sys.exit(
        "no renderer for a .pptx: install LibreOffice, or run where PowerPoint is installed.\n"
        + doctor_lib.missing_message([("soffice", "libreoffice")], SETUP)
    )


# Quit only an instance this script started: PowerPoint is single-instance, so
# Quit() on an app the user already had open closes their windows too.
PS1 = """$ErrorActionPreference = "Stop"
$app = New-Object -ComObject PowerPoint.Application
$before = $app.Presentations.Count
try {{
  $p = $app.Presentations.Open("{src}", $true, $false, $false)
  $p.SaveAs("{dst}", 32)
  $p.Close()
}} finally {{
  if ($before -eq 0 -and $app.Presentations.Count -eq 0) {{ $app.Quit() }}
}}
"""


def write_ps1(script: pathlib.Path, src: str, dst: str) -> None:
    """PowerShell 5 reads a BOM-less .ps1 as the ANSI code page; a non-ASCII
    user name in the temp path would arrive mangled. UTF-8 with BOM is read right."""
    script.write_text(PS1.format(src=src, dst=dst), encoding="utf-8-sig")


def _powershell(args: list[str]) -> str:
    exe = "powershell" if sys.platform == "win32" else "powershell.exe"
    done = subprocess.run(
        [exe, "-NoProfile", "-ExecutionPolicy", "Bypass", *args],
        capture_output=True,
        text=True,
        timeout=300,
    )
    if done.returncode:
        sys.exit(f"PowerPoint export failed:\n{done.stdout}{done.stderr}")
    return done.stdout.strip()


def render_powerpoint(deck: pathlib.Path, pdf: pathlib.Path) -> None:
    if sys.platform == "win32":
        work = pathlib.Path(tempfile.mkdtemp(prefix="techne-slides-"))
        to_win = str
    else:
        # PowerPoint cannot open a \\wsl$ path; stage the deck on the Windows side.
        win_tmp = _powershell(["-Command", "[IO.Path]::GetTempPath()"])
        base = subprocess.run(
            ["wslpath", "-u", win_tmp], capture_output=True, text=True, check=True
        ).stdout.strip()
        work = pathlib.Path(tempfile.mkdtemp(prefix="techne-slides-", dir=base))

        def to_win(p: pathlib.Path) -> str:
            return subprocess.run(
                ["wslpath", "-w", str(p)], capture_output=True, text=True, check=True
            ).stdout.strip()

    try:
        src, dst, script = work / "deck.pptx", work / "deck.pdf", work / "export.ps1"
        shutil.copyfile(deck, src)
        write_ps1(script, to_win(src), to_win(dst))
        _powershell(["-File", to_win(script)])
        shutil.copyfile(dst, pdf)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def render_libreoffice(deck: pathlib.Path, pdf: pathlib.Path) -> None:
    exe = libreoffice()
    assert exe, "pick_renderer checked this"
    with tempfile.TemporaryDirectory(prefix="techne-slides-") as work:
        # A private profile: with the user's own profile, an open LibreOffice
        # window swallows the conversion and soffice still exits 0.
        profile = (pathlib.Path(work) / "profile").as_uri()
        subprocess.run(
            [
                exe,
                f"-env:UserInstallation={profile}",
                "--headless",
                "--convert-to",
                "pdf",
                "--outdir",
                work,
                str(deck),
            ],
            check=True,
            capture_output=True,
            timeout=300,
        )
        made = pathlib.Path(work) / (deck.stem + ".pdf")
        if not made.exists():
            sys.exit("LibreOffice exited cleanly and wrote no PDF")
        shutil.copyfile(made, pdf)


def contact_sheets(
    pngs: list[pathlib.Path], out: pathlib.Path, name: str = "sheet", cols: int = 2
) -> list[pathlib.Path]:
    """Images tiled cols across and two down, so a whole deck can be looked at in a few reads."""
    try:
        from PIL import Image  # ty: ignore[import-not-found]
    except ImportError:
        return []
    sheets = []
    per = cols * 2
    for k in range(0, len(pngs), per):
        ims = [Image.open(p) for p in pngs[k : k + per]]
        w, h = ims[0].size
        sheet = Image.new("RGB", (w * cols, h * 2), "white")
        for i, im in enumerate(ims):
            sheet.paste(im, ((i % cols) * w, (i // cols) * h))
        target = out / f"{name}-{k // per + 1:02d}.png"
        sheet.save(target)
        sheets.append(target)
    return sheets


MARKER = ".techne-slides"


def prepare_out(out: pathlib.Path) -> None:
    """Claim an output folder, or refuse one that holds someone else's files.

    render deletes slide-*.png and sheet-*.png and overwrites <deck>.pdf in the
    folder it is given, so it only works in a folder that is new, empty, or
    already carries its marker. A deck's own folder is none of those.
    """
    if out.exists() and not out.is_dir():
        sys.exit(f"{out} is a file; pass a folder for the render output")
    if out.is_dir() and any(out.iterdir()) and not (out / MARKER).exists():
        sys.exit(f"{out} is not empty and was not made by render; pass a new folder")
    out.mkdir(parents=True, exist_ok=True)
    (out / MARKER).touch()
    for old in [*out.glob("slide-*.png"), *out.glob("sheet-*.png"), *out.glob("phone-*.png")]:
        old.unlink()


def render(deck: pathlib.Path, out: pathlib.Path, preference: str = "auto", dpi: int = 80) -> int:
    if deck.suffix.lower() in HTML:
        return render_html(deck, out)
    if not shutil.which("pdftoppm"):
        doctor_lib.exit_missing([("pdftoppm", "poppler")], SETUP)
    prepare_out(out)
    pdf = out / (deck.stem + ".pdf")
    if deck.suffix.lower() == ".pdf":
        # Already exported by the tool that will show it (a Typst or Beamer deck).
        renderer = "pdf"
        if deck.resolve() != pdf.resolve():
            shutil.copyfile(deck, pdf)
    else:
        renderer = pick_renderer(preference)
        (render_powerpoint if renderer == "powerpoint" else render_libreoffice)(deck, pdf)
    subprocess.run(["pdftoppm", "-png", "-r", str(dpi), str(pdf), str(out / "slide")], check=True)
    pngs = sorted(out.glob("slide-*.png"))
    sheets = contact_sheets(pngs, out)
    print(f"renderer: {renderer}")
    if renderer == "libreoffice":
        print(
            "  approximate: LibreOffice substitutes missing fonts; fit can differ in the real app"
        )
    print(f"pdf: {pdf}")
    print(f"slides: {len(pngs)} png in {out}")
    for sheet in sheets:
        print(f"  {sheet}")
    return 0


# ------------------------------------------------------------------- main --


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check", help="run the gates")
    c.add_argument("deck", type=pathlib.Path)
    c.add_argument("--level", choices=sorted(LEVELS), default="AAA")
    c.add_argument("--min-pt", type=float, default=14)
    c.add_argument("--dense-words", type=int, default=60)
    c.add_argument("--title-words", type=int, default=14)
    c.add_argument(
        "--jargon",
        default="",
        help="comma-separated terms a newcomer would not know; flagged on talk slides",
    )
    c.add_argument(
        "--allow-dark",
        action="store_true",
        help="a web deck whose talk slides are dark because the presenter asked for it",
    )
    c.add_argument(
        "--backup-from",
        type=int,
        default=None,
        help="first backup slide, when no divider is titled Backup or Appendix",
    )
    r = sub.add_parser(
        "render",
        help="screenshot a web deck in Chromium; export a .pptx through PowerPoint or "
        "LibreOffice (or take a PDF), then rasterize",
    )
    r.add_argument("deck", type=pathlib.Path)
    r.add_argument("out", type=pathlib.Path)
    r.add_argument(
        "--renderer",
        choices=("auto", "powerpoint", "libreoffice"),
        default="auto",
        help=".pptx only",
    )
    r.add_argument("--dpi", type=int, default=80, help=".pptx and PDF only")
    x = sub.add_parser(
        "pptx",
        help="export a web deck as a .pptx: one picture per slide, every fragment shown, "
        "the script in the speaker notes",
    )
    x.add_argument("deck", type=pathlib.Path)
    x.add_argument("out", type=pathlib.Path)
    x.add_argument(
        "--images", type=pathlib.Path, default=None, help="also write the slide PNGs here"
    )
    x.add_argument(
        "--editable",
        action="store_true",
        help="native text boxes and tables where the browser lays them out, figures and "
        "equations as pictures; reads reveal.js and custom section.slide decks",
    )
    f = sub.add_parser(
        "pdf",
        help="export a web deck as a PDF: one page per slide, every fragment shown, "
        "vector text, working links",
    )
    f.add_argument("deck", type=pathlib.Path)
    f.add_argument("out", type=pathlib.Path)
    m = sub.add_parser(
        "palette",
        help="score a candidate set of colours under room light and colour-vision deficiency",
    )
    m.add_argument("colours", help="comma-separated #rrggbb colours")
    m.add_argument("--ground", default="#ffffff", help="the ground the marks sit on")
    m.add_argument(
        "--room", type=float, default=ROOM_LIGHT, help="room light, as a share of projector white"
    )
    t = sub.add_parser("script", help="print the speaker notes as a read-aloud script")
    t.add_argument("deck", type=pathlib.Path)
    t.add_argument("--wpm", type=int, default=140)
    args = ap.parse_args()

    if args.cmd == "render":
        return render(args.deck, args.out, args.renderer, args.dpi)
    if args.cmd == "pptx":
        return pptx_html(args.deck, args.out, args.images, args.editable)
    if args.cmd == "pdf":
        return pdf_html(args.deck, args.out)
    if args.cmd == "palette":
        return palette(args.colours, args.ground, args.room)
    if args.cmd == "script":
        code, out = script(args.deck, args.wpm)
        print(out, file=sys.stderr if code else sys.stdout)
        return code
    terms = tuple(t.strip() for t in args.jargon.split(",") if t.strip())
    found = check(
        args.deck,
        args.level,
        args.min_pt,
        args.dense_words,
        args.title_words,
        terms,
        args.backup_from,
        args.allow_dark,
    )
    print(args.deck)
    for finding in found:
        print(f"  {finding}")
    code, line = verdict(found)
    print(f"\n{line}")
    return code


if __name__ == "__main__":
    sys.exit(main())
