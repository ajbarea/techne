"""The text a reader of a draft sees, so send_draft can hold it against the approved text.

A draft carries its text twice, as text/plain and as text/html, and Gmail shows the HTML. Both
are reduced to one form: paragraphs, with wrapping and spacing dropped, "> " for quoting, "- "
or "1. " for list items, "text <target>" for a link and "[image: alt <source>]" for an image.

The HTML is read by allow-list. Every word in it is reported, shown or not, and anything that
could hide, reorder or restyle words so that a reader sees something else raises Unreadable: a
tag, attribute or style not known to be harmless, a style sheet, a comment, unbalanced markup,
text too small or too close to its background. Unreadable means the draft is not sent.
"""

from __future__ import annotations

import base64
import binascii
import quopri
import re
import unicodedata
from dataclasses import dataclass, replace
from email.message import EmailMessage
from html.parser import HTMLParser
from typing import NamedTuple


class Unreadable(ValueError):
    """The draft holds something whose effect on the reader is not known. plain is its plain
    part, when that much could be read."""

    plain: str | None = None


# Marks the HTML reader leaves in its text. They are private-use characters, which _clean
# refuses in any input, so they cannot be forged.
_BOLD, _END_BOLD, _SOURCE, _END_SOURCE = "\ue000\ue001\ue002\ue003"
_MARKS = re.compile("[\ue000-\ue003]")

# Characters no reader sees and that change no word: soft hyphen, zero-width space, word
# joiner, byte order mark.
_INVISIBLE = re.compile("[\u00ad\u200b\u2060\ufeff]")
_JOINERS = "\u200c\u200d"  # they shape Persian and Indic letters and join emoji


def _clean(text: str) -> str:
    """TEXT without its invisible characters; a control, bidi or unassigned one is refused."""
    text = _INVISIBLE.sub("", text)
    for c in set(text):
        if c in "\t\n" or c in _JOINERS:
            continue
        if unicodedata.category(c) in ("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"):
            raise Unreadable(f"it holds a hidden or control character (U+{ord(c):04X})")
    return unicodedata.normalize("NFC", text)


# --- one form for plain text and rendered HTML ---

_QUOTED = re.compile(r"((?:>[ \t]?)*)(.*)", re.DOTALL)
_TARGET = re.compile(r"(\S+) <([^<>\s]+)>")
_OPENERS = "([{<\"'«“*_:;,"


def _bare_target(target: str) -> str:
    return target[7:] if target.lower().startswith("mailto:") else target


def _names(text: str, target: str) -> bool:
    """Whether TEXT, as a reader sees it, already ends by spelling out TARGET."""
    for shown in (target, target.removesuffix("/")):
        for form in (shown, re.sub(r"^(?:https?://|tel:)", "", shown)):
            head = text.removesuffix(form)
            if form and head != text and not head.strip(_OPENERS):
                return True
    return False


def _drop_named(m: re.Match[str]) -> str:
    target = _bare_target(m[2])
    return m[1] if _names(m[1], target) else f"{m[1]} <{target}>"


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
        depth, words = m[1].count(">"), m[2].split()
        if not _MARKS.sub("", "".join(words)):
            current = None
        elif words == ["--"]:  # the line above a signature stands alone
            paragraphs.append((depth, words))
            current = None
        elif current == depth:
            paragraphs[-1][1].extend(words)
        else:
            paragraphs.append((depth, list(words)))
            current = depth
    joined = "\n\n".join("> " * depth + " ".join(words) for depth, words in paragraphs)
    return _TARGET.sub(_drop_named, joined)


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

_Rgb = tuple[float, float, float]
_WHITE: _Rgb = (255, 255, 255)
_BLACK: _Rgb = (0, 0, 0)
_LINK_BLUE: _Rgb = (0, 0, 238)
MIN_CONTRAST = 2.0  # black on white is 21; pale grey #bbb on white is 1.9
MIN_TEXT_PX = 6.0
MAX_TEXT_PX = 100.0
MAX_INDENT_PX = 400.0

