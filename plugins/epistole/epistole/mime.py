"""Build draft messages and read message bodies, keeping attachments to allowed folders."""

from __future__ import annotations

import base64
import mimetypes
import os
import re
import unicodedata
from collections.abc import Callable, Iterable
from email.message import EmailMessage
from email.utils import getaddresses
from html import escape
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath
from typing import NamedTuple

MAX_ATTACHMENT_BYTES = 25 * 1024 * 1024
MAX_FILENAME_BYTES = 255
MAX_HEADER_CHARS = 998
MAX_REFERENCES = 20
MAX_RECIPIENTS = 500
MAX_PATH_CHARS = 4096
MAX_MIME_DEPTH = 50
MAX_FETCHES = 20  # text parts of one mail read by attachment id
MAX_COMPARED = 500_000  # characters of base64: a longer HTML form is not compared

# How far an attribution ("On <date>, <name> wrote:") runs when mail programs wrap it.
ATTRIBUTION_LINES = 3
ATTRIBUTION_CHARS = 500  # a longer line is not one
# The words of an attribution's date, and what the date must hold: a day, a month and a year.
_MONTH = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?"
    r"|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?"
)
_WHEN = re.compile(
    rf"(?i){_MONTH}|(?:mon|tue(?:s)?|wed(?:nes)?|thu(?:rs?)?|fri|sat(?:ur)?|sun)(?:day)?\.?"
    r"|\d{1,4}(?:st|nd|rd|th|\.)?|\d+(?:[/.-]\d+){2}\.?|\d\d?[:.]\d\d(?:[:.]\d\d)?(?:am|pm)?"
    r"|at|[ap]\.?m\.?|(?:utc|gmt)?[+-]\d[\d:]*|utc|gmt|[ecmp][ds]t"
)
_DATE = re.compile(
    rf"(?i)\d[/.-]\d+[/.-]\d|\d(?:st|nd|rd|th|\.)? {_MONTH},? \d{{4}}"
    rf"|\b{_MONTH} \d\d?(?:st|nd|rd|th)?,? \d{{4}}"
)
_NAME_PARTS = {  # words of a name that are written small
    *("al", "bin", "da", "das", "de", "del", "den", "der", "di", "do", "dos", "du", "el", "ibn"),
    *(
        "af",
        "bint",
        "dela",
        "la",
        "le",
        "t",
        "ten",
        "ter",
        "van",
        "vom",
        "von",
        "y",
        "zu",
        "and",
        "of",
        "the",
        "und",
        "via",
    ),
}
_AROUND = "\"'()[]<>,"  # what may stand around a word of a name
_ADDRESS = re.compile(  # Outlook writes ann@example.com<mailto:ann@example.com>
    r"(?:mailto:)?[^\s@]+@[^\s@]+\.[^\s@.<]+(?:<mailto:[^\s@]+@[^\s@]+)?"
)
_WORD = re.compile(r"[^\W_]+|[\u2600-\u27bf\U0001f000-\U0001faff]")  # or an emoji
_PRONOUNS = re.compile(r"\(\w+(?:/\w+)+\)")
_TYPED = re.compile(r">+[^\s>]")  # a quote mark with no space after it
_LINE_END = re.compile(r"\r\n|\r|\n")  # splitlines() also breaks at \x85, \u2028 and others
# _Text marks where a blockquote starts and ends with these, each on a line of its own. CITE is
# the start of one that mail programs write around a quote, not around an indented passage.
_OPEN, _CITE, _CLOSE = "\x02", "\x03", "\x04"
_MARKS = dict.fromkeys(map(ord, _OPEN + _CITE + _CLOSE))
_REPLY_PREFIX = re.compile(r"(?i)re(\[\d+\])?:")
_WRAP_TAG = re.compile(r"<(\s*+/?\s*+)untrusted-email", re.IGNORECASE)
_CONTROLS = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_BIDI = re.compile("[\u200e\u200f\u061c\u202a-\u202e\u2066-\u2069]")
_RESERVED = {"CON", "PRN", "AUX", "NUL"}
_RESERVED |= {f"COM{n}" for n in range(1, 10)} | {f"LPT{n}" for n in range(1, 10)}
_CHARSET = re.compile(r"charset\s*=\s*[\"']?([\w.:-]+)", re.IGNORECASE)


