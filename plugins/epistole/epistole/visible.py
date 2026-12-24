"""The text a reader of a draft sees, so send_draft can hold it against the approved text.

A draft carries its text twice, as text/plain and as text/html, and Gmail shows the HTML. Both
are reduced to one form: paragraphs, with wrapping and spacing dropped, "> " for quoting, "- "
or "1. " for list items, "a | b" for the cells of a table row, "text <target>" for a link whose
text is not its target and "[image: alt <source>]" for an image.

The HTML is read by allow-list, and no browser is modelled. Every word in it is reported, shown
or not. A tag, attribute or style is accepted only if it leaves every word readable and in place
on its own, and also where a browser ignores it. What takes two of them to hide or join words
(a colour and a background, a small space between large words) is refused for the whole draft.
Anything else raises Unreadable, and the draft is not sent: a style sheet, a comment, unbalanced
markup, a size, colour or position outside the values below.
"""

from __future__ import annotations

import base64
import binascii
import quopri
import re
import unicodedata
from dataclasses import dataclass, field, replace
from email.message import EmailMessage
from html import unescape
from html.entities import html5
from html.parser import HTMLParser
from itertools import pairwise
from math import inf
from typing import NamedTuple


class Unreadable(ValueError):
    """The draft holds something whose effect on the reader is not known. plain is its plain
    part, when that much could be read."""

    plain: str | None = None


# Marks the HTML reader leaves in its text. They are private-use characters, which _clean
# refuses in any input, so they cannot be forged.
_BOLD, _END_BOLD, _SOURCE, _END_SOURCE = "\ue000\ue001\ue002\ue003"
_LINKED, _TO, _END_LINKED, _SPARE, _END_SPARE = "\ue004\ue005\ue006\ue007\ue008"
_SPLIT = "\ue009"  # a <wbr>
_ALL_MARKS = "".join(map(chr, range(0xE000, 0xE00A)))
_MARKS = re.compile(f"[{_ALL_MARKS}]")
_TARGET = re.compile(f"{_TO}[^{_END_LINKED}]*{_END_LINKED}")

# Characters no reader sees and that change no word: soft hyphen, zero-width space, word
# joiner, byte order mark.
_INVISIBLE = re.compile("[\u00ad\u200b\u2060\ufeff]")
# The spaces that show a plain gap, so each may stand for any other. U+1680 can show a dash and
# U+200A is too thin to part two words.
_GAPS = " \u00a0\u2002\u2003\u2004\u2005\u2007\u2009\u202f\u3000"
_JOINERS = "\u200c\u200d"  # they shape Persian and Indic letters and join emoji


def _clean(text: str) -> str:
    """TEXT without its invisible characters; a control, bidi or unassigned one is refused."""
    text = unicodedata.normalize("NFC", _INVISIBLE.sub("", text))
    for c in set(text):
        if c in "\t\n" or c in _JOINERS:
            continue
        if unicodedata.category(c) == "Zs" and c not in _GAPS:
            raise Unreadable(f"it holds a space that may not look like one (U+{ord(c):04X})")
        if unicodedata.category(c) in ("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"):
            raise Unreadable(f"it holds a hidden or control character (U+{ord(c):04X})")
    return text


# --- one form for plain text and rendered HTML ---

# ">" quotes a line even after spaces or in bold, as it looks to a reader.
_QUOTED = re.compile(rf"((?:[{_GAPS}\t{_ALL_MARKS}]*>)*)(.*)", re.DOTALL)


def canonical(text: str) -> str:
    """TEXT as quoted paragraphs, a blank line between them, each on one line."""
    return _paragraphs(_clean(text.replace("\r\n", "\n")))


def _paragraphs(text: str) -> str:
    """canonical() for text already clean, which may hold this module's marks."""
    paragraphs: list[tuple[int, list[str]]] = []
    current = None
    for line in text.split("\n"):
        m = _QUOTED.fullmatch(line)
        assert m  # both groups can be empty
        depth, words = m[1].count(">"), ("".join(_MARKS.findall(m[1])) + m[2]).split()
        shown = _MARKS.sub("", "".join(words))
        if not shown:
            current = None
        elif shown == "--":  # the line above a signature stands alone
            paragraphs.append((depth, words))
            current = None
        elif current == depth:
            paragraphs[-1][1].extend(words)
        else:
            paragraphs.append((depth, list(words)))
            current = depth
    text = "\n\n".join("> " * depth + " ".join(words) for depth, words in paragraphs)
    # A "--" that may be left out goes with the break below it, up to where its own line begins.
    spare = rf"^((?:> )*){_SPARE}--{_END_SPARE}(\n\n\1)"
    text = re.sub(spare, rf"\1{_SPARE}--\2{_END_SPARE}", text, flags=re.MULTILINE)
    return re.sub(r"<mailto:([^\s@:/?#<>]+@[^\s@:/?#<>]+)>", r"<\1>", text)


# --- the MIME parts ---

_CHARSETS = {"utf-8", "us-ascii", "iso-8859-1", "windows-1252"}
_BAD_QP = re.compile(rb"=(?![0-9A-Fa-f]{2}|[ \t]*\r?\n|\Z)")
_CONTAINERS = {"multipart/mixed", "multipart/alternative", "multipart/related"}


def _well_formed(part: EmailMessage) -> None:
    if part.defects:
        raise Unreadable(f"a MIME part is malformed ({type(part.defects[0]).__name__})")
    for name in ("Content-Type", "Content-Transfer-Encoding", "Content-Disposition"):
        values = part.get_all(name, [])
        if len(values) > 1 or any(getattr(v, "defects", ()) for v in values):
            raise Unreadable(f"a MIME part's {name} header cannot be read")


def _decode(part: EmailMessage) -> str:
    encoding = str(part.get("Content-Transfer-Encoding", "7bit")).strip().lower()
    if encoding in ("7bit", "8bit", "binary"):
        data = part.get_payload(decode=True)
        assert isinstance(data, bytes)
    else:
        stored = str(part.get_payload())
        if not stored.isascii():
            raise Unreadable(f"its {encoding[:40]} text is damaged")
        data = stored.encode("ascii")
    if encoding == "base64":
        try:
            data = base64.b64decode(b"".join(data.split()), validate=True)
        except binascii.Error:
            raise Unreadable("its base64 text is damaged") from None
    elif encoding == "quoted-printable":
        if _BAD_QP.search(data):
            raise Unreadable("its quoted-printable text is damaged")
        data = quopri.decodestring(data)
    elif encoding not in ("7bit", "8bit", "binary"):
        raise Unreadable(f"its text uses an unknown encoding ({encoding[:40]!r})")
    charset = part.get_content_charset("us-ascii")
    if charset not in _CHARSETS:
        raise Unreadable(f"its text uses an unknown character set ({charset[:40]!r})")
    if str(part.get_param("delsp", "")).lower() == "yes":
        raise Unreadable("its plain text joins words across lines (delsp)")
    try:
        return data.decode(charset).replace("\r\n", "\n")
    except UnicodeDecodeError:
        raise Unreadable(f"its text is not valid {charset}") from None


def _bodies(msg: EmailMessage) -> tuple[str, str]:
    """The plain text and the HTML, once the draft holds exactly one of each, as two versions
    of one message, and nothing else a reader could be shown but named attachments."""
    found: dict[str, list[EmailMessage]] = {"text/plain": [], "text/html": []}
    pairs = 0

    def visit(part: EmailMessage, parent: str, alternative: bool) -> None:
        nonlocal pairs
        _well_formed(part)
        kind = part.get_content_type()
        if part.get_content_maintype() == "multipart":
            if kind not in _CONTAINERS or (alternative and kind != "multipart/related"):
                raise Unreadable(f"it holds an unexpected {kind} part")
            pairs += kind == "multipart/alternative"
            if (part.preamble or "").strip() or (part.epilogue or "").strip():
                raise Unreadable("it holds text outside its MIME parts")
            children = list(part.iter_parts())
            if kind == "multipart/related" and (
                part.get_param("start") is not None or not children or children[0].get_filename()
            ):
                raise Unreadable("it does not say plainly which of its parts is shown")
            for child in children:
                assert isinstance(child, EmailMessage)
                visit(child, kind, alternative or kind == "multipart/alternative")
        elif part.get_filename():
            if parent == "multipart/alternative":
                raise Unreadable("an attachment is offered as another version of the text")
        elif kind in found and alternative and part.get_content_disposition() != "attachment":
            found[kind].append(part)
        elif kind in found and not alternative:
            raise Unreadable("it does not hold a plain and an HTML version of one text")
        else:
            raise Unreadable(f"it holds an unnamed {kind} part")

    visit(msg, "", False)
    plain, html = found["text/plain"], found["text/html"]
    if pairs != 1 or len(plain) != 1 or len(html) != 1:
        raise Unreadable(f"it holds {len(plain)} plain and {len(html)} HTML texts, not one of each")
    return _decode(plain[0]), _decode(html[0])


