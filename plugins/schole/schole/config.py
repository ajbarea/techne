"""Where schole keeps its files: schole.toml (site, term, timezone, skip list) and the browser
profile."""

from __future__ import annotations

import os
import re
import tempfile
import tomllib
from datetime import datetime, tzinfo
from pathlib import Path
from typing import NamedTuple
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from schole import skiplist

KEYS = {"site", "term", "timezone", "skip", "keep"}
SAVED = ("site", "term", "timezone")  # what schole-login writes; the rest of the file is kept


class ConfigError(Exception):
    pass


class Config(NamedTuple):
    site: str
    term: str
    timezone: str | None
    skip: skiplist.Lists = skiplist.EMPTY


def home() -> Path:
    """SCHOLE_HOME (absolute or ~), else ~/.config/schole."""
    env = os.environ.get("SCHOLE_HOME")
    if not env:
        return Path.home() / ".config" / "schole"
    path = Path(env).expanduser()
    if not path.is_absolute():
        raise ConfigError(f"SCHOLE_HOME must be absolute or start with ~, not {env!r}.")
    return path


def profile(base: Path) -> Path:
    """The browser profile holding the site's sign-in. Private: it is the session."""
    path = base / "profile"
    path.mkdir(parents=True, exist_ok=True)
    os.chmod(base, 0o700)
    os.chmod(path, 0o700)
    return path


def check_site(site: str) -> str:
    parts = urlsplit(site.strip())
    if parts.scheme != "https" or not parts.hostname or parts.path not in ("", "/"):
        raise ConfigError(
            f"site must be the course site's https origin, like https://mycourses.example.edu, "
            f"not {site!r}."
        )
    return f"https://{parts.netloc}"


def check_zone(name: object) -> str:
    if isinstance(name, str) and name and ".." not in name and not name.startswith("/"):
        try:
            ZoneInfo(name)
            return name
        except (ZoneInfoNotFoundError, ValueError):
            pass
    raise ConfigError(
        f'timezone must be an IANA zone name such as "America/New_York", not {name!r}.'
    )


def _read(base: Path) -> tuple[str, dict] | None:
    """schole.toml's text and its parsed TOML, unchecked; None when there is no file."""
    file = base / "schole.toml"
    if not file.is_file():
        return None
    try:
        text = file.read_text(encoding="utf-8-sig")
        return text, tomllib.loads(text)
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        raise ConfigError(f"{file} is not valid TOML: {exc}") from None
    except OSError as exc:
        raise ConfigError(f"cannot read {file}: {exc}") from None


def raw(base: Path) -> dict | None:
    """schole.toml as parsed TOML, unchecked; None when there is no file."""
    found = _read(base)
    return found[1] if found else None


def load(base: Path, lists: bool = True) -> Config:
    """The settings; `lists=False` leaves the skip and keep lists unread, so a malformed entry
    cannot stop a command that never uses them (signing in, fetching files)."""
    file = base / "schole.toml"
    data = raw(base)
    if data is None:
        raise ConfigError(
            f"no {file}. Set the site up first: schole-login --site https://<your course site> "
            "--term <term code>."
        )
    unknown = sorted(set(data) - KEYS)
    if unknown:
        raise ConfigError(
            f"schole.toml has an unknown key {unknown[0]!r}; allowed: {sorted(KEYS)}."
        )
    site = check_site(str(data.get("site") or ""))
    term = data.get("term", "")
    if not isinstance(term, str):
        raise ConfigError('term in schole.toml must be a string, such as "2261".')
    zone = check_zone(data["timezone"]) if "timezone" in data else None
    if not lists:
        return Config(site, term, zone)
    try:
        found = skiplist.Lists(
            *(skiplist.parse(data[t], t) if t in data else () for t in ("skip", "keep"))
        )
    except ValueError as exc:
        raise ConfigError(f"{file}: {exc}") from None
    return Config(site, term, zone, found)


def _q(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def save(base: Path, cfg: Config) -> None:
    """Write site, term and timezone into schole.toml, keeping every other line (the skip list,
    comments) as it was. ConfigError, writing nothing, when that cannot be done exactly or the
    file there is not valid TOML."""
    base.mkdir(parents=True, exist_ok=True)
    file = base / "schole.toml"
    values = {"site": cfg.site, "term": cfg.term, "timezone": cfg.timezone}
    old, before = _read(base) or ("", {})
    text = _with_keys(old, values)
    try:
        after = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        after = {}
    want = {k: v for k, v in values.items() if v is not None}
    kept = {k: v for k, v in before.items() if k not in SAVED}
    if {k: after.get(k) for k in SAVED if k in after} != want or {
        k: v for k, v in after.items() if k not in SAVED
    } != kept:
        raise ConfigError(
            f"could not update {file} without changing its other lines; edit it by hand."
        )
    write_private(file, text)


_TABLE = re.compile(r"\s*\[")
_KEY = re.compile(r"\s*(site|term|timezone)\s*=")


def _with_keys(old: str, values: dict[str, str | None]) -> str:
    """`old` with each saved key's line set to its value (or removed for None). Keys belong
    before the first table header; a key not there yet goes after the last top-level key line,
    so a comment heading the first table stays with it."""
    lines = old.splitlines()
    end = next((i for i, ln in enumerate(lines) if _TABLE.match(ln)), len(lines))
    head, tail, done = [], lines[end:], set()
    for ln in lines[:end]:
        m = _KEY.match(ln)
        if not m:
            head.append(ln)
            continue
        key, value = m.group(1), values[m.group(1)]
        if key not in done and value is not None:
            head.append(f"{key} = {_q(value)}")
        done.add(key)
    cut = len(head)  # blank and comment lines after the last key belong to what follows
    while cut and (not head[cut - 1].strip() or head[cut - 1].lstrip().startswith("#")):
        cut -= 1
    if not cut:  # no key line: a leading comment block ended by a blank line stays on top
        cut = next((i for i, ln in enumerate(head) if not ln.strip()), 0)
    if not lines:
        head.append("# Written by schole-login; edit freely.")
        cut = 1
    new = [f"{k} = {_q(v)}" for k, v in values.items() if k not in done and v is not None]
    rest = head[cut:]
    if tail and not rest:
        rest = [""]
    return "\n".join(head[:cut] + new + rest + tail) + "\n"


def write_private(path: Path, data: str) -> None:
    """Write data atomically at 0600 (mkstemp's mode), through a symlink to its target; an
    interrupted write leaves no partial file."""
    path = Path(os.path.realpath(path))
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def zone(cfg: Config | None) -> tzinfo:
    if cfg and cfg.timezone:
        return ZoneInfo(cfg.timezone)
    for name in (os.environ.get("TZ", "").lstrip(":"), _etc_zone()):
        if name and not name.startswith("/") and ".." not in name:
            try:
                return ZoneInfo(name)
            except (ZoneInfoNotFoundError, ValueError):
                continue
    local = datetime.now().astimezone().tzinfo
    assert local is not None
    return local


def _etc_zone() -> str:
    try:
        return Path("/etc/timezone").read_text().strip()
    except OSError:
        pass
    try:
        target = str(Path("/etc/localtime").resolve())
    except (OSError, RuntimeError):
        return ""
    return target.split("/zoneinfo/", 1)[1] if "/zoneinfo/" in target else ""