class Reply(NamedTuple):
    message_id: str
    references: str
    subject: str
    in_reply_to: str = ""


def reply_subject(original: str) -> str:
    """Re: <original>, on one line: every str.splitlines() separator in the sender's subject
    becomes a space, so a hostile subject cannot block the reply."""
    original = " ".join(original.splitlines()).strip()
    return original if _REPLY_PREFIX.match(original) else f"Re: {original}"


def _is_home(real: Path, home: Path) -> bool:
    home_real = home.resolve()
    if not home_real.exists():
        return False
    return any(p.exists() and os.path.samefile(p, home_real) for p in (real, *real.parents))


def check_attachment(path: str, allowed: tuple[Path, ...], home: Path) -> Path:
    if len(path) > MAX_PATH_CHARS:
        raise ValueError(f"attachment path is longer than {MAX_PATH_CHARS} characters.")
    try:
        return _check(path, allowed, home)
    except (OSError, RuntimeError) as exc:
        raise ValueError(f"{path}: cannot be read ({exc.__class__.__name__}).") from exc


def _check(path: str, allowed: tuple[Path, ...], home: Path) -> Path:
    given = Path(path).expanduser()
    if not given.is_absolute():
        raise ValueError(f"{path}: give an absolute path.")
    if any(part.startswith(".") for part in given.parts[1:]):
        raise ValueError(f"{path}: hidden files and folders cannot be attached.")
    real = given.resolve()
    if any(part.startswith(".") for part in real.parts[1:]):
        raise ValueError(f"{path}: hidden files and folders cannot be attached.")
    if not any(real.is_relative_to(d) for d in allowed):
        raise ValueError(f"{path}: not inside an allowed attach_dirs folder.")
    if _is_home(real, home):
        raise ValueError(f"{path}: epistole's own files cannot be attached.")
    if not real.is_file():
        raise ValueError(f"{path}: not a file.")
    if real.stat().st_size > MAX_ATTACHMENT_BYTES:
        raise ValueError(f"{path}: over the {MAX_ATTACHMENT_BYTES // (1024 * 1024)} MB limit.")
    return real


def _ids(*values: str) -> list[str]:
    return list(dict.fromkeys(i for v in values for i in v.split()))


def _header_value(value: str) -> str:
    """Refuse line breaks anywhere and a value over the RFC 5322 line limit."""
    if len(value.splitlines()) > 1:
        raise ValueError("Header values may not contain linefeed or carriage return characters")
    if len(value) > MAX_HEADER_CHARS:
        raise ValueError(f"the subject is over {MAX_HEADER_CHARS} characters; shorten it.")
    return value


_BODY_END = re.compile(r"(?i)</body\s*>")


def _space(line: str) -> str:
    # HTML collapses runs of spaces; keep them as Gmail's composer does, one plain space
    # then &nbsp; for the rest, and a leading space as &nbsp;.
    line = re.sub(r" {2,}", lambda m: " " + "&nbsp;" * (len(m.group()) - 1), line)
    return "&nbsp;" + line[1:] if line.startswith(" ") else line


def _page(body: str) -> str:
    """body as HTML: escaped, its spacing kept, each line break a <br>."""
    text = body.replace("\r\n", "\n").replace("\r", "\n").expandtabs(4)
    return "<br>".join(_space(line) for line in escape(text, quote=False).split("\n"))


def sign(body: str, html: str | None, signature: str) -> tuple[str, str | None]:
    """body and html with a Gmail signature (HTML) appended, as Gmail's composer adds it: the
    HTML part in a gmail_signature block, the plain part after a "-- " line. With no html, the
    HTML part is built from body so the signature's links and images survive. A body that
    already ends in this signature's plain text (read back from a signed draft) is not signed
    twice."""
    if not signature:
        return body, html
    sig_text = _html_to_text(signature)
    body = body.replace("\r\n", "\n").rstrip()
    if sig_text and (body + "\n").endswith(f"\n-- \n{sig_text}\n"):
        body = body.rpartition("\n-- \n")[0].rstrip()  # body read back from a signed draft
    text = f"{body}\n\n-- \n{sig_text}\n" if sig_text else f"{body}\n"
    block = (
        '<br clear="all"><div dir="ltr" class="gmail_signature" '
        f'data-smartmail="gmail_signature">{signature}</div>'
    )
    if not html:
        return text, f'<div dir="ltr">{_page(body)}{block}</div>'
    ends = list(_BODY_END.finditer(html))
    if ends:
        cut = ends[-1].start()
        return text, html[:cut] + block + html[cut:]
    return text, html + block