# --- colours and lengths ---

_Rgb = tuple[int, int, int]
MIN_CONTRAST = 2.0  # black on white is 21; pale grey #bbb on white is 1.9
_NAMED = {
    "aqua": "00ffff", "black": "000000", "blue": "0000ff", "cyan": "00ffff",
    "darkblue": "00008b", "darkgray": "a9a9a9", "darkgreen": "006400", "darkgrey": "a9a9a9",
    "darkred": "8b0000", "dimgray": "696969", "dimgrey": "696969", "fuchsia": "ff00ff",
    "gray": "808080", "green": "008000", "grey": "808080", "lightgray": "d3d3d3",
    "lightgrey": "d3d3d3", "lime": "00ff00", "magenta": "ff00ff", "maroon": "800000",
    "navy": "000080", "olive": "808000", "orange": "ffa500", "purple": "800080", "red": "ff0000",
    "silver": "c0c0c0", "steelblue": "4682b4", "teal": "008080", "white": "ffffff",
    "whitesmoke": "f5f5f5", "windowtext": "000000", "yellow": "ffff00",
}  # fmt: skip
_BLACK, _WHITE, _LINK = (0, 0, 0), (255, 255, 255), (0, 0, 238)
_HEX = re.compile(r"#([0-9a-f]{3}|[0-9a-f]{6})")
_RGB = re.compile(
    r"rgb\( ?([0-9]{1,3})(?: ?, ?([0-9]{1,3}) ?, ?([0-9]{1,3})| ([0-9]{1,3}) ([0-9]{1,3})) ?\)"
)


def _colour(value: str, attribute: bool = False) -> _Rgb | None:
    """An opaque colour, written so that every reader takes it for the same one."""
    value = value.lower()
    if not attribute and (m := _RGB.fullmatch(value)):
        r, g, b = (min(255, int(c)) for c in m.groups() if c is not None)
        return r, g, b
    m = _HEX.fullmatch(f"#{_NAMED[value]}" if value in _NAMED else value)
    if not m:
        return None
    digits = m[1] if len(m[1]) == 6 else "".join(c * 2 for c in m[1])
    r, g, b = (int(digits[i : i + 2], 16) for i in (0, 2, 4))
    return r, g, b


def _contrast(a: _Rgb, b: _Rgb) -> float:
    """The WCAG 2 contrast ratio."""

    def luminance(colour: _Rgb) -> float:
        r, g, b = (
            c / 255 / 12.92 if c / 255 <= 0.04045 else ((c / 255 + 0.055) / 1.055) ** 2.4
            for c in colour
        )
        return 0.2126 * r + 0.7152 * g + 0.0722 * b

    low, high = sorted((luminance(a), luminance(b)))
    return (high + 0.05) / (low + 0.05)


_LENGTH = re.compile(r"([0-9]{1,4}(?:\.[0-9]{1,6})?|\.[0-9]{1,6})(px|pt|pc|in|cm|mm|rem|em|ex|ch)")
_PX = {"px": 1.0, "pt": 4 / 3, "pc": 16.0, "in": 96.0, "cm": 37.8, "mm": 3.78, "rem": 16.0}


def _px(value: str) -> float | None:
    """A length in pixels, one that follows the font taken at 16 px; None for anything else."""
    if value == "0":
        return 0.0
    m = _LENGTH.fullmatch(value)
    if not m:
        return None
    return float(m[1]) * _PX.get(m[2], 16.0 if m[2] == "em" else 8.0)


# --- styles ---

MIN_TEXT_PX, MAX_TEXT_PX = 9.0, 48.0
MAX_MARGIN_PX = 48.0  # of one box; a browser indents a list or a quote by 40
MAX_INDENT_PX = 480.0  # of a box and all those around it
MAX_CELL_PX = 60.0  # the height of a cell, whose text may stand at its top or its bottom
_HEADING_SIZES = {"h1": 2.0, "h2": 1.5, "h3": 1.17, "h4": 1.0, "h5": 0.83, "h6": 0.67}
MIN_BREAK_PX = 8.0  # half a line: a gap this high between two lines parts two paragraphs
_FONT_PX = {
    "xx-small": 9.0, "x-small": 10.0, "small": 13.0, "medium": 16.0, "large": 18.0,
    "x-large": 24.0, "xx-large": 32.0,
}  # fmt: skip

# The values each property may take, on any element. Leaving one out only means a refusal.
_WORDS = {
    "background-attachment": "initial scroll",
    "background-clip": "initial border-box",
    "background-image": "initial none",
    "background-origin": "initial padding-box",
    "background-position": "initial",
    "background-repeat": "initial",
    "background-size": "initial",
    "border-collapse": "collapse separate",
    "box-sizing": "border-box content-box",
    "clear": "both left right none",
    "cursor": "pointer auto default text",
    "direction": "ltr",
    "float": "none",
    "font-feature-settings": "normal",
    "font-kerning": "auto normal",
    "font-optical-sizing": "auto",
    "font-size-adjust": "none",
    "font-stretch": "normal 100%",
    "font-style": "normal italic oblique",
    "font-variant": "normal",
    "font-variant-alternates": "normal initial",
    "font-variant-caps": "normal initial",
    "font-variant-east-asian": "normal initial",
    "font-variant-emoji": "normal initial",
    "font-variant-ligatures": "normal initial",
    "font-variant-numeric": "normal initial",
    "font-variant-position": "normal initial",
    "font-variation-settings": "normal",
    "font-weight": "normal bold bolder 100 200 300 400 500 600 700 800 900",
    "letter-spacing": "normal 0 0px",
    "line-break": "auto normal after-white-space",
    "opacity": "1",
    "orphans": "2 auto initial",
    "outline": "none",
    "overflow": "visible",
    "overflow-wrap": "normal break-word",
    "position": "static",
    "text-align": "left right center justify start end initial",
    "text-decoration-line": "none underline initial",
    "text-decoration-style": "solid initial",
    "text-decoration-thickness": "auto initial",
    "text-indent": "0 0px",
    "text-shadow": "none",
    "text-transform": "none",
    "unicode-bidi": "normal",
    "visibility": "visible",
    "white-space": "normal pre-wrap pre-line initial",
    "white-space-collapse": "collapse preserve",
    "widows": "2 auto initial",
    "word-break": "normal",
    "word-spacing": "normal 0 0px",
    "word-wrap": "normal break-word",
    "-webkit-nbsp-mode": "space",
    "-webkit-text-stroke-width": "0 0px",
}
_SIDES = ("-top", "-right", "-bottom", "-left")
# Text fonts, with the endings their families and Outlook's copies of them carry. Any other
# font could be one of symbols, or of blanks.
_FONT = re.compile(
    r"(?:inherit|initial|serif|sans-serif|monospace|cursive|system-ui|ui-sans-serif|ui-serif"
    r"|ui-monospace|-apple-system|blinkmacsystemfont|-webkit-standard|aptos|arial|avenir"
    r"|book antiqua|bookman old style|calibri|cambria|candara|cantarell|century|century gothic"
    r"|comic sans ms|consolas|constantia|corbel|courier|courier new|dejavu sans|fira sans"
    r"|franklin gothic|garamond|geneva|georgia|gill sans|google sans|helvetica|helveticaneue"
    r"|ibm plex sans|inter|lato|liberation sans|lucida console|lucida grande|lucida sans"
    r"|lucida sans unicode|malgun gothic|meiryo|menlo|merriweather|microsoft yahei|monaco"
    r"|montserrat|ms gothic|ms mincho|ms sans serif|noto sans|noto serif|nunito|open sans"
    r"|optima|oxygen|palatino|palatino linotype|pingfang sc|poppins|product sans|raleway"
    r"|roboto|roboto mono|segoe ui|sf mono|sf pro|sfmono-regular|simsun|source sans pro"
    r"|tahoma|times|times new roman|trebuchet ms|ubuntu|verdana|yu gothic|yu mincho)"
    r"(?: (?:light|regular|medium|semibold|bold|black|narrow|condensed|neue|display|text|ui"
    r"|unicode ms|mt|emoji|symbol))*(?:_embeddedfont|_msfontservice)?"
    r"|(?:apple|noto) color emoji"
)
# A quoted string or a colour function, holding nothing that could end a declaration.
_GROUP = re.compile(r"\"[^\"'();:]*\"|'[^\"'();:]*'|\brgb\([^\"'();:]*\)")