_NAMED = {
    "aqua": "0ff", "black": "000", "blue": "00f", "cyan": "0ff", "darkblue": "00008b",
    "darkgray": "a9a9a9", "darkgreen": "006400", "darkgrey": "a9a9a9", "darkred": "8b0000",
    "dimgray": "696969", "dimgrey": "696969", "fuchsia": "f0f", "gray": "808080",
    "green": "008000", "grey": "808080", "lightgray": "d3d3d3", "lightgrey": "d3d3d3",
    "lime": "0f0", "magenta": "f0f", "maroon": "800000", "navy": "000080", "olive": "808000",
    "orange": "ffa500", "purple": "800080", "red": "f00", "silver": "c0c0c0", "teal": "008080",
    "white": "fff", "whitesmoke": "f5f5f5", "windowtext": "000", "yellow": "ff0",
}  # fmt: skip
_HEX = re.compile(r"#?([0-9a-f]{3}|[0-9a-f]{6})")
_RGB = re.compile(r"rgba?\(\s*(\d+)[\s,]+(\d+)[\s,]+(\d+)(?:\s*[,/]\s*(\d*\.?\d+))?\s*\)")


def _over(value: str, behind: _Rgb) -> _Rgb:
    """The colour VALUE makes when painted over BEHIND."""
    value = value.strip().lower()
    if value == "transparent":
        return behind
    if m := _RGB.fullmatch(value):
        alpha = min(1.0, float(m[4])) if m[4] else 1.0
        r, g, b = (
            alpha * min(255, int(c)) + (1 - alpha) * under
            for c, under in zip(m.groups()[:3], behind, strict=True)
        )
        return r, g, b
    m = _HEX.fullmatch(_NAMED.get(value, value))
    if not m or (value not in _NAMED and not value.startswith("#")):
        raise Unreadable(f"its HTML uses a colour that cannot be read ({value[:40]!r})")
    digits = m[1] if len(m[1]) == 6 else "".join(c * 2 for c in m[1])
    r, g, b = (int(digits[i : i + 2], 16) for i in (0, 2, 4))
    return r, g, b


def _luminance(colour: _Rgb) -> float:
    """WCAG 2 relative luminance."""
    r, g, b = (
        c / 255 / 12.92 if c / 255 <= 0.04045 else ((c / 255 + 0.055) / 1.055) ** 2.4
        for c in colour
    )
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _contrast(a: _Rgb, b: _Rgb) -> float:
    low, high = sorted((_luminance(a), _luminance(b)))
    return (high + 0.05) / (low + 0.05)


_LENGTH = re.compile(r"(-?\d*\.?\d+)(px|pt|em|rem|ex|ch|%)?")
_PX = {"px": 1.0, "pt": 4 / 3, "rem": 16.0}
_OF_FONT = {"em": 1.0, "ex": 0.5, "ch": 0.5}


def _px(value: str, font: float, whole: float) -> float | None:
    """VALUE in pixels, a percentage taken of WHOLE; None when it is not a plain length."""
    m = _LENGTH.fullmatch(value)
    if not m or (not m[2] and float(m[1]) != 0):
        return None
    number, unit = float(m[1]), m[2] or "px"
    if unit == "%":
        return number / 100 * whole
    return number * (_PX[unit] if unit in _PX else _OF_FONT[unit] * font)


# --- styles ---