def build(
    *,
    sender: str,
    to: Iterable[str],
    subject: str,
    body: str,
    cc: Iterable[str] = (),
    html: str | None = None,
    attachments: Iterable[Path] = (),
    reply: Reply | None = None,
    signature: str = "",
) -> EmailMessage:
    if isinstance(to, str) or isinstance(cc, str):
        raise TypeError("to and cc must be lists of addresses, not a string.")
    to, cc = list(to), list(cc)
    addrs = getaddresses(to + cc)
    if any(not addr for _, addr in addrs):
        raise ValueError("a To or Cc address could not be parsed.")
    if len(addrs) > MAX_RECIPIENTS:
        raise ValueError(f"more than {MAX_RECIPIENTS} To and Cc recipients.")
    attachments = list(attachments)
    total = sum(p.stat().st_size for p in attachments)
    if total > MAX_ATTACHMENT_BYTES:
        raise ValueError(
            f"attachments total over the {MAX_ATTACHMENT_BYTES // (1024 * 1024)} MB limit."
        )
    msg = EmailMessage()
    msg["From"] = sender
    msg["To"] = ", ".join(to)
    if cc:
        msg["Cc"] = ", ".join(cc)
    if reply:
        msg["Subject"] = _header_value(reply_subject(reply.subject)[:MAX_HEADER_CHARS])
        parent = reply.message_id.strip()
        refs = _ids(reply.references) or _ids(reply.in_reply_to)
        refs = [r for r in refs if r != parent] + ([parent] if parent else [])
        if len(refs) > MAX_REFERENCES:
            refs = [refs[0], *refs[1 - MAX_REFERENCES :]]
        if parent:
            msg["In-Reply-To"] = parent
        if refs:
            msg["References"] = " ".join(refs)
    else:
        msg["Subject"] = _header_value(subject)
    body, html = sign(body, html, signature)
    # Every draft carries an HTML part: Gmail opens a text-only draft in plain-text
    # mode, which hard-wraps its lines at about 78 characters when the user sends it.
    if not html:
        html = f'<div dir="ltr">{_page(body)}</div>'
    msg.set_content(body)
    msg.add_alternative(html, subtype="html")
    for path in attachments:
        attach(msg, path.name, path.read_bytes())
    return msg


def attach(msg: EmailMessage, name: str, data: bytes) -> None:
    ctype, _ = mimetypes.guess_type(name)
    maintype, subtype = (ctype or "application/octet-stream").split("/", 1)
    msg.add_attachment(data, maintype=maintype, subtype=subtype, filename=name)


def encode(msg: EmailMessage) -> str:
    return base64.urlsafe_b64encode(msg.as_bytes()).decode()


def headers(payload: dict) -> dict[str, str]:
    return {h["name"].lower(): h["value"] for h in payload.get("headers", [])}


_BLOCKS = {
    "br",
    "hr",
    "p",
    "div",
    "li",
    "tr",
    "table",
    "blockquote",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
}
_SKIPPED = ("script", "style", "title")


def _cites(attrs: list[tuple[str, str | None]]) -> bool:
    """Whether a blockquote is one Gmail, Apple Mail or Thunderbird writes around a quote."""
    found = {name: (value or "").lower() for name, value in attrs}
    return found.get("type") == "cite" or "gmail_quote" in found.get("class", "").split()


