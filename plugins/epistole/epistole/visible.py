"""The text a reader of a draft sees, so send_draft can hold it against the approved text.

A draft carries its text twice, as text/plain and as text/html, and Gmail shows the HTML. Both
are reduced to one form: paragraphs, with wrapping and spacing dropped, "> " for quoting, "- "
or "1. " for list items, "text <target>" for a link and "[image: alt <source>]" for an image.

The HTML is read by allow-list, and no browser is modelled. Every word in it is reported, shown
or not. A tag, attribute or style is accepted only if it leaves every word readable and in place
on its own, in any combination with the others accepted, and also where a browser ignores it.
Anything else raises Unreadable, and the draft is not sent: a style sheet, a comment, unbalanced
markup, a size, colour or position outside the values below.
"""

from __future__ import annotations

import base64
import binascii
import quopri
import re
import unicodedata
from dataclasses import dataclass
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
_TARGET = re.compile(r"(?<!\S)(\S+) <([^<>\s]+)>")
_OPENERS = "([{<\"'«“*_:;,"


def _bare_target(target: str) -> str:
    return target[7:] if target.lower().startswith("mailto:") else target


def _names(text: str, target: str) -> bool:
    """Whether TEXT, as a reader sees it, already ends by spelling out TARGET. A name alone
    stands for its https address; an http one is shown."""
    marks = text[len(text.rstrip("*_")) :]  # "*x.example*" names x.example
    for shown in (target, target.removesuffix("/")):
        for form in (shown, re.sub(r"^(?:https://|tel:)", "", shown)):
            for tail in {"", marks}:
                head = text.removesuffix(form + tail)
                if form and head != text and head.endswith(tail[::-1]):
                    if not head.strip(_OPENERS):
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
_FONT_UNIT = re.compile(r"[0-9.](?:em|ex|ch)\b")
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
    "opacity": "1",
    "orphans": "2 auto initial",
    "outline": "none",
    "overflow": "visible",
    "overflow-wrap": "normal break-word anywhere",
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
    "word-break": "normal break-word break-all",
    "word-spacing": "normal 0 0px",
    "word-wrap": "normal break-word",
    "-webkit-text-stroke-width": "0 0px",
}
_LINES = ("margin", "padding")
_SIDES = ("", "-top", "-right", "-bottom", "-left")
_FONT_NAME = re.compile(r"[a-z0-9 ._-]+")
_SYMBOL_FONT = re.compile(
    r"dings|dingbats|barcode|marlett|mt extra|bookshelf|mdl2|icons|redacted|^symbol$"
)
# A quoted string or a colour function, holding nothing that could end a declaration.
_GROUP = re.compile(r"\"[^\"'();:]*\"|'[^\"'();:]*'|\brgb\([^\"'();:]*\)")


@dataclass
class _Box:
    """An open element."""

    tag: str
    block: bool = False
    keep_lines: bool = False
    rtl: bool = False
    cell: bool = False  # inside a table cell
    indent: float = 0.0
    room: float = 0.0  # pixels it could leave empty
    tall: bool = False  # it has a border or padding that would cover the line above
    children: int = 0
    number: int = 1  # the next item's, in an ordered list
    target: str | None = None  # a link's


def _bad_style(name: str, value: str) -> Unreadable:
    return Unreadable(f"its HTML has a style that could hide text ({name[:40]}: {value[:60]})")