# Properties that cannot take a word away from the reader, whatever their value.
_HARMLESS = re.compile(
    r"border(?:-(?:top|right|bottom|left))?(?:-(?:width|style|color|radius))?"
    r"|border-(?:top|bottom)-(?:left|right)-radius|border-(?:collapse|spacing|image)"
    r"|min-(?:width|height)|box-sizing|clear|cursor|caret-color|orphans|widows"
    r"|font-(?:style|weight|stretch|kerning|optical-sizing|variant(?:-[a-z-]+)?)"
    r"|hyphens|line-break|list-style-position|overflow-wrap|tab-size|text-align(?:-last)?"
    r"|text-underline-offset|text-wrap(?:-(?:mode|style))?|word-break|word-wrap"
)
_OFF = {"normal", "none", "initial", "auto"}
# Properties that are harmless only with one of these values.
_ONLY = {
    "background-attachment": {"initial", "scroll"},
    "background-clip": {"initial", "border-box"},
    "background-image": {"initial", "none"},
    "background-origin": {"initial", "padding-box"},
    "background-position": {"initial"},
    "background-repeat": {"initial"},
    "background-size": {"initial"},
    "font-feature-settings": _OFF,
    "font-language-override": _OFF,
    "font-size-adjust": _OFF,
    "font-variation-settings": _OFF,
    "opacity": {"1"},
    "overflow": {"visible"},
    "position": {"static"},
    "text-decoration-line": {"none", "underline", "initial"},
    "text-decoration-style": {"solid", "initial", "dotted", "dashed", "double"},
    "text-decoration-thickness": _OFF,
    "text-shadow": {"none"},
    "text-transform": {"none"},
    "unicode-bidi": {"normal", "isolate"},
    "vertical-align": {
        "baseline", "top", "middle", "bottom", "text-top", "text-bottom", "initial",
    },
    "visibility": {"visible"},
    "-webkit-text-stroke-width": {"0px", "0"},
}  # fmt: skip
_WHITE_SPACE = {
    "normal": False, "nowrap": False, "initial": False, "collapse": False,
    "pre": True, "pre-wrap": True, "pre-line": True, "break-spaces": True, "preserve": True,
}  # fmt: skip
_FONT_PX = {
    "xx-small": 9.0, "x-small": 10.0, "small": 13.0, "medium": 16.0, "large": 18.0,
    "x-large": 24.0, "xx-large": 32.0, "xxx-large": 48.0, "initial": 16.0,
}  # fmt: skip
_SYMBOL_FONT = re.compile(r"[a-z]+dings|dingbats|barcode|(?:^|,)\s*[\"']?symbol", re.IGNORECASE)
_BACKGROUND_WORDS = {"none", "repeat", "scroll", "0%", "0px", "0", "initial"}
_TOKEN = re.compile(r"[a-z-]+\([^()]*\)|[^\s()]+")
_BAD_STYLE = re.compile(
    r"[\\{}@<>!]|/\*|(?:url|var|expression|image|attr|calc)\s*\(", re.IGNORECASE
)


@dataclass
class _Box:
    """An open element, with what it passes on to the text inside it."""

    tag: str
    colour: _Rgb = _BLACK
    behind: _Rgb = _WHITE
    font: float = 13.0
    indent: float = 0.0
    keep_lines: bool = False
    rtl: bool = False
    block: bool = False
    children: int = 0
    number: int = 1  # the next item's, in an ordered list
    target: str | None = None  # a link's
    tight: bool = False  # inline-block, whose edges swallow spaces
    began: tuple[int, int] = (0, 0)  # lines, and characters on the last, when it opened


def _bad_style(name: str, value: str) -> Unreadable:
    return Unreadable(f"its HTML has a style that could hide text ({name[:40]}: {value[:60]})")


def _spacing(box: _Box, name: str, value: str) -> None:
    """Margins, padding and indents: never negative, and never far enough to leave the page."""
    widths = [0.0 if v == "auto" else _px(v, box.font, 600) for v in value.split()]
    if not 1 <= len(widths) <= 4 or any(w is None or w < 0 for w in widths):
        raise _bad_style(name, value)
    if not name.endswith(("-top", "-bottom")):
        box.indent += max(w for w in widths if w is not None)


def _font_size(box: _Box, parent: _Box, value: str) -> None:
    scale = {"smaller": 0.83, "larger": 1.2, "inherit": 1.0}.get(value)
    size = _FONT_PX.get(value) or (
        scale * parent.font if scale else _px(value, parent.font, parent.font)
    )
    if size is None:
        raise _bad_style("font-size", value)
    box.font = size


def _display(box: _Box, value: str) -> None:
    if box.tag in _BLOCKS:
        ok = value == {"li": "list-item", "table": "table"}.get(box.tag, "block")
    elif box.tag in _TABLE:
        ok = False
    else:
        ok = value in ("inline", "inline-block", "block", "initial")
        box.block = value == "block"
        box.tight = value == "inline-block" and box.tag != "img"
    if not ok:
        raise _bad_style("display", value)


def _line_height(box: _Box, value: str) -> bool:
    if value in ("normal", "initial", "inherit"):
        return True
    if re.fullmatch(r"\d*\.?\d+", value):
        return float(value) >= 0.8
    height = _px(value, box.font, box.font)
    return height is not None and height >= 8


def _size(box: _Box, name: str, value: str) -> bool:
    """Whether a width or height leaves room for the text: text that overflows its box is drawn
    under or over what follows. Images, rules and table cells hold no such text or grow."""
    if box.tag in ("img", "hr", "table", *_TABLE) or value in ("auto", "none", "initial"):
        return True
    size = _px(value, box.font, 600)
    return name.endswith("width") and size is not None and size >= 40