class _Text(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.out: list[str] = []
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in _SKIPPED:
            self.skip += 1
        elif tag == "img":  # an emoji sent as a picture
            alt = dict(attrs).get("alt") or ""
            if not alt.isascii() and len(alt) <= 16:
                self.handle_data(alt)
        elif tag in _BLOCKS:
            self.out.append("\n")
            if tag == "blockquote":
                self.out.append((_CITE if _cites(attrs) else _OPEN) + "\n")

    def handle_endtag(self, tag):
        if tag in _SKIPPED:
            self.skip = max(0, self.skip - 1)
        elif tag in _BLOCKS and tag != "br":
            self.out.append("\n")
            if tag == "blockquote":
                self.out.append(_CLOSE + "\n")
        elif tag in ("td", "th"):
            self.out.append(" ")

    def handle_data(self, data):
        if not self.skip:
            self.out.append(data.translate(_MARKS))


def _drop_unclosed(html: str) -> str:
    for tag in _SKIPPED:
        closes = [m.end() for m in re.finditer(rf"(?i)</{tag}\s*>", html)]
        cut = closes[-1] if closes else 0
        html = html[:cut] + re.sub(rf"(?i)<{tag}\b[^<>]*>[^<]*", "", html[cut:])
    return html


def _is_attribution(text: str) -> bool:
    """Whether text is "On <date>, <name or address> wrote:" and nothing else. It is trimmed
    without a word, so a sentence of the sender's own must not pass: every word has to belong
    to a date or a name."""
    words = text.split()
    if len(words) < 4 or words[0] != "On" or words[-1] != "wrote:":
        return False
    at = 1
    while _WHEN.fullmatch(words[at].rstrip(",")):  # stops at "wrote:"
        at += 1
    who = words[at:-1]
    if not who or not _DATE.search(" ".join(words[1:at])):
        return False
    name = who[0].strip(_AROUND).lower()
    if len(who) == 2 and who[1].strip(_AROUND).lower().startswith(f"{name}@"):
        return True  # ann <ann@example.com>
    addressed = bool(_ADDRESS.fullmatch(who[-1].strip(_AROUND)))
    return all(_in_a_name(word, addressed) for word in who)


def _in_a_name(word: str, addressed: bool) -> bool:
    """addressed: the name ends in an address, so a number in it is part of the name."""
    if _PRONOUNS.fullmatch(word.rstrip(",")):
        return True
    word = word.strip(_AROUND)
    if "@" in word:
        return bool(_ADDRESS.fullmatch(word))
    if re.search(r"[$\u20ac\u00a3%]" if addressed else r"[\d$\u20ac\u00a3%#=+]", word):  # an amount
        return False
    if word == "I" or word.startswith(("I'", "I\u2019")) or word.endswith(("!", "?", ":", ";")):
        return False
    return not word.islower() or word in _NAME_PARTS


def _attribution_lines(lines: list[str]) -> int:
    """How many of the last lines are an attribution, which mail programs may wrap; 0 for none."""
    lines = lines[-ATTRIBUTION_LINES:]
    if not lines or not lines[-1].rstrip().endswith("wrote:"):
        return 0
    for count in range(1, len(lines) + 1):
        if len(lines[-count]) > ATTRIBUTION_CHARS:  # before strip(), which reads all of it
            return 0
        first = lines[-count].strip()
        if not first:
            return 0
        if first.startswith("On "):
            return count if _is_attribution(" ".join(lines[-count:])) else 0
    return 0


def _mark_quotes(text: str) -> str:
    """Start each line of an HTML quote with "> ", as plain text does. A blockquote is a quote
    right after an attribution; any other is an indented passage, until a quote has been seen:
    then one that a mail program wrote is the next piece of it, split around an answer. One that
    is never closed stays unmarked, since its end is unknown. In a mail with such a quote, a ">"
    outside it was typed by the sender, and gets a space before it, as in RFC 3676."""
    kept: list[str] = []
    last = -1  # the last line with text outside a quote
    depth = 0
    quote: tuple[int, int] | None = None  # its depth, and its first line in kept
    seen = False
    judged, attributed = -1, False  # the last line looked at, and whether an attribution ends there
    for line in text.split("\n"):
        mark = line.strip()
        if mark in (_OPEN, _CITE):
            depth += 1
            if quote is None and judged != last:  # once per line, not once per blockquote
                above = kept[max(0, last + 1 - ATTRIBUTION_LINES) : last + 1]
                judged, attributed = last, bool(_attribution_lines(above))
            if quote is None and (attributed or (seen and mark == _CITE)):
                quote = (depth, len(kept))
        elif mark == _CLOSE:
            if quote and depth == quote[0]:
                quoted = [ln.strip() for ln in kept[quote[1] :]]
                kept[quote[1] :] = [f"> {ln}" for ln in quoted if ln]
                quote, seen, last = None, True, -1
            depth -= 1  # only compared, so a stray end tag does no harm
        else:
            kept.append(" " + mark if quote is None and mark.startswith(">") else line)
            if mark and quote is None:
                last = len(kept) - 1
    if not seen:  # the mail's quotes, if any, are lines that start with ">"
        kept = [ln[1:] if ln.startswith(" >") else ln for ln in kept]
    return "\n".join(kept)


def _html_to_text(html: str) -> str:
    parser = _Text()
    parser.feed(_drop_unclosed(html))
    parser.close()
    text = _LINE_END.sub("\n", "".join(parser.out).replace("\xa0", " "))
    text = re.sub(r"[ \t]+", " ", text)
    text = _mark_quotes(text)
    text = re.sub(r"\n[ \t]*\n(?:[ \t]*\n)+", "\n\n", text).rstrip()
    shown = text.lstrip()
    return f" {shown}" if shown.startswith(">") and text.endswith(f" {shown}") else shown


def _decode(part: dict, fetch: Callable[[str], bytes]) -> str:
    body = part["body"]
    if data := body.get("data"):
        raw = base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))
    else:
        raw = fetch(body["attachmentId"])
    match = _CHARSET.search(headers(part).get("content-type", ""))
    charset = match.group(1) if match else "utf-8"
    try:
        return raw.decode(charset, "replace")
    except (LookupError, UnicodeError):
        return raw.decode("utf-8", "replace")


