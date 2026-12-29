"""schole-fetch --download: new and updated course files and full announcements into each
course's class repo, under `mycourses/` (left uncommitted for the repo's own filing).

A file whose exact bytes the repo already holds anywhere is not written: the repo renames what
it files, so only the content is compared. Each topic and announcement is delivered once per
version; a file deleted from `mycourses/` after filing does not come back unless the course
updates it. A file is never written over one that differs from what schole last wrote there:
the new version lands beside it, dated. Nothing is written through a symlink or outside the repo.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime, tzinfo
from pathlib import Path
from urllib.parse import unquote

from schole import d2l, fetch
from schole import state as store

STATE_NAME = "sync-state.json"
INBOX = "mycourses"
MAX_BYTES = 200 * 1024 * 1024
NAME_CAP = 80
# (status, body bytes) for one GET of a site path
GetBytes = Callable[[str], tuple[int, bytes]]


StateError = store.StateError


class Refused(RuntimeError):
    """A write that would leave the repo or follow a symlink."""


def state_path() -> Path:
    return fetch.state_path().with_name(STATE_NAME)


def load_state(path: Path) -> dict[str, dict[str, str]]:
    """{"<ou>:<topic|news>:<id>": {"version": ..., "path": ..., "sha256": ...}}."""
    items = store.load(path, "items", store.map_of_str_maps, "schole sync")
    return items if isinstance(items, dict) else {}


def save_state(path: Path, items: dict[str, dict[str, str]]) -> None:
    store.save(path, items=items)


def slug(text: str, cap: int = NAME_CAP) -> str:
    """kebab-case, ASCII letters and digits only; never empty, never a dot name."""
    s = re.sub(r"[^a-z0-9]+", "-", text.casefold()).strip("-")[:cap].strip("-")
    return s or "untitled"


def file_name(url: object, title: str) -> str:
    """The topic's file name from its Url (the last path part), kebab-cased with its
    extension kept; the title when the Url names no file."""
    base = unquote(str(url or "").split("?")[0].rsplit("/", 1)[-1])
    stem, dot, ext = base.rpartition(".")
    if not dot or not stem:
        stem, ext = base or title, ""
    ext = re.sub(r"[^a-z0-9]", "", ext.casefold())[:10]
    return slug(stem) + (f".{ext}" if ext else "")


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


SKIP = fetch.SKIP_DIRS | {".claude"}


class RepoIndex:
    """The repo's files by size, read once per run; a file's hash is read only when its size
    matches."""

    def __init__(self, repo: Path) -> None:
        self.repo = repo
        self.by_size: dict[int, list[Path]] | None = None
        self.digests: dict[Path, str] = {}

    def _build(self) -> dict[int, list[Path]]:
        out: dict[int, list[Path]] = {}
        for root, dirs, files in os.walk(self.repo):
            dirs[:] = [d for d in dirs if d not in SKIP]
            for name in files:
                path = Path(root) / name
                try:
                    if not path.is_symlink():
                        out.setdefault(path.stat().st_size, []).append(path)
                except OSError:
                    continue
        return out

    def held(self, data: bytes) -> Path | None:
        """A file in the repo with exactly these bytes, or None."""
        if self.by_size is None:
            self.by_size = self._build()
        digest = sha256(data)
        for path in self.by_size.get(len(data), []):
            if path not in self.digests:
                try:
                    self.digests[path] = sha256(path.read_bytes())
                except OSError:
                    continue
            if self.digests[path] == digest:
                return path.relative_to(self.repo)
        return None

    def add(self, rel: Path, size: int) -> None:
        if self.by_size is not None:
            path = self.repo / rel
            self.digests.pop(path, None)
            if path not in self.by_size.setdefault(size, []):
                self.by_size[size].append(path)


def inside(repo: Path, rel: Path) -> Path:
    """repo/rel, refused if rel climbs out or any existing part of it is a symlink."""
    if rel.is_absolute() or ".." in rel.parts or not rel.parts:
        raise Refused(f"{rel} leaves {repo}")
    cur = repo
    for part in rel.parts:
        cur = cur / part
        if cur.is_symlink():
            raise Refused(f"{cur} is a symlink")
    return cur


def write_new(target: Path, data: bytes) -> None:
    """Create `target` with `data` atomically; an existing file is never replaced here."""
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, 0o644)
        try:
            os.link(tmp, target)  # fails if target exists, unlike rename
        except FileExistsError:
            raise
        except OSError:  # a filesystem without hard links: create it exclusively instead
            try:
                with open(target, "xb") as fh:
                    fh.write(data)
            except FileExistsError:
                raise
            except BaseException:  # never leave a part-written file under the real name
                target.unlink(missing_ok=True)
                raise
    finally:
        Path(tmp).unlink(missing_ok=True)


def replace_file(target: Path, data: bytes) -> None:
    """Replace `target` atomically through a hidden temp file that never outlives the call."""
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, 0o644)
        os.replace(tmp, target)
    finally:
        Path(tmp).unlink(missing_ok=True)


def beside(repo: Path, rel: Path, stamp: str) -> Path:
    """`name.<stamp>.ext` (then `-2`, `-3` ...) next to rel, not yet taken, as a repo path."""
    for n in range(1, 100):
        cand = rel.with_name(f"{rel.stem}.{stamp}{'' if n == 1 else f'-{n}'}{rel.suffix}")
        full = repo / cand
        if not full.exists() and not full.is_symlink():
            return cand
    raise Refused(f"no free name beside {rel}")


@dataclass
class Delivery:
    key: str
    version: str
    rel: Path  # where in the repo it goes
    data: bytes
    what: str  # line label


def place(
    repo: Path,
    index: RepoIndex,
    d: Delivery,
    prev: dict[str, str],
    stamp: str,
    owned: frozenset[str] | set[str] = frozenset(),
) -> tuple[str, dict[str, str]]:
    """Write one delivery. Returns the output line tail and the state to record."""
    digest = sha256(d.data)
    if prev.get("sha256") == digest:
        return "SAME", {**prev, "version": d.version}
    found = index.held(d.data)
    if found is not None:
        rec = {"version": d.version, "sha256": digest}
        # schole's own target already holds these bytes (a run that stopped before it saved its
        # state): claim it, so a later update replaces it instead of landing beside it
        claim = found == d.rel and str(found) not in owned  # never another item's file
        return f"PRESENT {found}", {**rec, "path": str(found)} if claim else rec
    rel = d.rel
    target = inside(repo, rel)
    if target.exists():
        ours = prev.get("path") == str(rel)
        if ours:
            try:
                ours = sha256(target.read_bytes()) == prev.get("sha256")
            except OSError:
                ours = False
        if ours:  # unchanged since schole wrote it: the update replaces it
            replace_file(target, d.data)
            index.add(rel, len(d.data))
            return f"UPDATED {rel}", {"version": d.version, "sha256": digest, "path": str(rel)}
        rel = beside(repo, rel, stamp)
        target = inside(repo, rel)
        tail = f"BESIDE {rel}"
    else:
        tail = f"NEW {rel}"
    write_new(target, d.data)
    index.add(rel, len(d.data))
    return tail, {"version": d.version, "sha256": digest, "path": str(rel)}


def announcement(n: dict, tz: tzinfo) -> tuple[str, str]:
    """(file name, markdown) for one announcement: title, time and the full body as text."""
    when = d2l.parse_time(n.get("StartDate"))
    title = d2l.clean(n.get("Title"), 200) or "(untitled)"
    body = html_markdown(str(((n.get("Body") or {}).get("Html")) or ""))
    if not body:
        body = str((n.get("Body") or {}).get("Text") or "").strip()
    day = when.astimezone(tz).strftime("%Y-%m-%d") if when else "undated"
    stamp = when.astimezone(tz).strftime("%a %b %d %Y %H:%M %Z") if when else "undated"
    files = [
        d2l.clean(a.get("FileName"), 120) for a in n.get("Attachments") or [] if isinstance(a, dict)
    ]
    text = f"# {title}\n\nPosted {stamp}.\n\n{body}\n"
    if files:
        text += "\nAttachments: " + ", ".join(files) + "\n"
    return f"{day}-{slug(title, 60)}.md", text


def news_version(n: dict) -> str:
    """An announcement's version from the site's own fields, so a change of time zone or of
    how schole renders it does not deliver it again."""
    body = n.get("Body") or {}
    files = [a.get("FileName") for a in n.get("Attachments") or [] if isinstance(a, dict)]
    raw = [n.get("Title"), body.get("Html"), body.get("Text"), n.get("StartDate"),
           n.get("LastModifiedDate"), files]  # fmt: skip
    return sha256(json.dumps(raw, sort_keys=True, default=str).encode())


def html_markdown(html: str) -> str:
    """Announcement HTML as plain paragraphs, links kept as `text (url)`."""
    html = re.sub(r"(?is)<(script|style)\b.*?</\1>", "", html)
    html = re.sub(
        r'(?is)<a\b[^>]*href="([^"]+)"[^>]*>(.*?)</a>',
        lambda m: f"{m.group(2)} ({m.group(1)})" if m.group(1) not in m.group(2) else m.group(2),
        html,
    )
    html = re.sub(r"(?i)<br\s*/?>", "\n", html)
    html = re.sub(r"(?i)</(p|div|h\d|tr)>", "\n\n", html)
    html = re.sub(r"(?i)<li\b[^>]*>", "\n- ", html)
    text = d2l.html_text(html.replace("\n", "\x00"))  # keep our line breaks through the parser
    text = text.replace("\x00", "\n")
    text = "\n".join(re.sub(r"[ \t]+", " ", ln).strip() for ln in text.splitlines())
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def deliveries(
    get: d2l.Get,
    get_bytes: GetBytes,
    c: d2l.Course,
    sent: dict[str, dict[str, str]],
    tz: tzinfo,
    baseline: dict[str, dict[str, str]] | None = None,
) -> Iterator[Delivery | str]:
    """What is new or updated for one course, as deliveries, or one APIFAIL/SKIP line each.
    With `baseline`, file topics are recorded there as delivered instead of downloaded."""
    status, body = get(f"{d2l.LE}/{c.ou}/content/toc")
    toc = d2l._json(status, body)
    if not isinstance(toc, dict) or not isinstance(toc.get("Modules"), list):
        yield f"APIFAIL toc:{status}"
    else:
        for path, t in fetch.file_topics(toc["Modules"]):
            key = f"{c.ou}:topic:{t['TopicId']}"
            version = str(t.get("LastModifiedDate") or "")
            if key in sent and sent[key].get("version") == version:
                continue
            if baseline is not None:
                baseline[key] = {"version": version, "baseline": "yes"}
                continue
            title = d2l.clean(t.get("Title") or "(untitled)")
            fstatus, data = get_bytes(f"{d2l.LE}/{c.ou}/content/topics/{t['TopicId']}/file")
            if fstatus != 200:
                yield f"APIFAIL {title} :: file:{fstatus}"
                continue
            if len(data) > MAX_BYTES:
                yield f"SKIP {title} :: larger than {MAX_BYTES // 2**20} MB"
                continue
            folder = Path(*[slug(p) for p in path.split(" / ")])
            yield Delivery(key, version, Path(INBOX) / folder / file_name(t.get("Url"), title),
                           data, title)  # fmt: skip
    status, body = get(f"{d2l.LE}/{c.ou}/news/")
    news = d2l._json(status, body)
    if not isinstance(news, list):
        yield f"APIFAIL news:{status}"
        return
    for n in news:
        if not isinstance(n, dict) or not isinstance(n.get("Id"), int) or n.get("IsHidden"):
            continue
        name, text = announcement(n, tz)
        data = text.encode()
        version = news_version(n)
        key = f"{c.ou}:news:{n['Id']}"
        if key in sent and sent[key].get("version") == version:
            continue
        yield Delivery(key, version, Path(INBOX) / "announcements" / name, data, name)


def run(
    get: d2l.Get,
    get_bytes: GetBytes,
    term: str,
    classes: Path,
    sent: dict[str, dict[str, str]],
    now: datetime,
    tz: tzinfo,
    dry_run: bool = False,
    every: bool = False,
    lines: list[str] | None = None,
    state: dict[str, dict[str, str]] | None = None,
) -> tuple[list[str], dict[str, dict[str, str]]]:
    """One line per delivery and per course, and the state to record. A course's first run (no
    file of it recorded yet) records the files already on its site as delivered without
    downloading them, since its repo was filled by hand before; `every` downloads them instead.
    `lines` and `state` are filled in place as the run goes, so a caller whose run is stopped
    by an error still holds every line and record of what landed."""
    get = d2l.guarded(get)
    get_bytes = guarded_bytes(get_bytes)
    lines = [] if lines is None else lines
    state = {k: dict(v) for k, v in sent.items()} if state is None else state
    stamp = now.astimezone(tz).strftime("%Y-%m-%d")
    for c in d2l.courses(get, term):
        name = d2l.clean(c.name)
        repo, why = fetch.course_repo(classes, c.name, c.code)
        if repo is None:
            lines.append(f"COURSE {name} :: no class repo ({why}); nothing downloaded")
            continue
        lines.append(f"COURSE {name} :: repo {d2l.clean(repo.name)}")
        index = RepoIndex(repo)
        read_key = f"{c.ou}:course:read"
        # a course is first until its content tree has read once, even with no file in it
        first = read_key not in sent and not any(k.startswith(f"{c.ou}:topic:") for k in sent)
        toc_read = True
        base: dict[str, dict[str, str]] | None = {} if first and not every else None
        pending = deliveries(get, get_bytes, c, sent, tz, base)
        while True:  # one file in memory at a time
            try:
                d = next(pending)
            except StopIteration:
                break
            except d2l.SiteError as exc:  # this course only: say so and go on
                lines.append(f"APIFAIL {name} :: {d2l.clean(exc, 120)}")
                toc_read = False
                break
            if isinstance(d, str):
                toc_read = toc_read and not d.startswith("APIFAIL toc:")
                lines.append(f"{d.split(' ', 1)[0]} {name} :: {d.split(' ', 1)[1]}")
                continue
            if dry_run:
                found = index.held(d.data)
                where = f"PRESENT {found}" if found else f"WOULD WRITE {d.rel}"
                lines.append(f"FILE {name} :: {d.what} :: {where}")
                continue
            try:
                owned = {v["path"] for k, v in state.items() if k != d.key and "path" in v}
                tail, rec = place(repo, index, d, sent.get(d.key, {}), stamp, owned)
            except (Refused, OSError) as exc:
                lines.append(f"REFUSED {name} :: {d.what} :: {exc}")
                continue
            state[d.key] = rec
            lines.append(f"FILE {name} :: {d.what} :: {tail}")
        if base:
            done = "would be recorded" if dry_run else "recorded"
            lines.append(f"BASELINE {name} :: {len(base)} files on the site {done} as delivered")
        if toc_read and not dry_run:
            state.update(base or {})
            state[read_key] = {"version": stamp}
    return lines, state


FILE_ROUTE = re.compile(re.escape(d2l.LE) + r"/\d+/content/topics/\d+/file")


def guarded_bytes(get_bytes: GetBytes) -> GetBytes:
    """Only a content topic's file, which the text allowlist never admits."""

    def checked(path: str) -> tuple[int, bytes]:
        if not FILE_ROUTE.fullmatch(path):
            raise PermissionError(f"schole refuses to download {path!r}")
        return get_bytes(path)

    return checked