def _border(value: str) -> bool:
    return all((_px(v, 16, 0) or 0) <= 20 for v in value.split())


def _declare(box: _Box, parent: _Box, name: str, value: str) -> None:
    """Apply one CSS declaration, or refuse it."""
    ok = True
    if name in _ONLY:
        ok = value in _ONLY[name]
    elif name in ("color", "background-color"):
        field = "colour" if name == "color" else "behind"
        if value == "inherit":
            setattr(box, field, getattr(parent, field))
        elif name == "color":
            box.colour = _over(value, box.behind)
        else:
            box.behind = parent.behind if value == "initial" else _over(value, parent.behind)
    elif name == "background":
        colours = [t for t in _TOKEN.findall(value) if t not in _BACKGROUND_WORDS]
        ok = len(colours) <= 1
        box.behind = _over(colours[0], parent.behind) if colours else parent.behind
    elif name == "font-size":
        _font_size(box, parent, value)
    elif name == "font-family":
        ok = not _SYMBOL_FONT.search(value)
    elif name == "text-decoration":
        for word in _TOKEN.findall(value):
            if word not in ("none", "underline", "solid", "initial", "inherit"):
                _over(word, _WHITE)  # a colour, or refused: line-through strikes words out
    elif name == "text-decoration-color":
        ok = value == "initial" or bool(_over(value, _WHITE))
    elif re.fullmatch(r"(?:margin|padding)(?:-(?:top|right|bottom|left))?|text-indent", name):
        _spacing(box, name, value)
    elif name in ("letter-spacing", "word-spacing"):
        gap = 0.0 if value in ("normal", "initial") else _px(value, box.font, 0)
        ok = gap is not None and 0 <= gap <= 10
    elif name == "line-height":
        ok = _line_height(box, value)
    elif name in ("white-space", "white-space-collapse"):
        ok = value in _WHITE_SPACE
        box.keep_lines = _WHITE_SPACE.get(value, False)
    elif name in ("width", "max-width", "height", "max-height"):
        ok = _size(box, name, value)
    elif name == "display":
        _display(box, value)
    elif name == "float":
        ok = value == "none" or (box.tag == "img" and value in ("left", "right"))
    elif name == "direction":
        ok = value in ("ltr", "rtl")
        box.rtl = value == "rtl"
    elif name in ("list-style", "list-style-type"):
        bullets = {"ul": ("disc", "circle", "square"), "ol": ("decimal",)}
        ok = value in bullets.get(box.tag, ())
    else:
        ok = bool(_HARMLESS.fullmatch(name)) and (name[:6] != "border" or _border(value))
    if not ok:
        raise _bad_style(name, value)


def _style(box: _Box, parent: _Box, style: str) -> None:
    if _BAD_STYLE.search(style):
        raise _bad_style("style", style)
    seen: set[str] = set()
    pairs = []
    for declaration in filter(str.strip, style.split(";")):
        name, colon, value = declaration.partition(":")
        name, value = name.strip().lower(), " ".join(value.lower().split())
        if not colon or not value or name in seen:
            raise _bad_style(name, value)
        seen.add(name)
        pairs.append((name, value))
    if {"background", "background-color"} <= seen:
        raise _bad_style("background", style)  # the later one wins
    # A colour is painted over its own background, and an em is the element's own font size,
    # whichever order they are written in.
    first = ("font-size", "background", "background-color")
    for name, value in sorted(pairs, key=lambda p: first.index(p[0]) if p[0] in first else 9):
        _declare(box, parent, name, value)


# --- elements ---

_PARAGRAPHS = {"p", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "pre"}
_HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
_BLOCKS = _PARAGRAPHS | {"div", "li", "blockquote", "center", "address", "table"}
_EMPHASIS = {"b", "strong", "i", "em"}
_INLINE = _EMPHASIS | {"a", "span", "font", "u", "small", "big", "code", "tt", "kbd", "samp",
                       "var", "cite", "abbr"}  # fmt: skip