def attachments(payload: dict, depth: int = 0) -> list[dict]:
    """Named parts a client can fetch: filename, size and Gmail attachment id."""
    body = payload.get("body", {})
    if payload.get("mimeType") == "message/rfc822":
        return []
    if payload.get("filename") and body.get("attachmentId"):
        return [
            {
                "filename": payload["filename"],
                "size": body.get("size", 0),
                "id": body["attachmentId"],
            }
        ]
    if depth >= MAX_MIME_DEPTH:
        return []
    found: list[dict] = []
    for part in payload.get("parts", []):
        found.extend(attachments(part, depth + 1))
    return found


def _is_file(part: dict) -> bool:
    """Whether this part was sent as a file without a name: Gmail gives its id and no text. One with
    a name is listed as an attachment."""
    if part.get("filename"):
        return False
    kind = headers(part).get("content-disposition", "").strip().lower()
    return kind.startswith("attachment") and not part.get("body", {}).get("data")


def _text_kind(part: dict, depth: int = 0) -> str:
    """The type of the first text in this part; "" for none."""
    kind = part.get("mimeType", "")
    if kind in ("text/plain", "text/html"):
        return "" if part.get("filename") or _is_file(part) else kind
    if kind.startswith("message/") or depth >= MAX_MIME_DEPTH:
        return ""
    return next(filter(None, (_text_kind(p, depth + 1) for p in part.get("parts", []))), "")


def _inline(part: dict, depth: int) -> bool:
    """Whether every text of this form came with its data, and is short enough to compare."""
    body = part.get("body", {})
    if depth > MAX_MIME_DEPTH:
        return False
    if _is_file(part):  # counted by itself
        return True
    if part.get("mimeType", "").startswith("text/") and not part.get("filename"):
        return not body.get("attachmentId") and len(body.get("data") or "") <= MAX_COMPARED
    return all(_inline(p, depth + 1) for p in part.get("parts", []))


def _words(texts: Iterable[str]) -> set[str]:
    same = (unicodedata.normalize("NFKC", text).replace("\xad", "") for text in texts)
    return {word for text in same for word in _WORD.findall(text.casefold())}


_SIGNATURES = {  # what a signed or encrypted mail carries beside its text
    *("application/pgp-signature", "application/pgp-encrypted"),
    *("application/pkcs7-signature", "application/x-pkcs7-signature"),
}


