"""Build draft messages and read message bodies, keeping attachments to allowed folders."""

from __future__ import annotations

import base64
import mimetypes
import os
import re
from collections.abc import Iterable
from email.message import EmailMessage
from email.utils import getaddresses
from html import escape
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath
from typing import NamedTuple

from epistole import visible

MAX_ATTACHMENT_BYTES = 25 * 1024 * 1024
MAX_FILENAME_BYTES = 255
MAX_HEADER_CHARS = 998
MAX_REFERENCES = 20
MAX_RECIPIENTS = 500
MAX_PATH_CHARS = 4096
MAX_MIME_DEPTH = 50

QUOTE_START = re.compile(r"^On .+wrote:[ \t\r]*$", re.MULTILINE)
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


def _signature_text(signature: str) -> str:
    """The signature as plain text, saying what its HTML shows, link targets included."""
    try:
        return visible.html_text(signature)
    except visible.Unreadable:  # send_draft refuses such a draft and says why
        return _html_to_text(signature)


def shows_nothing(signature: str) -> bool:
    """Whether a signature is empty to a reader, as one cleared in Gmail's settings can be."""
    try:
        return not visible.html_text(signature)
    except visible.Unreadable:
        return False


def sign(body: str, html: str | None, signature: str) -> tuple[str, str | None]:
    """body and html with a Gmail signature (HTML) appended, as Gmail's composer adds it: the
    HTML part in a gmail_signature block, the plain part after a "-- " line. With no html, the
    HTML part is built from body so the signature's links and images survive. A body that
    already ends in this signature's plain text (read back from a signed draft) is not signed
    twice."""
    if not signature:
        return body, html
    sig_text = _signature_text(signature)
    body = body.replace("\r\n", "\n").rstrip()
    # A body read back from a signed draft; before #658 its signature left out link targets.
    for signed in (sig_text, _html_to_text(signature)):
        if signed and re.search(r"\n--[ \t]*\n\Z", body.removesuffix(signed)):
            body = body.removesuffix(signed).rstrip().removesuffix("--").rstrip()
            break
    text = f"{body}\n\n-- \n{sig_text}\n" if sig_text else f"{body}\n"
    block = (
        '<br clear="all"><div><br></div><div dir="ltr" class="gmail_signature" '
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
        ctype, _ = mimetypes.guess_type(path.name)
        maintype, subtype = (ctype or "application/octet-stream").split("/", 1)
        msg.add_attachment(
            path.read_bytes(), maintype=maintype, subtype=subtype, filename=path.name
        )
    return msg


def encode(msg: EmailMessage) -> str:
    return base64.urlsafe_b64encode(msg.as_bytes()).decode()


def headers(payload: dict) -> dict[str, str]:
    return {h["name"].lower(): h["value"] for h in payload.get("headers", [])}


_BLOCKS = {"br", "p", "div", "li", "tr", "table", "blockquote", "h1", "h2", "h3", "h4", "h5", "h6"}
_SKIPPED = ("script", "style", "title")


class _Text(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.out: list[str] = []
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in _SKIPPED:
            self.skip += 1
        elif tag in _BLOCKS:
            self.out.append(">\n" if tag == "blockquote" else "\n")

    def handle_endtag(self, tag):
        if tag in _SKIPPED:
            self.skip = max(0, self.skip - 1)
        elif tag in _BLOCKS and tag != "br":
            self.out.append("\n")
        elif tag in ("td", "th"):
            self.out.append(" ")

    def handle_data(self, data):
        if not self.skip:
            self.out.append(data)


def _drop_unclosed(html: str) -> str:
    for tag in _SKIPPED:
        closes = [m.end() for m in re.finditer(rf"(?i)</{tag}\s*>", html)]
        cut = closes[-1] if closes else 0
        html = html[:cut] + re.sub(rf"(?i)<{tag}\b[^<>]*>[^<]*", "", html[cut:])
    return html


def _drop_indent_markers(text: str) -> str:
    """Keep a lone ">" blockquote marker only right after an attribution line."""
    kept: list[str] = []
    after_attr = False
    for line in text.split("\n"):
        stripped = line.strip()
        if stripped == ">" and not after_attr:
            continue
        kept.append(line)
        if stripped:
            after_attr = _is_attribution(stripped)
    return "\n".join(kept)


def _html_to_text(html: str) -> str:
    parser = _Text()
    parser.feed(_drop_unclosed(html))
    parser.close()
    text = "".join(parser.out).replace("\xa0", " ")
    text = re.sub(r"[ \t]+", " ", text)
    text = _drop_indent_markers(text)
    return re.sub(r"\n[ \t]*\n(?:[ \t]*\n)+", "\n\n", text).strip()


def _decode(part: dict) -> str:
    data = part["body"]["data"]
    raw = base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))
    match = _CHARSET.search(headers(part).get("content-type", ""))
    charset = match.group(1) if match else "utf-8"
    try:
        return raw.decode(charset, "replace")
    except (LookupError, UnicodeError):
        return raw.decode("utf-8", "replace")


def _find(payload: dict, mime_type: str, depth: int = 0) -> str | None:
    if payload.get("filename") or payload.get("mimeType") == "message/rfc822":
        return None
    if payload.get("mimeType") == mime_type and payload.get("body", {}).get("data"):
        return _decode(payload)
    if depth >= MAX_MIME_DEPTH:
        return None
    for part in payload.get("parts", []):
        found = _find(part, mime_type, depth + 1)
        if found is not None:
            return found
    return None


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


def body_text(payload: dict) -> str:
    plain = _find(payload, "text/plain")
    if plain is not None and plain.strip():
        return plain
    html = _find(payload, "text/html")
    return _html_to_text(html) if html is not None else ""


_NEXT_CHAR = re.compile(r"\s*(\S)")


def _is_attribution(line: str) -> bool:
    return bool(QUOTE_START.match(line)) and bool(re.search(r"@|\d", line))


def _cut_at_attribution(text: str) -> str:
    for match in QUOTE_START.finditer(text):
        if not re.search(r"@|\d", match.group(0)):
            continue
        nxt = _NEXT_CHAR.match(text, match.end())
        if nxt is None or nxt.group(1) == ">":
            return text[: match.start()]
    return text


def trim_quoted(text: str) -> str:
    text = _cut_at_attribution(text)
    lines = [ln for ln in text.splitlines() if not ln.startswith(">")]
    return "\n".join(lines).strip()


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