# Where each table element may stand; a browser moves anything else out of the table.
_TABLE = {
    "thead": {"table"},
    "tbody": {"table"},
    "tr": {"table", "thead", "tbody"},
    "td": {"tr"},
    "th": {"tr"},
}
_ROWS = {"table", "thead", "tbody", "tr"}
_VOID = {"br", "img", "hr", "meta"}
_PAGE = {"html": {""}, "head": {"", "html"}, "body": {"", "html"}}
_ATTRS = {
    "align", "alt", "aria-hidden", "bgcolor", "border", "cellpadding", "cellspacing", "charset",
    "class", "clear", "color", "colspan", "content", "dir", "face", "height", "href",
    "http-equiv", "id", "lang", "name", "rel", "role", "rowspan", "size", "src", "start",
    "style", "tabindex", "target", "type", "valign", "width",
}  # fmt: skip
_DOCTYPE = re.compile(r"\A\s*<!doctype html\b[^<>]*>", re.IGNORECASE)


def _address(value: str) -> str:
    """A link target or image source, on one line."""
    value = _clean(value).strip()
    if not value or re.search(r"[\s<>]", value):
        raise Unreadable(f"its HTML has a link or image address that cannot be shown ({value!r})")
    return value


class _Reader(HTMLParser):
    """The lines a reader sees, with a mark on each side of emphasised text."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.boxes = [_Box("", block=True)]
        self.lines: list[str] = []
        self.line = ""
        self.gap = False  # a blank line is due before the next text
        self.item = ""  # a list item's marker, due before its first text
        self.closed = False  # </body> or </html> has passed
        self.rtl = False
        self.link_text = ""

    # Lines

    def _quote(self) -> str:
        return "> " * sum(b.tag == "blockquote" for b in self.boxes)

    def _write(self, text: str) -> None:
        if text.strip(" \t\n"):
            if self.gap:
                self.lines.append("")
            self.line += self.item
            self.gap, self.item = False, ""
        self.line += text
        self.link_text += text

    def _end_line(self, forced: bool = False) -> None:
        """End the line. A block edge ends only a line that shows something; <br> always does."""
        marks = "".join(_MARKS.findall(self.line))
        shown = _MARKS.sub("", self.line).strip(" \t\n")
        if shown:
            self.lines.append(self._quote() + self.line)
            self.line = ""
        elif forced:
            self.lines.append("")
            self.line = marks
        else:
            self.line = marks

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
            ok = parent.tag in _PAGE[tag] and not (self.lines or self.line)
        elif tag == "li":
            ok = ok and parent.tag in ("ul", "ol")
        elif tag == "meta":
            ok = parent.tag in ("", "html", "head")
        if parent.tag == "head":
            ok = tag == "meta"
        if (tag in _BLOCKS or tag == "hr") and "p" in open_tags:
            ok = False
        if tag in ("a", *_HEADINGS) and (_HEADINGS if tag != "a" else {"a"}) & set(open_tags):
            ok = False
        if tag == "table" and parent.rtl:
            ok = False  # its columns would run the other way
        if not ok:
            raise Unreadable(f"its HTML has a <{tag}> where a browser would not keep it")

    def _attributes(self, tag: str, attrs: list[tuple[str, str | None]]) -> dict[str, str]:
        out = {name: value or "" for name, value in attrs}
        if len(out) != len(attrs):
            raise Unreadable(f"its HTML repeats an attribute of <{tag}>")
        for name in out:
            if name not in _ATTRS and not name.startswith("data-"):
                raise Unreadable(f"its HTML has a {name[:40]!r} attribute, which can hide text")
        if out.get("type", "1") != "1" and tag in ("ol", "li"):
            raise Unreadable("its HTML numbers a list in a way that cannot be shown")
        return out

    def _box(self, tag: str, a: dict[str, str]) -> _Box:
        parent = self.boxes[-1]
        box = replace(parent, tag=tag, block=tag in _BLOCKS, children=0, target=None, tight=False)
        if tag == "pre":
            box.keep_lines = True
        if tag in ("small", "big"):
            box.font *= 0.83 if tag == "small" else 1.2
        if "size" in a and tag == "font":
            if not re.fullmatch(r"[+-]?[1-7]", a["size"]):
                raise Unreadable("its HTML has a font size that cannot be read")
            box.font = max(10.0, box.font)
        if "bgcolor" in a:
            box.behind = _over(a["bgcolor"], parent.behind)
        if tag == "a" and "href" in a:
            box.colour = _LINK_BLUE
        if "color" in a:
            box.colour = _over(a["color"], box.behind)
        if "face" in a and _SYMBOL_FONT.search(a["face"]):
            raise Unreadable("its HTML uses a symbol font")
        if "dir" in a:
            if a["dir"].lower() not in ("ltr", "rtl", "auto"):
                raise Unreadable("its HTML has a text direction that cannot be read")
            box.rtl = a["dir"].lower() == "rtl"
        if tag == "ol":
            start = a.get("start", "1")
            if not re.fullmatch(r"\d{1,6}", start):
                raise Unreadable("its HTML numbers a list in a way that cannot be shown")
            box.number = int(start)
        if "style" in a:
            _style(box, parent, _clean(a["style"]))
        self.rtl = self.rtl or box.rtl
        return box

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag not in _BLOCKS | _INLINE | _VOID | _TABLE.keys() | _PAGE.keys():
            raise Unreadable(f"its HTML has a <{tag[:40]}> tag, which cannot be shown as text")
        self._place(tag)
        a = self._attributes(tag, attrs)
        parent = self.boxes[-1]
        parent.children += 1
        box = self._box(tag, a)
        if tag in _VOID:
            self._void(tag, a)
            return
        if box.block or tag == "tr":
            self._end_line()
        if tag in _PARAGRAPHS and not (tag in ("ul", "ol") and parent.tag in ("li", "ul", "ol")):
            self.gap = self.gap or bool(self.lines)
        if "gmail_signature" in a.get("class", "").split():
            # Gmail shows a signature apart; its plain text sets it off with a "-- " line.
            above = next((ln for ln in reversed(self.lines) if ln.strip()), "")
            if above.strip() != "--":
                self.lines.append("-- ")
        box.began = (len(self.lines), len(self.line))
        self.boxes.append(box)
        if tag == "li":
            self.item += f"{parent.number}. " if parent.tag == "ol" else "- "
            parent.number += 1
        if tag in _EMPHASIS:
            self._write(_BOLD)
        if tag == "a" and "href" in a:
            box.target = _address(a["href"])
            self.link_text = ""

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag not in _VOID:
            raise Unreadable(f"its HTML closes <{tag[:40]}> in a way browsers ignore")
        self.handle_starttag(tag, attrs)

    def _void(self, tag: str, a: dict[str, str]) -> None:
        if tag == "br":
            self._end_line(forced=True)
        elif tag == "hr":
            self._end_line()
            self.gap = self.gap or bool(self.lines)
        elif tag == "img":
            source = _address(a.get("src", ""))
            if not re.match(r"(?:https?|cid):", source, re.IGNORECASE):
                raise Unreadable("its HTML has an image whose source cannot be shown")
            alt = " ".join(_clean(a.get("alt", "")).split())
            self._write(f" [image: {alt}".rstrip() + f"{_SOURCE} <{source}>{_END_SOURCE}] ")

    def handle_endtag(self, tag: str) -> None:
        box = self.boxes[-1]
        if tag != box.tag or len(self.boxes) == 1:
            raise Unreadable(f"its HTML has a </{tag[:40]}> that closes nothing")
        if box.target is not None:
            target = _bare_target(box.target)
            if not _names(" ".join(_MARKS.sub("", self.link_text).split()), target):
                self._write(f" <{target}>")
        if box.tight:
            lines, chars = box.began
            inside = _MARKS.sub("", self.line[chars:])
            if len(self.lines) != lines or inside != inside.strip(" "):
                raise Unreadable("its HTML has spaces a browser would drop (inline-block)")
        if tag in _EMPHASIS:
            self._write(_END_BOLD)
        if tag in ("td", "th"):
            self._write(" ")
        if tag == "li" and self.item:
            self.line += self.item  # an empty item still shows its marker
            self.item = ""
        if box.block or tag == "tr":
            self._end_line()
        self.boxes.pop()
        if tag in _PARAGRAPHS and not (
            tag in ("ul", "ol") and self.boxes[-1].tag in ("li", "ul", "ol")
        ):
            self.gap = self.gap or bool(self.lines)
        if tag in ("body", "html"):
            self.closed = True

    def handle_data(self, data: str) -> None:
        if "\u200b" in data:  # a browser drops a line break beside it, joining two words
            raise Unreadable("its HTML has a zero-width space, which can join words")
        data = _clean(data)
        box = self.boxes[-1]
        if data.strip():
            if self.closed or box.tag in _ROWS or box.tag in ("html", "head"):
                raise Unreadable("its HTML has text where a browser would move it")
            if not MIN_TEXT_PX <= box.font <= MAX_TEXT_PX:
                raise Unreadable(f"its HTML has text {box.font:.0f} px high")
            if box.indent > MAX_INDENT_PX:
                raise Unreadable("its HTML has text pushed off the page")
            if _contrast(box.colour, box.behind) < MIN_CONTRAST:
                raise Unreadable("its HTML has text too close to its background colour")
        if box.keep_lines:
            first, *rest = data.split("\n")
            self._write(first)
            for piece in rest:
                self._end_line(forced=True)
                self._write(piece)
        else:
            self._write(re.sub(r"[ \t\n]+", " ", data))


def _spaces_outside(text: str) -> str:
    """Move spacing out of emphasis, and drop emphasis around nothing."""
    before = None
    while before != text:
        before = text
        text = re.sub(f"({_BOLD}+)(\\s+)", r"\2\1", text)
        text = re.sub(f"(?<!\\s)(\\s+)({_END_BOLD}+)", r"\2\1", text)
        text = text.replace(_BOLD + _END_BOLD, "")
    return text


def _render(html: str) -> str:
    """HTML as marked lines; raises Unreadable for anything not known to be harmless."""
    html = _DOCTYPE.sub("", html.replace("\r\n", "\n"), count=1)
    if re.search(r"<[!?]", html):
        raise Unreadable("its HTML has a comment or declaration, which readers do not see")
    reader = _Reader()
    reader.feed(html)
    if "<" in reader.rawdata:  # what the parser has not consumed, before close() guesses at it
        raise Unreadable("its HTML ends inside a tag")
    reader.close()
    if len(reader.boxes) > 1 and not reader.closed:
        raise Unreadable(f"its HTML never closes <{reader.boxes[-1].tag}>")
    reader._end_line()
    text = _spaces_outside("\n".join(reader.lines) + reader.line)
    if reader.rtl and not any(unicodedata.bidirectional(c) in ("R", "AL") for c in text):
        raise Unreadable("its HTML sets left-to-right text from right to left")
    return text


def html_text(html: str) -> str:
    """HTML as the plain text that stands for it, line by line."""
    text = "\n".join(" ".join(line.split()) for line in _MARKS.sub("", _render(html)).split("\n"))
    return re.sub(r"\n{3,}", "\n\n", text).strip()


# --- the comparison ---


def _pattern(seen: str, plain_part: bool) -> str:
    """A regular expression for the plain texts that say what SEEN, the marked HTML text, shows.

    Gmail writes bold and italic text as *text* or _text_ in the plain part it derives, so a
    pair of those is accepted around text the HTML emphasises, and nowhere else. It also writes
    an image as "[image: alt]", so the plain part, but not the approved text, may leave out the
    image's source."""
    out: list[str] = []
    open_: list[int] = []
    count = 0
    for piece in re.split("([\ue000-\ue003])", seen):
        if piece == _BOLD:
            count += 1
            open_.append(count)
            out.append(rf"(?:(?<![^\W_])(?P<m{count}>[*_]))?")
        elif piece == _END_BOLD:
            n = open_.pop()
            out.append(rf"(?(m{n})(?P=m{n})(?![^\W_]))")
        elif piece in (_SOURCE, _END_SOURCE):
            if plain_part:
                out.append("(?:" if piece == _SOURCE else ")?")
        else:
            out.append(re.escape(piece))
    return "".join(out)


class Text(NamedTuple):
    """A draft's text: the plain part as stored, and what the HTML part shows, marked."""

    plain: str
    seen: str

    @property
    def shown(self) -> str:
        """The HTML part's text, for a person to read."""
        return _MARKS.sub("", self.seen)

    def says(self, text: str) -> bool:
        """Whether TEXT is what the HTML part shows."""
        return bool(re.fullmatch(_pattern(self.seen, False), canonical(text)))

    def agrees(self) -> bool:
        """Whether the plain part says what the HTML part shows."""
        return bool(re.fullmatch(_pattern(self.seen, True), canonical(self.plain)))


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


def difference(approved: str, other: str, width: int = 40) -> str:
    """Where OTHER first departs from APPROVED, both in canonical form."""
    i = next(
        (i for i, (a, b) in enumerate(zip(approved, other, strict=False)) if a != b),
        min(len(approved), len(other)),
    )
    start = max(0, i - width // 2)
    a, b = approved[start : i + width], other[start : i + width]
    show = repr if (a + b).isascii() else ascii
    return f"approved {show(a)}, draft {show(b)}"