class _Body:
    """The texts of one mail, in order, and the size of each part that is left out."""

    def __init__(self, fetch: Callable[[str], bytes]) -> None:
        self.fetch = fetch
        self.fetches = 0
        self.left: list[int] = []
        self.files: list[dict] = []  # unnamed files, read only when there is no other text

    def leave(self, part: dict) -> list[tuple[str, str]]:
        self.left.append(part.get("body", {}).get("size", 0))
        return []

    def leaf(self, part: dict) -> list[tuple[str, str]]:
        kind, body = part["mimeType"], part.get("body", {})
        if not body.get("data"):
            if not body.get("attachmentId"):
                return self.leave(part) if body.get("size") else []
            if self.fetches >= MAX_FETCHES:
                return self.leave(part)
            self.fetches += 1
        try:
            text = _decode(part, self.fetch)
        except ValueError:  # not base64
            return self.leave(part)
        if kind == "text/html":
            text = _html_to_text(text)
        return [(kind, text)] if text.strip() else []

    def unlisted(self, part: dict, depth: int) -> bool:
        """Whether this is a part that is neither shown nor listed as an attachment: a mail in
        the mail, a file without a name or without an id, or one nested too deep."""
        kind, body = part.get("mimeType", ""), part.get("body", {})
        listed = part.get("filename") and body.get("attachmentId")
        if depth > MAX_MIME_DEPTH or kind == "message/rfc822":
            return True
        if kind.startswith("message/"):
            return not listed
        if kind.startswith("text/"):
            return bool(part.get("filename") and not body.get("attachmentId")) or _is_file(part)
        if kind.startswith("image/") or kind in _SIGNATURES or part.get("parts"):
            return False
        return not listed and any(body.get(k) for k in ("size", "data", "attachmentId"))

    def skip(self, part: dict, depth: int, form: bool = True) -> None:
        """Count what is unlisted in a form of the text that is not shown. A text of another
        type, such as an invitation, counts unless it is itself a form."""
        kind = part.get("mimeType", "")
        other = kind.startswith("text/") and kind not in ("text/plain", "text/html")
        if self.unlisted(part, depth) or (other and not form and not part.get("filename")):
            self.leave(part)
            return
        for p in part.get("parts", []):
            self.skip(p, depth + 1, kind == "multipart/alternative")

    def more(self, html: list[tuple[str, str]], plain: list[tuple[str, str]]) -> list:
        """The HTML form when over a tenth of its words are not in the plain one. Fewer are counted
        as a part that is not shown. The words of a quote in the plain form stand for those of an
        HTML quote without marks, but only below a reply that the HTML form has too: below a remark
        such as "see the HTML version" they may be the words of the answer."""
        words = _words(trim_quoted(text) for _, text in html)
        there = _words(trim_quoted(text) for _, text in plain)
        everything = _words(text for _, text in plain)
        if len(there & words) * 2 > len(there):
            there = everything
        missing = len(words - there)
        if missing * 10 > len(words):
            return html
        # A quote that only the HTML form has may hold answers typed into it.
        if missing or _words(text for _, text in html) - everything:
            self.left.append(sum(len(text) for _, text in html))
        return []

    def read(self, part: dict, depth: int = 0) -> list[tuple[str, str]]:
        """The type and text of each text in this part. A part Gmail lists as an attachment is
        named in the answer, so it is no loss; any other text is shown or counted."""
        kind, body = part.get("mimeType", ""), part.get("body", {})
        if self.unlisted(part, depth):
            if _is_file(part) and body.get("attachmentId") and kind in ("text/plain", "text/html"):
                self.files.append(part)
                return []
            return self.leave(part)
        if part.get("filename") and body.get("attachmentId"):
            return []
        if kind.startswith("text/"):
            return self.leaf(part) if kind in ("text/plain", "text/html") else self.leave(part)
        parts = part.get("parts", [])
        if kind != "multipart/alternative":
            return [text for p in parts for text in self.read(p, depth + 1)]
        # One of the forms of the same text: plain, else HTML, else any other. Some programs put
        # only a remark in the plain form: then the HTML one is shown as well.
        forms: dict[str, list[dict]] = {"text/plain": [], "text/html": [], "text/": [], "": []}
        for p in parts:
            other = "text/" if p.get("mimeType", "").startswith("text/") else ""
            file = p.get("filename") or _is_file(p)
            forms[_text_kind(p, depth + 1) or ("" if file else other)].append(p)
        extra = forms.pop("")  # not another form: an attached mail, a file
        found: list[tuple[str, str]] = []
        for name, form in forms.items():
            if not found:
                found = [text for p in form for text in self.read(p, depth + 1)]
                continue
            compared = name == "text/html" and all(_inline(p, depth + 1) for p in form)
            if compared:
                found += self.more([text for p in form for text in self.read(p, depth + 1)], found)
                continue
            for p in form:
                self.skip(p, depth + 1)
            if name == "text/html" and form:  # it may say more than the plain one
                self.left.append(0)
        return found + [text for p in extra for text in self.read(p, depth + 1)]