class _Way:
    """The direction of the text in an element with a dir attribute, up to the next one."""

    def __init__(self, kind: str) -> None:
        self.kind = kind
        self.letters = False  # it holds a right-to-left letter
        self.other = False  # it holds a line without one, or a table

    def check(self) -> None:
        """From right to left, a line of digits or English reads in another order."""
        if self.other and (self.kind == "rtl" or (self.kind == "auto" and self.letters)):
            raise Unreadable("its HTML sets left-to-right text from right to left")


@dataclass
class _Border:
    """The line on one side of a box; without a colour of its own it takes the text's."""

    width: float = 3.0
    style: str = "none"
    color: _Rgb = _BLACK

    def take(self, kind: str, word: str) -> bool:
        """Set the width, style or colour from a word of CSS, if it is one."""
        if kind == "width":
            size = 3.0 if word in ("medium", "initial") else _fixed_px(word)
            if size is None or size > 5:
                return False
            self.width = size
        elif kind == "style":
            if word not in ("none", "initial", "solid", "dotted", "dashed"):
                return False
            self.style = "none" if word == "initial" else word
        else:
            colour = _BLACK if word in ("currentcolor", "initial") else _colour(word)
            if colour is None:
                return False
            self.color = colour
        return True


@dataclass
class _Box:
    """An open element."""

    tag: str
    way: _Way
    block: bool = False
    keep_lines: bool = False
    in_cell: bool = False
    indent: float = 0.0
    margin: list[float] = field(default_factory=lambda: [0.0] * 4)
    padding: list[float] = field(default_factory=lambda: [0.0] * 4)
    painted: bool = False  # it has a background
    height: float = 0.0
    room: float = 0.0  # on its left
    em_room: bool = False  # which may follow the font
    children: int = 0
    number: int = 1  # the next item's, in an ordered list
    target: str | None = None  # a link's
    column: int = 0  # a cell's place, or in a row the place of the next one
    reached: int = 0  # a row's last column with text
    tallest: float = 0.0  # of a row's cells
    shows: bool = False  # it has words
    spacing: float = 0.0  # a table's, between its cells
    cell_padding: float = 0.0
    after: tuple[str, float] | None = None  # a row's last text so far, and the room after it
    due: tuple[str, float] | None = None  # the same, for a cell that has not shown text yet
    last: str = ""  # a cell's last text
    signs: str | None = None  # the quoting of a signature that has not shown text yet
    border: list[_Border] = field(default_factory=lambda: [_Border() for _ in range(4)])
    small: float = 16.0  # the least size its text can have, and the largest
    big: float = 16.0
    outer: tuple[float, float] = (16.0, 16.0)  # the same of the element around it
    low: float = 0.0  # the least its text is moved in from the left, and the most
    high: float = 0.0
    bars: int = 0  # lines down its side and those of the elements around it
    aligned: bool = False  # its text does not start at the left
    moved: bool = False  # nor does a block in it
    wide: bool = False  # a rule as wide as the page
    inline: bool = False  # a rule that text can stand beside
    barred: bool = False  # a quote with a line down its side
    raised: bool = False  # it says where its cells set their text
    grounds: set[_Rgb] = field(default_factory=lambda: {_WHITE})  # behind it and around it

    def edge(self, side: int) -> float:
        """How thick the line on that side is."""
        line = self.border[side]
        return 0.0 if line.style == "none" else line.width


def _bad_style(name: str, value: str) -> Unreadable:
    return Unreadable(f"its HTML has a style that could hide text ({name[:40]}: {value[:60]})")


