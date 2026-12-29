"""Build draft messages and read message bodies, keeping attachments to allowed folders."""

from __future__ import annotations

import base64
import mimetypes
import os
import re
from collections.abc import Callable, Iterable, Iterator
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

# How far an attribution ("On <date>, <name> wrote:") runs when mail programs wrap it.
ATTRIBUTION_LINES = 3
ATTRIBUTION_CHARS = 500  # a longer line is not one
WRAP_AT = 60  # no mail program wraps a line that would have been shorter than this
_DATED = re.compile(  # an address, a time or a whole date; "the 2026 budget" is none
    r"@|\d:\d\d|\d[/.-]\d+[/.-]\d|\d [^\W\d]+\.?,? \d{4}|[^\W\d]\.? \d{1,2},? \d{4}"
)
_BY_ADDRESS = re.compile(r"@[^\s@]+\s+wrote:\s*$")
_TIME = re.compile(r"\d[:.]\d\d")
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


_BLOCKS = {"br", "p", "div", "li", "tr", "table", "blockquote", "h1", "h2", "h3", "h4", "h5", "h6"}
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


def _attribution_lines(lines: list[str]) -> int:
    """How many of the last lines are an attribution ("On <date>, <name> wrote:"); 0 for none.
    What the sender wrote above a quote must not pass for one, so it needs a date or an address,
    and one over several lines needs a time, an address at its end and a first line as long as
    mail programs leave it."""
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
            if count == 1:
                return int(bool(_DATED.search(first)))
            whole = " ".join(lines[-count:])
            wrapped = len(first) + 1 + len(lines[1 - count].split()[0]) > WRAP_AT
            real = (
                wrapped
                and _BY_ADDRESS.search(whole)
                and _TIME.search(whole)
                and first[-1] not in ".!?:;"
            )
            return count if real else 0
    return 0


def _mark_quotes(text: str) -> str:
    """Start each line of an HTML quote with "> ", as plain text does. A blockquote is a quote
    right after an attribution; any other is an indented passage, until a quote has been seen:
    then one that a mail program wrote is the next piece of it, split around an answer. One that
    is never closed stays unmarked, since its end is unknown."""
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
            kept.append(line)
            if mark and quote is None:
                last = len(kept) - 1
    return "\n".join(kept)


def _html_to_text(html: str) -> str:
    parser = _Text()
    parser.feed(_drop_unclosed(html))
    parser.close()
    text = _LINE_END.sub("\n", "".join(parser.out).replace("\xa0", " "))
    text = re.sub(r"[ \t]+", " ", text)
    text = _mark_quotes(text)
    return re.sub(r"\n[ \t]*\n(?:[ \t]*\n)+", "\n\n", text).strip()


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


def _texts(payload: dict, mime_type: str, depth: int = 0) -> Iterator[dict]:
    """The unnamed parts of this type that have text, or an id to fetch it with."""
    if payload.get("filename") or payload.get("mimeType") == "message/rfc822":
        return
    body = payload.get("body", {})
    if payload.get("mimeType") == mime_type and (body.get("data") or body.get("attachmentId")):
        yield payload
    elif depth < MAX_MIME_DEPTH:
        for part in payload.get("parts", []):
            yield from _texts(part, mime_type, depth + 1)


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


def _is_unnamed_file(part: dict) -> bool:
    """Whether this part is a file sent without a name: Gmail gives its id and no text."""
    kind = headers(part).get("content-disposition", "").strip().lower()
    return kind.startswith("attachment") and not part["body"].get("data")


def body_text(payload: dict, fetch: Callable[[str], bytes] = lambda _: b"") -> str:
    """The message's text, plain before HTML. Gmail may send a part as an attachment id in place
    of its data; fetch gets the bytes for one, or b"" when it cannot."""
    for unnamed_file in (False, True):  # a file is read only when there is no other text
        for kind in ("text/plain", "text/html"):
            parts = (p for p in _texts(payload, kind) if _is_unnamed_file(p) is unnamed_file)
            if (part := next(parts, None)) is None:
                continue
            text = _decode(part, fetch)
            if kind == "text/html":
                text = _html_to_text(text)
            if text.strip():
                return text
    return ""


def _is_quoted(line: str) -> bool:
    return line.startswith((">", " >"))


def split_quoted(text: str) -> tuple[str, int]:
    """text without its quoted lines (">") and the attributions above them, and how many
    characters a reader should be told are missing. That is 0 for the usual reply, which has
    the sender's text and then a quote with its attribution to the end."""
    kept: list[str] = []
    last = -1  # the last line with text
    removed = 0
    after = None  # where the text after the first quote starts in kept
    opening: list[str] = []  # the first quote's first lines, without their marks
    above = in_quote = attributed = False
    for line in _LINE_END.split(text):
        if not _is_quoted(line):
            if line.strip():
                last = len(kept)
            elif in_quote:
                continue  # the quote's own blank line stands in for these
            in_quote = False
            kept.append(line)
            continue
        if not in_quote:
            count = _attribution_lines(kept[max(0, last + 1 - ATTRIBUTION_LINES) : last + 1])
            if count:
                removed += sum(len(ln) + 1 for ln in kept[last + 1 - count : last + 1])
                del kept[last + 1 - count :]
            if after is None:
                attributed, above = bool(count), any(ln.strip() for ln in kept)
                after = len(kept)
            if kept and kept[-1].strip():
                kept.append("")
            in_quote = True
        removed += len(line) + 1
        if len(opening) < ATTRIBUTION_LINES and (inner := line.lstrip("> ")):
            opening.append(inner)
    # Apple Mail puts the attribution inside the quote.
    attributed = attributed or any(
        _attribution_lines(opening[:n]) == n for n in range(1, len(opening) + 1)
    )
    if attributed and above and not any(ln.strip() for ln in kept[after:]):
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