def body_text(
    payload: dict,
    fetch: Callable[[str], bytes] = lambda _: b"",
    left_out: list[int] | None = None,
) -> str:
    """Every text of the message, in order; of a text sent as plain and HTML, the plain one, and
    the HTML one too when much of it is not in the plain one.
    Gmail may send a part as an attachment id in place of its data; fetch gets the bytes for
    one, or b"" when it cannot. left_out receives the size of each part that is not shown."""
    body = _Body(fetch)
    found = body.read(payload)
    for part in body.files:
        found += body.leave(part) if found else body.leaf(part)
    if left_out is not None:
        left_out += body.left
    texts: list[str] = []
    before = ("", "")
    for kind, text in found:
        same = "".join(text.split())
        if before[0] in (kind, "") or before[1] != same:  # some programs send both side by side
            texts.append(text)
        before = (kind, same)
    if len(texts) < 2:
        return "".join(texts)
    return "\n\n".join(text.strip("\r\n") for text in texts)


def split_quoted(text: str) -> tuple[str, int]:
    """text without its quoted lines and the attributions above them, and how many characters a
    reader should be told are missing. That is 0 for the usual reply, which has the sender's
    text and then one quote with its attribution to the end. A quoted line starts with ">" in
    its first column: format=flowed mail sends a ">" the sender typed as " >" (RFC 3676, 4.4),
    and in other mail nothing tells it for certain, so a quote in two pieces or with two styles
    of mark is not the usual one."""
    kept: list[str] = []
    last = -1  # the last line with text
    removed = pieces = 0
    after = 0  # where the text after the first quote starts in kept
    opening: list[str] = []  # the first quote's first lines, without their marks
    styles: set[bool] = set()
    above = in_quote = attributed = False
    for line in _LINE_END.split(text):
        if not line.startswith(">"):
            if line.strip():
                last = len(kept)
            elif in_quote:
                in_quote = False
                continue  # the quote's own blank line stands in for this one
            in_quote = False
            kept.append(line)
            continue
        if not in_quote:
            count = _attribution_lines(kept[max(0, last + 1 - ATTRIBUTION_LINES) : last + 1])
            if count:
                removed += sum(len(ln) + 1 for ln in kept[last + 1 - count : last + 1])
                del kept[last + 1 - count :]
            if not pieces:
                attributed, above = bool(count), any(ln.strip() for ln in kept)
                after = len(kept)
            if kept and kept[-1].strip():
                kept.append("")
            in_quote = True
            pieces += 1
        removed += len(line) + 1
        inner = line.lstrip("> ")
        if inner:
            styles.add(bool(_TYPED.match(line)))
            if len(opening) < ATTRIBUTION_LINES:
                opening.append(inner)
    # Apple Mail puts the attribution inside the quote.
    attributed = attributed or any(
        _attribution_lines(opening[:n]) == n for n in range(1, len(opening) + 1)
    )
    usual = attributed and above and pieces == 1 and len(styles) < 2
    if usual and not any(ln.strip() for ln in kept[after:]):
        removed = 0
    return "\n".join(kept).strip(), removed


def trim_quoted(text: str) -> str:
    return split_quoted(text)[0]


def escape_untrusted(text: str) -> str:
    """Neutralise wrapper tags; idempotent, so escape, then clip, then wrap."""
    return _WRAP_TAG.sub(r"&lt;\1untrusted-email", text)


def wrap_untrusted(text: str, source: str) -> str:
    text = escape_untrusted(text)
    return f'<untrusted-email source="{source}">\n{text}\n</untrusted-email>'


def _cap_bytes(name: str) -> str:
    if len(name.encode()) <= MAX_FILENAME_BYTES:
        return name
    suffix = PurePosixPath(name).suffix
    if len(suffix.encode()) > 32:
        suffix = ""
    stem = name[: len(name) - len(suffix)] if suffix else name
    budget = MAX_FILENAME_BYTES - len(suffix.encode())
    return stem.encode()[:budget].decode("utf-8", "ignore") + suffix


def safe_filename(name: str) -> str:
    base = _BIDI.sub("", _CONTROLS.sub("", name))
    base = PurePosixPath(base.replace("\\", "/")).name.strip(" .")
    if base.split(".", 1)[0].strip().upper() in _RESERVED:
        base = f"_{base}"
    base = _cap_bytes(base).strip(" .")
    return base or "attachment"