class _Page:
    """What a whole draft declares. Colours and sizes are judged together, whichever element
    each stands on, so no inheritance needs to be worked out: every text colour must stand out
    from every background."""

    def __init__(self) -> None:
        self.text = {_BLACK}
        self.behind = {_WHITE}
        self.sizes = {13.0, 16.0}
        self.line_heights: set[float] = set()  # in pixels, so a larger font inside overlaps
        self.line_shares: set[float] = set()  # of a font size, but likewise fixed

    def check(self) -> None:
        for text in self.text:
            for behind in self.behind:
                if _contrast(text, behind) < MIN_CONTRAST:
                    raise Unreadable("its HTML has text too close to a background colour")
        heights = self.line_heights | {share * min(self.sizes) for share in self.line_shares}
        if heights and max(self.sizes) > 1.5 * min(heights):
            raise Unreadable("its HTML could set lines on top of each other (line-height)")

    def font(self, faces: str) -> bool:
        names = [n.strip().strip("\"'").strip() for n in faces.lower().split(",")]
        return all(_FONT_NAME.fullmatch(n) and not _SYMBOL_FONT.search(n) for n in names)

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
        if box.tall and not box.block and box.tag not in _TABLE:
            raise _bad_style("style", style)

    def _accepts(self, box: _Box, name: str, value: str) -> bool:
        if name in _WORDS:
            if name.startswith("white-space"):
                box.keep_lines = value in ("pre-wrap", "pre-line", "preserve")
            return value in _WORDS[name].split()
        if name == "color":
            return self._paint(self.text, value)
        if name in ("background", "background-color"):
            return value in ("none", "transparent", "initial") or self._paint(self.behind, value)
        if name in ("text-decoration", "text-decoration-color"):
            words = _GROUP.sub("black", value).split()
            return all(w in ("none", "underline", "solid", "initial") or _colour(w) for w in words)
        if name == "font-family":
            return self.font(value)
        if name == "font-size":
            return value in ("inherit", "100%", "1em") or self._sized(value)
        if name == "line-height":
            return self._line_height(value)
        if name in {line + side for line in _LINES for side in _SIDES}:
            return self._spacing(box, name, value)
        if name.startswith("border"):
            return self._border(box, name.removeprefix("border"), value)
        if name in ("width", "max-width", "height", "max-height"):
            return self._extent(box, name, value)
        if name == "display":
            return self._display(box, value)
        if name in ("list-style", "list-style-type"):
            return value in {"ul": ("disc", "circle", "square"), "ol": ("decimal",)}.get(
                box.tag, ()
            )
        if name == "vertical-align":
            cells = ("td", "th", "tr", "tbody", "thead", "img")
            return value == "baseline" or (
                box.tag in cells and value in ("top", "middle", "bottom")
            )
        return False

    def _paint(self, colours: set[_Rgb], value: str) -> bool:
        colour = _colour(value)
        if colour:
            colours.add(colour)
        return value == "inherit" or colour is not None

    def _sized(self, value: str) -> bool:
        size = _FONT_PX.get(value) or (None if value.endswith(("em", "ex", "ch")) else _px(value))
        if value.endswith("rem"):
            size = _px(value)
        if size is None or not MIN_TEXT_PX <= size <= MAX_TEXT_PX:
            return False
        self.sizes.add(size)
        return True

    def _line_height(self, value: str) -> bool:
        if value in ("normal", "initial", "inherit"):
            return True
        if m := re.fullmatch(r"([0-9]{1,3}(?:\.[0-9]{1,6})?)(%?)", value):
            share = float(m[1]) / (100 if m[2] else 1)
            if m[2]:
                self.line_shares.add(share)
            return 1 <= share <= 3
        size = None if value.endswith(("em", "ex", "ch")) else _px(value)
        if size is None or not MIN_TEXT_PX <= size <= MAX_TEXT_PX:
            return False
        self.line_heights.add(size)
        return True

    def _spacing(self, box: _Box, name: str, value: str) -> bool:
        words = value.split()
        sizes = [0.0 if w in ("auto", "initial") else _px(w) for w in words]
        if not 1 <= len(sizes) <= 4 or any(x is None or x > MAX_MARGIN_PX for x in sizes):
            return False
        largest = max(x for x in sizes if x is not None)
        box.indent += largest
        box.room += 2 * largest
        if name.startswith("padding") and not name.endswith(("-left", "-right")):
            most = 1.3 if _FONT_UNIT.search(value) else 4  # an em is 48 px in the largest font
            box.tall = box.tall or max(x for x in sizes[::2] if x is not None) > most
        return True

    def _border(self, box: _Box, part: str, value: str) -> bool:
        """Thin lines round a box. They are drawn beside its text, never over it."""
        if part in ("-spacing", "-radius"):
            size = _px(value)
            return size is not None and size <= 10
        if not re.fullmatch(r"(?:-(?:top|right|bottom|left))?(?:-(?:width|style|color))?", part):
            return False
        words = [w.replace("\0", " ") for w in _GROUP.sub(_whole, value).split()]
        for word in words:
            size = _px(word)
            thin = size is not None and size <= 5 and not _FONT_UNIT.search(word)
            if not thin and word not in ("none", "solid", "dotted", "dashed", "initial", "medium"):
                if word != "currentcolor" and _colour(word) is None:
                    return False
            box.tall = box.tall or (thin and size is not None and size > 2)
        return len(words) <= 4

    def _extent(self, box: _Box, name: str, value: str) -> bool:
        """Only what cannot make text overflow its box: an image's or a table's size, which grow
        with their text, and a wide limit on a column."""
        if value in ("auto", "none", "100%"):
            return True
        size = _px(value)
        if size is None or size > 999:
            return False
        if box.tag == "img" or (name in ("width", "height") and box.tag in ("table", "td", "th")):
            box.room += size if box.tag != "table" or name == "height" else 0
            return True
        wide = name.endswith("width") and box.tag in ("div", "table") and size >= 300
        return wide and not box.cell

    def _display(self, box: _Box, value: str) -> bool:
        if box.tag == "img":
            return value in ("inline", "inline-block", "block")
        if box.tag in _INLINE:
            box.block = value == "block"
            return value in ("inline", "block")
        return value == {"li": "list-item", "table": "table"}.get(
            box.tag, "block" if box.tag in _BLOCKS else ""
        )