class _Page:
    """What a whole draft declares. Colours and sizes are judged together, whichever element
    each stands on, so no inheritance needs to be worked out: every text colour must stand out
    from every background."""

    def __init__(self) -> None:
        self.text = {_BLACK}
        self.behind = {_WHITE}
        self.sizes = {16.0}
        self.line_heights: set[float] = set()  # in pixels, so a larger font inside overlaps
        self.line_shares: set[float] = set()  # of a font size, but likewise fixed
        self.line_ratios: set[float] = set()  # of each font size inside
        self.highlight = False  # an inline background, painted over the line above
        self.cell_gaps: set[float] = set()
        self.cell_edges: set[str] = set()  # where cells set their text: top, middle, bottom
        self.headings = {1.0}  # sizes relative to the text around them
        self.code = 1.0
        self.narrowest = 2 * MAX_INDENT_PX  # the least width a column is held to
        self.deepest = 0.0  # the largest indent of any text
        self.breaks = False  # a word too long for its column is broken in two
        self.blank_lines = 0  # the most in a row
        self.markers = 0.0  # the widest list marker, in font sizes per pixel of its room
        self.em_markers = 0.0  # the same, where the room follows the font
        self.longest = 0  # word, in characters
        self.blank_ems = 0.0  # the widest run of spaces, in font sizes
        # The quotes: how deep each is, whether a line marks it, its indent and its lines.
        self.quotes: list[tuple[int, bool, float, int]] = []
        # For the text at each depth, its largest indent and most lines.
        self.texts: dict[int, tuple[float, int]] = {}
        self.tall = False  # a cell with room to set its text higher or lower than the next
        self.cell_tops: set[float] = set()  # the padding above the text of each cell
        self.cell_bottoms: set[float] = set()  # and below it
        self.ruled = False  # a line drawn under or over text

    def check(self) -> None:
        for text in self.text:
            for behind in self.behind:
                if _contrast(text, behind) < MIN_CONTRAST:
                    raise Unreadable("its HTML has text too close to a background colour")
        largest = max(self.sizes) * max(self.headings)
        smallest = min(self.sizes) * min(self.headings) * self.code
        if smallest < MIN_TEXT_PX - 1:
            raise Unreadable("its HTML could set text too small to read")
        heights = self.line_heights | {share * smallest for share in self.line_shares}
        ratios = self.line_ratios | {height / largest for height in heights}
        if min(ratios, default=2) < (1.2 if self.highlight else 1 if self.ruled else 0.75):
            raise Unreadable("its HTML could set lines on top of each other (line-height)")
        if min(self.cell_gaps, default=99) < largest / 4:
            raise Unreadable("its HTML has table cells that touch, so two words read as one")
        em = min(1.0, min(self.sizes) * min(self.headings) * self.code / 16)
        if max(self.markers, self.em_markers / em) * max(self.sizes) > 1:
            raise Unreadable("its HTML cuts off the number of a list item")
        for depth, barred, left, bars in self.quotes:
            for less in range(depth):
                indent, lines = self.texts.get(less, (-inf, -1))
                if lines >= bars if barred else left - indent < 12:
                    raise Unreadable("its HTML has a <blockquote> that looks like the text by it")
        uneven = any(
            max(room, default=0) - min(room, default=0) > 16
            for room in (self.cell_tops, self.cell_bottoms)
        )
        mixed = {"top", "bottom"} <= self.cell_edges or (self.tall and len(self.cell_edges) > 1)
        if mixed or uneven:
            raise Unreadable("its HTML sets the cells of a table at different heights")
        # An indent may be in ems, which grow with the font.
        left = self.narrowest - self.deepest * max(1.0, largest / 16)
        if self.deepest > MAX_INDENT_PX or (self.breaks and left < self.longest * largest):
            raise Unreadable("its HTML has text pushed off the page")
        blank = self.blank_lines * largest * max(1.25, *ratios, 0)
        if blank > MAX_ROOM_PX or self.blank_ems * largest > MAX_INDENT_PX:
            raise Unreadable("its HTML pushes text far away with blank lines or spaces")

    def stand(self, depth: int, indent: float, bars: int) -> None:
        """Note where a line of text at this depth of quoting begins."""
        most, lines = self.texts.get(depth, (0.0, 0))
        self.texts[depth] = max(most, indent), max(lines, bars)

    def font(self, faces: str) -> bool:
        names = [n.strip().strip("\"'").strip() for n in faces.lower().split(",")]
        return all(_FONT.fullmatch(n) for n in names)

    def style(self, box: _Box, style: str) -> None:
        """Take in a style attribute, or refuse it."""
        plain = _GROUP.sub("", style)
        if re.search(r"[^\t\n -~]", style) or re.search(r"[\"'()\\{}@<>!]|/\*", plain):
            raise _bad_style("style", style)
        for declaration in filter(str.strip, style.split(";")):
            name, _, value = declaration.partition(":")
            name, value = name.strip().lower(), " ".join(value.lower().split())
            if not self._accepts(box, name, value):
                raise _bad_style(name, value)
        if box.tag in _INLINE and not box.block:
            # Spacing or a line inside a word splits it, and above it strikes out other words.
            if any(box.edge(k) for k in range(4)) or any(box.margin) or any(box.padding):
                raise _bad_style("spacing or border inside a line", style)
            self.highlight = self.highlight or box.painted
        self.ruled = self.ruled or bool(box.edge(0) or box.edge(2))

    def _accepts(self, box: _Box, name: str, value: str) -> bool:
        if name in _WORDS:
            if name.startswith("white-space"):
                box.keep_lines = value in ("pre-wrap", "pre-line", "preserve")
            self.breaks = self.breaks or value == "break-word"
            if name == "text-align":
                box.aligned = value in ("right", "center", "end")
            if name == "border-collapse" and value == "collapse":
                box.spacing = 0
            return value in _WORDS[name].split()
        if name == "color":
            return self._paint(self.text, value)
        if name in ("background", "background-color"):
            box.painted = True
            if colour := _colour(value):
                box.grounds.add(colour)
            return value in ("none", "transparent", "initial") or self._paint(self.behind, value)
        if name in ("text-decoration", "text-decoration-color"):
            words = _GROUP.sub("black", value).split()
            return all(w in ("none", "underline", "solid", "initial") or _colour(w) for w in words)
        if name == "font-family":
            return self.font(value)
        if name == "font-size":
            if value in ("inherit", "100%", "1em"):
                box.small, box.big = box.outer
                return True
            return self._sized(box, value)
        if name == "line-height":
            return self._line_height(value)
        if name.startswith(("margin", "padding", "border")):
            # Of these, "initial" stands only by itself, and only a margin can be "auto".
            words = value.split()
            if ("initial" in words and words[1:]) or ("auto" in words and name[0] != "m"):
                return False
        if name.startswith("margin"):
            if "auto" in value:
                box.high = inf
            return self._spacing(box.margin, name.removeprefix("margin"), value)
        if name.startswith("padding"):
            return self._spacing(box.padding, name.removeprefix("padding"), value)
        if name.startswith("border"):
            return self._border(box, name.removeprefix("border"), value)
        if name in ("width", "max-width", "height", "max-height"):
            return self._extent(box, name, value)
        if name == "display":
            return self._display(box, value)
        if name in ("list-style", "list-style-type"):
            marks = {"ul": ("disc", "circle", "square"), "ol": ("decimal",)}
            return value in marks.get(box.tag, ())
        if name == "vertical-align":
            cells = ("td", "th", "tr", "tbody", "thead", "img")
            self.cell_edges |= {value} if box.tag != "img" else set()
            return value == "baseline" or (
                box.tag in cells and value in ("top", "middle", "bottom")
            )
        return False

    def _paint(self, colours: set[_Rgb], value: str) -> bool:
        colour = _colour(value)
        if colour:
            colours.add(colour)
        return value == "inherit" or colour is not None

    def _sized(self, box: _Box, value: str) -> bool:
        size = _FONT_PX.get(value) or _fixed_px(value)
        if size is None or not MIN_TEXT_PX <= size <= MAX_TEXT_PX:
            return False
        self.sizes.add(size)
        box.small = box.big = size
        return True

    def _line_height(self, value: str) -> bool:
        if value in ("normal", "initial", "inherit"):
            return True
        if m := re.fullmatch(r"([0-9]{1,3}(?:\.[0-9]{1,6})?)(%?)", value):
            share = float(m[1]) / (100 if m[2] else 1)
            (self.line_shares if m[2] else self.line_ratios).add(share)
            return 1 <= share <= 3
        size = _fixed_px(value)
        if size is None or not MIN_TEXT_PX <= size <= MAX_TEXT_PX:
            return False
        self.line_heights.add(size)
        return True

    def _spacing(self, sides: list[float], side: str, value: str) -> bool:
        sizes = [0.0 if w in ("auto", "initial") else _px(w) for w in value.split()]
        found = [x for x in sizes if x is not None and x <= MAX_MARGIN_PX]
        if len(found) != len(sizes) or not 1 <= len(found) <= (1 if side else 4):
            return False
        if side:
            if side not in _SIDES:
                return False
            sides[_SIDES.index(side)] = found[0]
        else:
            top, right = found[0], found[1 % len(found)]
            sides[:] = [top, right, found[2] if len(found) > 2 else top, found[-1]]
            if len(found) in (1, 2, 3):
                sides[3] = right
        return True

    def _border(self, box: _Box, part: str, value: str) -> bool:
        """Thin lines round a block, a table or a cell, painted before any text is."""
        if part in ("-spacing", "-radius"):
            size = _fixed_px(value)
            if part == "-spacing" and size is not None:
                box.spacing = min(box.spacing, size)
            return size is not None and size <= 10
        m = re.fullmatch(r"(-top|-right|-bottom|-left)?(?:-(width|style|color))?", part)
        if not m:
            return False
        words = [w.replace("\0", " ") for w in _GROUP.sub(_whole, value).split()]
        sides = [_SIDES.index(m[1])] if m[1] else [0, 1, 2, 3]
        if m[2]:  # one word for each side, as for a margin
            if not 1 <= len(words) <= len(sides):
                return False
            each = (words * 4)[:4] if len(words) != 3 else [*words, words[1]]
            return all([box.border[side].take(m[2], each[k]) for k, side in enumerate(sides)])
        new = _Border()  # what it leaves out goes back to its first value
        kinds = ["width", "style", "color"]
        for word in [] if words == ["initial"] else words:
            kind = next((k for k in kinds if new.take(k, word)), None)
            if kind is None:
                return False
            kinds.remove(kind)
        for side in sides:
            box.border[side] = replace(new)
        return bool(words)

    def _extent(self, box: _Box, name: str, value: str) -> bool:
        """Only what cannot make text overflow its box: an image's or a table's size, which grow
        with their text, and a wide limit on a column."""
        if box.tag == "hr":
            box.wide = bool(re.fullmatch(r"9[0-9]%|100%", value))
            return name == "width" and (box.wide or value == "auto")
        if value in ("auto", "none", "100%"):
            return True
        size = _px(value)
        if size is None or size > 999:
            return False
        if box.tag == "img" or (name in ("width", "height") and box.tag in ("table", "td", "th")):
            box.height = size if name.endswith("height") else box.height
            return True
        wide = name.endswith("width") and box.tag in ("div", "table") and size >= 300
        self.narrowest = min(self.narrowest, size)
        return wide and not box.in_cell

    def _display(self, box: _Box, value: str) -> bool:
        if box.tag == "img":
            return value in ("inline", "inline-block", "block")
        if box.tag == "hr":
            box.inline = value == "inline-block"
            return value in ("inline-block", "block")
        if box.tag in _INLINE:
            box.block = value == "block"
            return value in ("inline", "block")
        return value == {"li": "list-item", "table": "table"}.get(
            box.tag, "block" if box.tag in _BLOCKS else ""
        )


_FONT_LENGTH = re.compile(r"(?<!r)em$|ex$|ch$")


def _fixed_px(value: str) -> float | None:
    """A length that does not follow the font around it."""
    return None if _FONT_LENGTH.search(value) else _px(value)


def _whole(m: re.Match[str]) -> str:
    """A colour function as one word."""
    return " ".join(m[0].split()).replace(" ", "\0")


# --- elements ---

_HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
_LISTS = {"ul", "ol"}
_SPACED = _HEADINGS | _LISTS | {"p", "blockquote"}  # with a margin above and below
_BLOCKS = _SPACED | {"div", "li", "center", "address", "table"}
_EMPHASIS = {"b", "strong", "i", "em"}
_CODE = {"code", "tt", "kbd", "samp"}
_INLINE = _EMPHASIS | _CODE | {"a", "span", "font", "u", "var", "cite"}
# Where each table element may stand; a browser moves anything else out of the table.
_TABLE = {
    "thead": {"table"},
    "tbody": {"table"},
    "tr": {"table", "thead", "tbody"},
    "td": {"tr"},
    "th": {"tr"},
}
_ROWS = {"table", "thead", "tbody", "tr"}
_VOID = {"br", "img", "hr", "meta", "wbr"}
MIN_SPLIT_CHARS = 20  # of a word that may break over two lines without a hyphen
_PAGE = {"html": {""}, "head": {"", "html"}, "body": {"", "html"}}
# The attributes each tag may carry. A browser ignores most of them elsewhere, so there they
# are refused rather than believed.
_ANYWHERE = {"class", "id", "style", "dir", "lang"}
_ATTRS = {
    "a": {"href", "target", "rel", "name", "tabindex"},
    "blockquote": {"type", "cite"},
    "body": {"link", "vlink"},
    "br": {"clear"},
    "div": {"align", "link", "vlink"},
    "font": {"color", "size", "face"},
    "hr": {"size", "width", "tabindex"},
    "img": {"src", "alt", "width", "height", "border"},
    "meta": {"charset", "http-equiv", "content"},
    "ol": {"start", "type"},
    "p": {"align"},
    "table": {"border", "cellpadding", "cellspacing", "width", "bgcolor", "role"},
    "td": {"width", "height", "bgcolor", "align", "valign", "colspan"},
    "th": {"width", "height", "bgcolor", "align", "valign", "colspan"},
    "tr": {"bgcolor", "align", "valign"},
    "ul": {"type"},
}
# The values of those that could move or hide text, or be read in more than one way.
_ATTR_VALUES = {
    "align": re.compile(r"left|right|center|justify", re.IGNORECASE),
    "border": re.compile(r"[0-5]"),
    "cellpadding": re.compile(r"[0-9]|[1-3][0-9]"),
    "cellspacing": re.compile(r"[0-9]|[1-3][0-9]"),
    "colspan": re.compile(r"[1-9]|1[0-9]"),
    "dir": re.compile(r"ltr|rtl|auto", re.IGNORECASE),
    "height": re.compile(r"[0-9]{1,3}"),
    "http-equiv": re.compile(r"content-type", re.IGNORECASE),
    "role": re.compile(r"presentation"),
    "size": re.compile(r"[1-7]"),
    "start": re.compile(r"[0-9]{1,6}"),
    "tabindex": re.compile(r"-?[0-9]"),
    "type": re.compile(r"1|cite|disc|circle|square"),
    "valign": re.compile(r"top|middle|bottom|baseline", re.IGNORECASE),
    "width": re.compile(r"[0-9]{1,3}|100%"),
}
_TYPES = {"ol": ("1",), "blockquote": ("cite",), "ul": ("disc", "circle", "square")}
MAX_DEPTH = 200
MAX_ROOM_PX = 2000  # that could be left empty before the next words
_SPACES = re.compile(r"[^\S\n]+")
# "&copy=" in an address: Python before 3.13 reads a sign there, and a browser does not.
_LOOSE_ENTITY = re.compile(r"&[a-zA-Z][a-zA-Z0-9]*(?![a-zA-Z0-9]);?")
_NUMBER = re.compile(r"&#(?:[0-9]+|[xX][0-9a-fA-F]+);?")
# What HTML and Python take for white space, or for the end of a name, in different ways.
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")
# A tag every browser and every Python reads alike: names in plain letters, a space before each
# attribute, one "=" and a value in quotes, or without any character that could end it early.
_TAG = re.compile(
    r"</[a-zA-Z][a-zA-Z0-9]*+[ \t\n]*+>|<[a-zA-Z][a-zA-Z0-9]*+(?:[ \t\n]++[a-zA-Z][a-zA-Z0-9:_.-]*+"
    r"(?:=(?:\"[^\"]*+\"|'[^']*+'|[^ \t\n\"'=<>`]++))?+)*+[ \t\n]*+/?+>"
)
_DOCTYPE = re.compile(r"\A\s*<!doctype html\b[^<>]*>", re.IGNORECASE)


def _address(value: str) -> str:
    """A link target or image source, on one line."""
    value = value.strip(" \t\n")
    if not value or _clean(value) != value or re.search(r"[\s<>]", value):
        raise Unreadable(f"its HTML has a link or image address that cannot be shown ({value!r})")
    return value


class _Reader(HTMLParser):
    """The lines a reader sees, with a mark on each side of emphasised text and of links."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.boxes = [_Box("", _Way("ltr"), block=True)]
        self.lines: list[str] = []
        self.line = ""
        self.gap = False  # a blank line is due before the next text
        self.space = 0.0  # pixels of padding between the last words and the next
        self.margin = 0.0  # the largest margin there; a browser does not add them up
        self.room = 0.0  # the same, with all that could be empty beside them
        self.drop = 0.0  # the part of it that is above or below
        self.blank_lines = 0  # since the last words
        self.word_size = self.thinnest = inf  # of the last word in the line, and after it
        self.blank = False  # the line holds a character that shows nothing but keeps it open
        self.item = ""  # a list item's marker, due before its first text
        self.closed = False  # </body> or </html> has passed
        self.isolated = self.letters = False  # an inline dir, a right-to-left letter
        self.page = _Page()

    # Lines

    def _quote(self) -> str:
        return "> " * self._depth()

    def _depth(self) -> int:
        return sum(b.tag == "blockquote" for b in self.boxes)

    def _write(self, text: str) -> None:
        """Add TEXT to the line, after whatever is due before the next words."""
        words = _MARKS.sub("", text).strip()
        if words:
            broken = self.gap or self.space + self.margin >= MIN_BREAK_PX
            for box in self.boxes:
                if box.signs is not None and (
                    broken or not self.lines or not self.lines[-1].strip("> ")
                ):
                    # Gmail's plain text sets a signature off with a "-- " line. The HTML does
                    # not show it unless it is written there, so a text may leave it out.
                    self.lines.append(f"{box.signs}{_SPARE}--{_END_SPARE}")
                box.signs = None
            beside = any(
                row.shows and not cell.shows and cell.tag in ("td", "th")
                for row, cell in pairwise(self.boxes)
            )
            parts = "".join(self._part(k, words) for k in range(len(self.boxes)))
            if broken and self.lines and not beside:
                self.lines.append("")
            self.gap, self.space, self.margin = False, 0.0, 0.0
            self.room = self.drop = 0.0
            self.blank_lines = 0
            start = len(self.line.rstrip(_BOLD + _LINKED))
            self.line = self.line[:start] + parts + self.item + self.line[start:]
            self.item = ""
        self.line += text

    def _part(self, k: int, words: str) -> str:
        """What parts a cell's text from that of the last one in its row that has any: a mark
        for each cell on the way, so an empty one keeps its place."""
        cell, row = self.boxes[k], self.boxes[k - 1]
        if cell.tag not in ("td", "th"):
            cell.shows = cell.shows or cell.tag != "tr"  # its cell says so below
            return ""
        cell.last = words
        if cell.due:
            before, room = cell.due
            if not before.startswith("[image: ") and not words.startswith("[image: "):
                self.page.cell_gaps.add(room + cell.padding[3])
            cell.due = None
        if cell.shows:
            return ""
        if cell.column and not row.shows:  # moved in by an empty cell
            self.page.stand(self._depth(), inf, 0)
        cell.shows = row.shows = True
        pipes, row.reached = cell.column - row.reached, cell.column
        return "| " * pipes

    def _end_line(self, forced: bool = False) -> None:
        """End the line. A block edge ends only a line that shows something; <br> always does."""
        forced = forced or self.blank
        self.blank, self.word_size, self.thinnest = False, inf, inf
        marks = "".join(_MARKS.findall(self.line))
        shown = _MARKS.sub("", self.line).strip(" \t\n")
        if (forced or shown) and not shown.strip():
            self.blank_lines += 1
            self.page.blank_lines = max(self.page.blank_lines, self.blank_lines)
            self._empty(0, 0)
        if shown:
            way = self.boxes[-1].way
            way.other = way.other or not _right_to_left(shown)
            way.check()
            for word in _MARKS.sub("", _TARGET.sub("", self.line)).split():
                if len(word) < MIN_SPLIT_CHARS:  # a longer one is an address, or reads as one
                    self.page.longest = max(self.page.longest, len(word))
            self.lines.append(self._quote() + self.line)
            self.line = ""
        elif forced:
            self.lines.append("")
            self.line = marks
        else:
            self.line = marks

    def _empty(self, beside: float, above: float) -> None:
        """Count room that shows no words. Text in a table row moves down with the emptiest of
        its cells, whether that stands before or after it, so a cell may hold little."""
        self.room += beside + above
        self.drop += above
        in_cell = any(b.tag in ("td", "th") for b in self.boxes)
        if self.room > MAX_ROOM_PX or (in_cell and self.drop > 4 * MAX_CELL_PX):
            raise Unreadable("its HTML pushes text far away from the rest")
        if in_cell and self.blank_lines > 3:
            raise Unreadable("its HTML pushes text far away with blank lines in a table")

    def _set_off(self, box: _Box, side: int) -> None:
        """Count the room above (0) or below (2) a block; a table row takes none."""
        if box.block:
            self.space += box.padding[side] + box.edge(side)
            self.margin = max(self.margin, box.margin[side])

    # Elements

    def _place(self, tag: str) -> None:
        """Refuse a tag a browser would move, close early or ignore where it stands."""
        parent, open_tags = self.boxes[-1], [b.tag for b in self.boxes]
        if self.closed:
            raise Unreadable("its HTML goes on after its end")
        ok = parent.tag not in _ROWS or tag in _TABLE
        if tag in _TABLE:
            ok = parent.tag in _TABLE[tag] and not (tag == "thead" and parent.children)
        elif tag in _PAGE:
            ok = parent.tag in _PAGE[tag] and not (self.lines or self.line.strip(" \t\n"))
        elif tag == "li" or parent.tag in _LISTS:
            ok = ok and parent.tag in _LISTS and tag in _LISTS | {"li"}
        elif tag == "meta":
            ok = parent.tag in ("", "html", "head")
        if parent.tag == "head":
            ok = tag == "meta"
        if (tag in _BLOCKS or tag == "hr") and "p" in open_tags:
            ok = False
        if tag in ("a", *_HEADINGS) and (_HEADINGS if tag != "a" else {"a"}) & set(open_tags):
            ok = False
        if len(open_tags) > MAX_DEPTH:
            ok = False
        if not ok:
            raise Unreadable(f"its HTML has a <{tag}> where a browser would not keep it")

    def _attributes(self, tag: str, attrs: list[tuple[str, str | None]]) -> dict[str, str]:
        out = {name: value or "" for name, value in attrs}
        if len(out) != len(attrs):
            raise Unreadable(f"its HTML repeats an attribute of <{tag}>")
        for name, value in out.items():
            known = name in _ANYWHERE | _ATTRS.get(tag, set()) or name.startswith("data-")
            known = known and (tag, name) != ("html", "style")  # it would change what a rem is
            if name == "type":
                known = value in _TYPES.get(tag, ())
            values = _ATTR_VALUES.get(name)
            if not known or (values and not values.fullmatch(value)):
                shown = f"{name[:40]}={value[:40]!r}"
                raise Unreadable(f"its HTML has <{tag} {shown}>, which can hide or move text")
        return out

    def _box(self, tag: str, a: dict[str, str]) -> _Box:
        parent, page = self.boxes[-1], self.page
        box = _Box(tag, parent.way, tag in _BLOCKS, parent.keep_lines)
        box.grounds = set(parent.grounds)
        if "bgcolor" in a and (ground := _colour(a["bgcolor"], attribute=True)):
            box.grounds.add(ground)
        box.in_cell = parent.in_cell or tag in ("td", "th")
        box.outer = parent.small, parent.big
        box.small, box.big = (size * _HEADING_SIZES.get(tag, 1.0) for size in box.outer)
        if tag == "table":  # without a doctype, a browser starts it at the page's size
            box.small, box.big = min(box.small, 16.0), max(box.big, 16.0)
        box.aligned = parent.aligned or tag in ("center", "th")
        box.moved = parent.moved or tag == "center"
        if "align" in a:
            box.aligned = a["align"].lower() in ("right", "center")
            box.moved = box.moved or box.aligned
        for name, colours in (
            ("color", page.text),
            ("link", page.text),
            ("vlink", page.text),
            ("bgcolor", page.behind),
        ):
            if name in a:
                colour = _colour(a[name], attribute=True)
                if colour is None:
                    raise Unreadable(
                        f"its HTML has a colour that cannot be read ({a[name][:40]!r})"
                    )
                colours.add(colour)
        if tag == "a" and "href" in a:
            page.text.add(_LINK)
        if "size" in a and tag == "font":
            box.small = box.big = (10.0, 13.0, 16.0, 18.0, 24.0, 32.0, 48.0)[int(a["size"]) - 1]
            page.sizes.add(box.big)
        if tag in _HEADINGS:
            page.headings.add(_HEADING_SIZES[tag])
        if tag in _CODE:
            page.code = 13 / 16
        if "face" in a and not page.font(a["face"]):
            raise Unreadable("its HTML uses a font that could show other letters")
        if "dir" in a:
            way = a["dir"].lower()
            if tag in _ROWS | _TABLE.keys() and way != "ltr":
                raise Unreadable("its HTML runs a table from right to left")
            if tag in _INLINE:
                self.isolated = True
            else:
                box.way = _Way(way)
        if tag == "table":
            parent.way.other = True
            box.spacing = float(a.get("cellspacing", 2))
            box.cell_padding = float(a.get("cellpadding", 1))
            box.border = [_Border(float(a.get("border", 0)), "solid") for _ in range(4)]
        elif tag in _TABLE:
            box.spacing, box.cell_padding = parent.spacing, parent.cell_padding
        if tag in ("td", "th"):
            box.padding = [box.cell_padding] * 4
            box.column = parent.column
            parent.column += int(a.get("colspan", 1))
            box.due = parent.after
        if tag in _SPACED and not (tag in _LISTS and parent.tag in _LISTS | {"li"}):
            box.margin[0] = box.margin[2] = 16.0
        if tag in _LISTS:
            box.padding[3] = 40.0
        if tag == "blockquote":
            box.margin[1] = box.margin[3] = 40.0
        if tag == "hr":
            box.margin[0] = box.margin[2] = 8.0
        box.number = int(a.get("start", "1")) if tag == "ol" else 1
        box.height = float(a.get("height", 0))
        if "style" in a:
            page.style(box, a["style"])
        if "valign" in a:
            page.cell_edges.add(a["valign"].lower())
        set_ = "valign" in a or "vertical-align" in a.get("style", "").lower()
        box.raised = set_ or (parent.raised and tag in _TABLE)
        if tag in ("td", "th"):
            page.cell_edges |= set() if box.raised else {"middle"}
            page.cell_tops.add(box.padding[0])
            page.cell_bottoms.add(box.padding[2])
            page.tall = page.tall or box.height > 40
        if tag == "hr" and box.margin[0] + box.margin[2] < MIN_BREAK_PX:
            raise Unreadable("its HTML has a rule with no room around it")
        if box.inline and not box.wide:
            raise Unreadable("its HTML has a rule that words can stand beside")
        if tag == "li" and box.way.kind != parent.way.kind:
            raise Unreadable("its HTML could cut off the marker of a right-to-left list item")
        if tag != "img" and box.height > MAX_CELL_PX:
            raise Unreadable("its HTML has a tall table cell, whose text could stand anywhere")
        sides = [m + p for m, p in zip(box.margin, box.padding, strict=True)]
        if tag == "blockquote":
            k = 1 if box.way.kind == "rtl" else 3
            seen = min(_contrast(box.border[k].color, ground) for ground in box.grounds) >= 1.2
            box.barred = seen and box.edge(k) >= 1
        if tag in _LISTS | {"blockquote"} and sides[3] < 16 and not box.barred:
            raise Unreadable(f"its HTML has a <{tag}> that does not look like one")
        moved = re.search("margin|padding", a.get("style", "").lower())
        if tag in _LISTS and box.way.kind != "ltr" and moved:
            raise Unreadable("its HTML could cut off the markers of a right-to-left list")
        box.room = sides[3]
        box.em_room = bool(re.search(r"[0-9.](?:em|ex|ch)\b", a.get("style", "").lower()))
        sides = [side + box.edge(k) for k, side in enumerate(sides)]
        left = sides[3] + (box.spacing if tag in ("td", "th") else 0)
        box.low = parent.low + left * (min(1.0, box.small / 16) if box.em_room else 1)
        box.high += parent.high + left * (max(1.0, box.big / 16) if box.em_room else 1)
        lined = box.barred if tag == "blockquote" else max(box.edge(1), box.edge(3)) >= 1
        box.bars = parent.bars + (lined and tag not in _TABLE.keys() | {"table"})
        if tag == "blockquote":
            page.quotes.append((self._depth() + 1, box.barred, box.low, box.bars))
        box.indent = parent.indent + sides[1] + sides[3]
        beside = sides[1] + sides[3]
        if tag in ("td", "th"):
            beside += float(a.get("width", "0").rstrip("%"))
        above = sides[0] + sides[2] + box.height + (14 if tag == "hr" else 0)
        self._empty(beside + 10 * box.block, above + box.spacing)
        return box

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag not in _VOID:  # a browser ignores the slash and leaves it open
            raise Unreadable(f"its HTML has a <{tag[:40]}/> that is never closed")
        self.handle_starttag(tag, attrs)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag not in _BLOCKS | _INLINE | _VOID | _TABLE.keys() | _PAGE.keys():
            raise Unreadable(f"its HTML has a <{tag[:40]}> tag, which cannot be shown as text")
        self._place(tag)
        a = self._attributes(tag, attrs)
        for name in _LOOSE_ENTITY.findall(self.get_starttag_text() or ""):
            whole = name.endswith(";") and name[1:] in html5
            if not whole and unescape(name) != name:
                raise Unreadable(f"its HTML has {name} in <{tag}>, which should be &amp;{name[1:]}")
        parent = self.boxes[-1]
        parent.children += 1
        box = self._box(tag, a)
        if tag in _VOID:
            self._void(tag, a)
            return
        if box.block or tag == "tr":
            self._end_line()
            self._set_off(box, 0)
        if tag == "tr":
            self.space += max(0.0, box.spacing - 2)
        if tag in ("td", "th"):
            if parent.shows:  # it stands beside the text before it, not below
                self.gap, self.space, self.margin = False, 0.0, 0.0
            self.space += _tall(box.padding[0], box.height)
        if tag in _BLOCKS and "gmail_signature" in a.get("class", "").split():
            box.signs = self._quote()
        self.boxes.append(box)
        if tag == "li":
            self.item += f"{parent.number}. " if parent.tag == "ol" else "- "
            digits = len(str(parent.number)) if parent.tag == "ol" else 1
            scale = max(_HEADING_SIZES.get(b.tag, 1.0) for b in self.boxes)
            marker = scale * (0.56 * digits + 0.28) / parent.room
            if parent.em_room:
                self.page.em_markers = max(self.page.em_markers, marker)
            else:
                self.page.markers = max(self.page.markers, marker)
            parent.number += 1
        if tag in _EMPHASIS:
            self._write(_BOLD)
        if tag == "a" and "href" in a:
            box.target = _address(a["href"])
            self._write(_LINKED)

    def _void(self, tag: str, a: dict[str, str]) -> None:
        if tag == "br":
            self._end_line(forced=True)
        elif tag == "hr":
            self._end_line()
            self.gap = True
        elif tag == "wbr":
            self._write(_SPLIT)
        elif tag == "img":
            source = _address(a.get("src", ""))
            if not re.match(r"(?:https?|cid):", source, re.IGNORECASE):
                raise Unreadable("its HTML has an image whose source cannot be shown")
            alt = " ".join(_clean(a.get("alt", "")).split())
            if re.search(r"[][<>]", alt):
                raise Unreadable("its HTML has an image whose text cannot be shown")
            self._write(" ")
            self._write(f"[image: {alt}".rstrip() + f"{_SOURCE} <{source}>{_END_SOURCE}]")
            self._write(" ")

    def handle_endtag(self, tag: str) -> None:
        box = self.boxes[-1]
        if tag != box.tag or len(self.boxes) == 1:
            raise Unreadable(f"its HTML has a </{tag[:40]}> that closes nothing")
        if box.target is not None:
            self._write(f"{_TO}{box.target}{_END_LINKED}")
        if tag in _EMPHASIS:
            self._write(_END_BOLD)
        if tag == "li" and self.item:
            self.line, self.item = self.item + self.line, ""  # an empty item shows its marker
        if tag in ("td", "th"):
            self._write(" ")
            self.space += _tall(box.padding[2], 0)
            row = self.boxes[-2]
            row.tallest = max(row.tallest, box.height + box.padding[0] + box.padding[2])
            if box.last:
                room = box.padding[1] + box.spacing
                self.boxes[-2].after = (box.last, room)
        if tag == "tr" and box.shows and box.column - 1 > box.reached:
            self.line += "| " * (box.column - 1 - box.reached)
        if tag == "table":
            self.space += max(0.0, box.spacing - 2)
        if tag in ("tr", "table") and not box.shows:
            self.space += box.tallest or box.height
        if box.block or tag == "tr":
            self._end_line()
            self._set_off(box, 2)
        box.way.check()
        self.boxes.pop()
        if tag in ("body", "html"):
            self.closed = True

    def handle_data(self, data: str) -> None:
        if "\u00ad" in data:
            raise Unreadable("its HTML has a soft hyphen, which shows where a line ends")
        if "\u200b" in data:  # like <wbr>
            raise Unreadable("its HTML has a zero-width space, which can join words")
        blank = bool(data.strip(" \t\n"))
        data = _clean(data)
        self.blank = self.blank or (blank and not data.strip(" \t\n"))
        box = self.boxes[-1]
        if data.strip():
            if self.closed or box.tag in _ROWS | _LISTS or box.tag in ("html", "head"):
                raise Unreadable("its HTML has text where a browser would move it")
            self.page.deepest = max(self.page.deepest, box.indent)
            if _right_to_left(data):
                self.letters = box.way.letters = True
        if box.keep_lines:
            first, *rest = data.split("\n")
            self._words(first, box)
            for piece in rest:
                self._end_line(forced=True)
                self._words(piece, box)
        else:
            self._words(re.sub(r"[ \t\n]+", " ", data), box)

    def _stand(self, text: str, box: _Box) -> None:
        """Note where a line begins, and refuse a quote whose first words do not stand by its
        line or at its indent."""
        back = box.way.kind == "rtl" or (box.way.kind == "auto" and _right_to_left(text))
        for quote in self.boxes:
            if quote.tag == "blockquote" and not quote.shows:
                far = quote.way.kind == "rtl" and not back and not box.aligned
                if far if quote.barred else box.aligned or back:
                    raise Unreadable("its HTML has a <blockquote> that does not look like one")
        lead = text if box.keep_lines else text.lstrip(" ")
        indent = box.high + _ems(lead[: len(lead) - len(lead.lstrip())]) * box.big
        if box.moved and not box.aligned:
            indent = inf
        if self.item:  # its marker tells it from a quote
            indent = 0.0
        self.page.stand(self._depth(), indent, box.bars)

    def _words(self, text: str, box: _Box) -> None:
        """Write text of one size. A space or a point much smaller than the words on both sides
        of it is easily missed."""
        before = _MARKS.sub("", self.line)
        if text.strip() and not before.strip():
            self._stand(before + text, box)
        for part in re.findall(r"[^\W_]+|[\W_]+", text):
            if not part[0].isalnum():
                thin = 0.75 if re.search("[\u2009\u202f]", part) else 1.0
                self.thinnest = min(self.thinnest, box.small * thin)
                continue
            if self.thinnest < min(self.word_size, box.big) / 2:
                raise Unreadable("its HTML has a space or a mark too small beside its words")
            self.word_size, self.thinnest = box.big, inf
        self._write(text)


def _refuse_splits(text: str) -> None:
    """Refuse a <wbr> that could part one word into two, or join two into one: a browser may
    end the line there, and drops a line break beside it."""
    if _SPLIT not in text:
        return
    text = _TARGET.sub("", text)
    for word in re.sub(f"[{_BOLD}-{_END_SPARE}]", "", text).split():
        long = len(word.replace(_SPLIT, "")) >= MIN_SPLIT_CHARS
        if _SPLIT in word and not (long and word == word.strip(_SPLIT)):
            raise Unreadable("its HTML has a <wbr> that could part a word or join two")


def _ems(spaces: str) -> float:
    """The width of a run of spaces, in font sizes, or a little more."""
    return sum(0.3 if c in " \u00a0" else 2.4 if c == "\t" else 1.0 for c in spaces)


def _tall(padding: float, height: float) -> float:
    """How far a cell sets its text off from the row above or below, past what a row does."""
    return max(0.0, padding - 8) + max(0.0, height - 40)


def _right_to_left(text: str) -> bool:
    return any(unicodedata.bidirectional(c) in ("R", "AL") for c in text)


def _spaces_outside(text: str) -> str:
    """Move spacing out of emphasis, and drop emphasis around nothing."""
    before = None
    while before != text:
        before = text
        text = re.sub(f"({_BOLD}+)(\\s+)", r"\2\1", text)
        text = re.sub(f"(?<!\\s)(\\s+)({_END_BOLD}+)", r"\2\1", text)
        text = text.replace(_BOLD + _END_BOLD, "")
    return text


# --- links ---

_LINK_TEXT = re.compile(
    f"{_LINKED}([^{_LINKED}-{_END_LINKED}]*){_TO}([^{_END_LINKED}]*){_END_LINKED}({_END_BOLD}*)"
)
_EMAIL = re.compile(r"[^\s@:/?#]+@[^\s@:/?#]+")
_OPENERS = "([{<\"'\u201c\u2018\u00ab" + _ALL_MARKS
_CLOSERS = ")]}>\"'\u201d\u2019\u00bb.,;:!?" + _ALL_MARKS


def _names(text: str, target: str) -> bool:
    """Whether TEXT spells out TARGET. A name alone stands for its https address."""
    if target.lower().startswith("mailto:"):
        return text in (target, target[7:]) and bool(_EMAIL.fullmatch(target[7:]))
    if re.fullmatch(r"https?://[^/?#]+/", target):
        target = target[:-1]
        text = text.removesuffix("/") if text.count("/") in (1, 3) else text
    bare = target.removeprefix("https://" if target.startswith("https://") else "tel:")
    named = text == bare and "@" not in bare and "://" not in bare
    return text == target or (named and bool(re.search(r"[.\d]", bare)))


def _stands_apart(text: str, start: int, end: int) -> bool:
    """Whether TEXT[START:END] is a word by itself, but for punctuation around it."""
    while start and text[start - 1] in _OPENERS:
        start -= 1
    while end < len(text) and text[end] in _CLOSERS:
        end += 1
    return (not start or text[start - 1].isspace()) and (end == len(text) or text[end].isspace())


def _links(text: str) -> str:
    """Write each link's target after its text. Where the text alone, standing apart, spells the
    target out, the target is marked as one the approved text may leave out."""

    def shown(m: re.Match[str]) -> str:
        words = m[1].strip()
        lead = m[1][: len(m[1]) - len(m[1].lstrip())]
        trail = m[1][len(lead) + len(words) :]
        target = m[2]
        spare = _names(_MARKS.sub("", words), target) and _stands_apart(
            text, m.start(1) + len(lead), m.end(1) - len(trail) if trail else m.end()
        )
        if target.lower().startswith("mailto:") and _EMAIL.fullmatch(target[7:]):
            target = target[7:]
        target = f" <{target}>"
        target = f"{_SPARE}{target}{_END_SPARE}" if spare else target
        return f"{lead}{words}{m[3]}{target}{trail}"

    return _LINK_TEXT.sub(shown, text)


def _render(html: str) -> str:
    """HTML as marked lines; raises Unreadable for anything not known to be harmless."""
    html = _DOCTYPE.sub("", html.replace("\r\n", "\n"), count=1)
    if _CONTROL.search(html):
        raise Unreadable("its HTML holds a control character")
    if any(not unescape(number) for number in _NUMBER.findall(html)):  # Python drops these
        raise Unreadable("its HTML holds a control character")
    if re.search(r"<[!?]", html):
        raise Unreadable("its HTML has a comment or declaration, which readers do not see")
    if "<" in _TAG.sub("", html):
        raise Unreadable("its HTML has a tag that programs read in different ways")
    reader = _Reader()
    reader.feed(html)
    if "<" in reader.rawdata:  # what the parser has not consumed, before close() guesses at it
        raise Unreadable("its HTML ends inside a tag")
    reader.close()
    if len(reader.boxes) > 1 and not reader.closed:
        raise Unreadable(f"its HTML never closes <{reader.boxes[-1].tag}>")
    reader._end_line()
    text = "\n".join(reader.lines) + reader.line
    _refuse_splits(text)
    text = text.replace(_SPLIT, "")
    reader.page.blank_ems = max(map(_ems, _SPACES.findall(_MARKS.sub("", text))), default=0.0)
    reader.page.check()
    if reader.isolated and reader.letters:
        raise Unreadable("its HTML sets the direction of single words")
    return _links(_spaces_outside(text))


def _unmarked(text: str) -> str:
    return _MARKS.sub("", re.sub(f"{_SPARE}[^{_END_SPARE}]*{_END_SPARE}", "", text))


def html_text(html: str) -> str:
    """HTML as the plain text that stands for it, line by line."""
    text = "\n".join(" ".join(line.split()) for line in _unmarked(_render(html)).split("\n"))
    return re.sub(r"\n{3,}", "\n\n", text).strip()


# --- the comparison ---


def _parting(text: str, seen: str, plain_part: bool) -> tuple[int, int] | None:
    """Where TEXT, in canonical form, first departs from SEEN, the marked text the HTML shows,
    as a place in each; None if it says the same.

    Gmail writes bold and italic text as *text* or _text_ in the plain part it derives, so a
    pair of those is accepted around text the HTML emphasises, and nowhere else. It also writes
    an image as "[image: alt]", so the plain part, but not the approved text, may leave out the
    image's source. Both may leave out a link target that the link's own text spells out."""
    i = j = 0
    open_: list[str] = []  # for each emphasis we are in, its mark in TEXT, or ""

    def word(k: int) -> bool:
        return 0 <= k < len(text) and text[k].isalnum()

    while i < len(seen):
        c, here = seen[i], text[j : j + 1]
        after = seen[i + 1 : i + 2]
        if c == _BOLD:
            k = i + 1
            while seen[k : k + 1] == _BOLD:
                k += 1
            starts = here in ("*", "_") and here != seen[k : k + 1] and not word(j - 1)
            open_.append(here if starts else "")
            j += starts
        elif c == _END_BOLD:
            mark = open_.pop() if open_ else ""
            spaced = here == after == " " and text[j + 1 : j + 2] == mark
            if mark and plain_part and spaced:
                j, i = j + 2, i + 1  # "*Note: *text", with the space inside
            elif mark:
                if here != mark or word(j + 1):
                    return j, i
                j += 1
        elif c in (_SOURCE, _SPARE):
            end = seen.index(_END_SOURCE if c == _SOURCE else _END_SPARE, i)
            source = seen[i + 1 : end]
            if text.startswith(source, j):
                j += len(source)
            elif c == _SOURCE and not plain_part:
                return j, i
            i = end
        elif c == here:
            j += 1
        elif c.isspace() and open_ and open_[-1] and here == open_[-1]:
            # Emphasis over two lines is closed on the first and opened again on the second.
            gap = re.compile(r"\s+").match(seen, i)
            assert gap
            again = f"{here}{gap[0]}{here}"
            if not text.startswith(again, j):
                return j, i
            j, i = j + len(again), gap.end() - 1
        else:
            return j, i
        i += 1
    return None if j == len(text) else (j, i)


def _around(text: str, at: int, width: int = 40) -> str:
    """The text on either side of a place, with any letter that is not ASCII spelled out."""
    near = _unmarked(text[:at])[-width // 2 :] + _unmarked(text[at:])[:width]
    return repr(near) if near.isascii() else ascii(near)


class Text(NamedTuple):
    """A draft's text: the plain part as stored, and what the HTML part shows, marked."""

    plain: str
    seen: str

    @property
    def shown(self) -> str:
        """The HTML part's text, for a person to read."""
        return _unmarked(self.seen)

    def says(self, text: str) -> bool:
        """Whether TEXT is what the HTML part shows."""
        return _parting(canonical(text), self.seen, plain_part=False) is None

    def agrees(self) -> bool:
        """Whether the plain part says what the HTML part shows."""
        return _parting(canonical(self.plain), self.seen, plain_part=True) is None

    def difference(self, approved: str | None = None) -> str:
        """Where the HTML first departs from APPROVED, or from the plain part."""
        text = canonical(self.plain if approved is None else approved)
        j, i = _parting(text, self.seen, plain_part=approved is None) or (0, 0)
        name = "plain text" if approved is None else "approved"
        return f"{name} {_around(text, j)}, HTML {_around(self.seen, i)}"


def read(msg: EmailMessage) -> Text:
    """The text of a draft, or Unreadable."""
    plain, html = _bodies(msg)
    try:
        canonical(plain)  # refuses a character that cannot be shown
        seen = _spaces_outside(_paragraphs(_render(html)))
    except Unreadable as exc:
        exc.plain = plain.rstrip()
        raise
    return Text(plain.rstrip(), re.sub(" {2,}", " ", seen))