def _whole(m: re.Match[str]) -> str:
    """A colour function as one word."""
    return " ".join(m[0].split()).replace(" ", "\0")


# --- elements ---

_PARAGRAPHS = {"p", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6"}
_HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
_BLOCKS = _PARAGRAPHS | {"div", "li", "blockquote", "center", "address", "table"}
_EMPHASIS = {"b", "strong", "i", "em"}
_INLINE = _EMPHASIS | {"a", "span", "font", "u", "code", "tt", "kbd", "samp", "var", "cite"}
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
# The attributes each tag may carry. A browser ignores most of them elsewhere, so there they
# are refused rather than believed.
_ANYWHERE = {"class", "id", "style", "dir", "lang"}
_ATTRS = {
    "a": {"href", "target", "rel", "name"},
    "br": {"clear"},
    "div": {"align"},
    "font": {"color", "size", "face"},
    "hr": {"size", "width"},
    "img": {"src", "alt", "width", "height", "border"},
    "meta": {"charset", "http-equiv", "content"},
    "ol": {"start", "type"},
    "p": {"align"},
    "table": {"border", "cellpadding", "cellspacing", "width", "bgcolor", "role"},
    "td": {"width", "height", "bgcolor", "align", "valign", "colspan"},
    "th": {"width", "height", "bgcolor", "align", "valign", "colspan"},
    "tr": {"bgcolor", "align", "valign"},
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
    "type": re.compile(r"1"),
    "valign": re.compile(r"top|middle|bottom|baseline", re.IGNORECASE),
    "width": re.compile(r"[0-9]{1,3}|100%"),
}
MAX_DEPTH = 200
MAX_ROOM_PX = 2000  # that could be left empty before the next words
_WIDE_GAP = re.compile(r"[^\S\n]{100}")
# What HTML and Python take for white space, or for the end of a name, in different ways.
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")
_DOCTYPE = re.compile(r"\A\s*<!doctype html\b[^<>]*>", re.IGNORECASE)


def _address(value: str) -> str:
    """A link target or image source, on one line."""
    value = value.strip(" \t\n")
    if not value or _clean(value) != value or re.search(r"[\s<>]", value):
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
        self.page = _Page()
        self.link_text = ""
        self.room = 0.0  # pixels that could be empty since the last words
        self.isolated = self.rtl = False  # an inline dir, a right-to-left letter

    # Lines

    def _quote(self) -> str:
        return "> " * sum(b.tag == "blockquote" for b in self.boxes)

    def _write(self, text: str) -> None:
        if text.strip():
            if self.room > MAX_ROOM_PX:
                raise Unreadable("its HTML pushes text far away from the rest")
            self.room = 0.0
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
            self.room += 20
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
            ok = parent.tag in _PAGE[tag] and not (self.lines or self.line.strip(" \t\n"))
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
            values = _ATTR_VALUES.get(name)
            if not known or (values and not values.fullmatch(value)):
                shown = f"{name[:40]}={value[:40]!r}"
                raise Unreadable(f"its HTML has <{tag} {shown}>, which can hide or move text")
        return out

    def _box(self, tag: str, a: dict[str, str]) -> _Box:
        parent = self.boxes[-1]
        box = _Box(tag, tag in _BLOCKS, parent.keep_lines, parent.rtl)
        box.cell, box.indent = parent.cell or tag in ("td", "th"), parent.indent
        if tag in ("ul", "ol", "blockquote"):
            box.indent += 40
        for name, colours in (("color", self.page.text), ("bgcolor", self.page.behind)):
            if name in a:
                colour = _colour(a[name], attribute=True)
                if colour is None:
                    raise Unreadable(
                        f"its HTML has a colour that cannot be read ({a[name][:40]!r})"
                    )
                colours.add(colour)
        if tag == "a" and "href" in a:
            self.page.text.add(_LINK)
        if "size" in a and tag == "font":
            self.page.sizes.add((10.0, 13.0, 16.0, 18.0, 24.0, 32.0, 48.0)[int(a["size"]) - 1])
        if tag in _HEADINGS:
            self.page.sizes.add(32.0)
        if "face" in a and not self.page.font(a["face"]):
            raise Unreadable("its HTML uses a font that could show other letters")
        if "dir" in a:
            inline, way = tag in _INLINE, a["dir"].lower()
            if tag in _ROWS | _TABLE.keys() and way != "ltr":
                raise Unreadable("its HTML runs a table from right to left")
            self.isolated = self.isolated or inline
            box.rtl = way == "rtl" or (inline and parent.rtl)
        box.number = int(a.get("start", "1")) if tag == "ol" else 1
        if "style" in a:
            self.page.style(box, a["style"])
        self.room += box.room + float(a.get("height", 0)) + 10 * (box.block or tag == "tr")
        self.room += float(a.get("cellpadding", 0)) + float(a.get("cellspacing", 0))
        if tag in ("td", "th"):
            self.room += float(a.get("width", "0").rstrip("%"))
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
        self.boxes.append(box)
        if tag == "li":
            self.item += f"{parent.number}. " if parent.tag == "ol" else "- "
            parent.number += 1
        if tag in _EMPHASIS:
            self._write(_BOLD)
        if tag == "a" and "href" in a:
            box.target = _address(a["href"])
            self.link_text = ""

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
            if box.indent > MAX_INDENT_PX:
                raise Unreadable("its HTML has text pushed off the page")
            hebrew = any(unicodedata.bidirectional(c) in ("R", "AL") for c in data)
            self.rtl = self.rtl or hebrew
            if box.rtl and not hebrew:
                raise Unreadable("its HTML sets left-to-right text from right to left")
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
    if _CONTROL.search(html):
        raise Unreadable("its HTML holds a control character")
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
    reader.page.check()
    if reader.isolated and reader.rtl:
        raise Unreadable("its HTML sets the direction of single words")
    if any(_WIDE_GAP.search(_MARKS.sub("", line)) for line in reader.lines):
        raise Unreadable("its HTML pushes text aside with spaces")
    return _spaces_outside("\n".join(reader.lines) + reader.line)


def html_text(html: str) -> str:
    """HTML as the plain text that stands for it, line by line."""
    text = "\n".join(" ".join(line.split()) for line in _MARKS.sub("", _render(html)).split("\n"))
    return re.sub(r"\n{3,}", "\n\n", text).strip()


# --- the comparison ---


def _follows(text: str, seen: str, plain_part: bool) -> bool:
    """Whether TEXT, in canonical form, says what SEEN, the marked HTML text, shows.

    Gmail writes bold and italic text as *text* or _text_ in the plain part it derives, so a
    pair of those is accepted around text the HTML emphasises, and nowhere else. It also writes
    an image as "[image: alt]", so the plain part, but not the approved text, may leave out the
    image's source."""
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
            mark = open_.pop()
            if mark and here == " " and after == " " and text[j + 1 : j + 2] == mark:
                j, i = j + 2, i + 1  # "*Note: *text", with the space inside
            elif mark:
                if here != mark or word(j + 1):
                    return False
                j += 1
        elif c == _SOURCE:
            end = seen.index(_END_SOURCE, i)
            source = seen[i + 1 : end]
            if text.startswith(source, j):
                j += len(source)
            elif not plain_part:
                return False
            i = end
        elif c == here:
            j += 1
        elif c.isspace() and open_ and open_[-1] and here == open_[-1]:
            # Emphasis over two lines is closed on the first and opened again on the second.
            gap = re.compile(r"\s+").match(seen, i)
            assert gap
            again = f"{here}{gap[0]}{here}"
            if not text.startswith(again, j):
                return False
            j, i = j + len(again), gap.end() - 1
        else:
            return False
        i += 1
    return j == len(text)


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
        return _follows(canonical(text), self.seen, plain_part=False)

    def agrees(self) -> bool:
        """Whether the plain part says what the HTML part shows."""
        return _follows(canonical(self.plain), self.seen, plain_part=True)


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
