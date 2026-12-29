"""~/.claude/techne.toml: the one reader and roster rules every techne script shares.

load() returns the parsed table, or None when there is no file, and raises a ConfigError when a
file is there but cannot be used. Each caller decides what that means: the sisters audit exits
with the message, the board hook does nothing, repo_kind reads the repo as team. Imports on
python3 3.9; parsing needs tomllib (3.11), and below it load() raises NeedsTomllib.
"""

from __future__ import annotations

import os
import re
import stat
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

MAX_BYTES = 1 << 20  # a config or skill-context file is a few KB; past this it is not one


def techne_toml() -> Path:
    return Path.home() / ".claude" / "techne.toml"


class ConfigError(Exception):
    """techne.toml is there but cannot be used; the message says why, in one line."""


class NeedsTomllib(ConfigError):
    """python3 below 3.11 has no TOML parser."""


class ConfigUnreadable(ConfigError):
    """The file cannot be opened or read: permissions, a broken link, a folder."""


class ConfigInvalid(ConfigError):
    """The file is read but is not valid TOML, or its roster is malformed."""


class Unusable(Exception):
    """A file that is there but not one to read: the message completes "<path> ..."."""


def read_regular(path: Path, limit: int = MAX_BYTES) -> bytes | None:
    """The bytes of PATH, or None when there is no file. Only a regular file under LIMIT bytes is
    read, so a link to /dev/zero or a FIFO can neither hang nor fill memory: the file is opened
    without blocking and checked through that open descriptor, so it cannot be swapped between
    the check and the read. Raises Unusable for a broken link, anything not a regular file, or a
    file over LIMIT; OSError when unreadable."""
    try:
        # O_BINARY: without it Windows reads in text mode and stops at a ^Z byte.
        flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOCTTY", 0)
        fd = os.open(path, flags | getattr(os, "O_BINARY", 0))
    except (FileNotFoundError, NotADirectoryError):
        if path.is_symlink():
            raise Unusable("is a link to a missing file") from None
        return None
    try:
        regular = stat.S_ISREG(os.fstat(fd).st_mode)
    except OSError:
        os.close(fd)
        raise
    if not regular:  # a device, FIFO or folder
        os.close(fd)
        raise Unusable("is not a regular file")
    with os.fdopen(fd, "rb") as f:
        raw = f.read(limit + 1)
    if len(raw) > limit:
        raise Unusable(f"is over {limit} bytes")
    return raw


def load(path: Path | None = None) -> dict | None:
    """The parsed techne.toml, or None when there is no file. A broken link is unreadable, not
    absent: the roster it points at may hold a team entry."""
    path = path or techne_toml()
    try:
        raw = read_regular(path, MAX_BYTES)
    except Unusable as exc:
        raise ConfigUnreadable(f"cannot read {path}: it {exc}") from None
    except OSError as exc:
        raise ConfigUnreadable(f"cannot read {path}: {exc.strerror or exc}") from exc
    if raw is None:
        return None
    try:
        import tomllib
    except ImportError as exc:  # python3 below 3.11, as on stock macOS
        raise NeedsTomllib(f"python3 {sys.version.split()[0]} cannot read {path}") from exc
    try:
        return tomllib.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise ConfigInvalid(f"{path} is not valid TOML ({exc})") from exc


# research(2026-12): a GitHub login is letters, digits and hyphens, at most 39 characters, not
# starting or ending with a hyphen (https://docs.github.com/en/enterprise-cloud@latest/admin/
# managing-iam/iam-configuration-reference/username-considerations-for-external-authentication;
# legacy logins with "--" still exist, so they pass). A repository name is letters, digits, '-',
# '_' and '.', and never "." or ".." (unverified: no GitHub doc lists it;
# https://github.com/dead-claudia/github-limits). klepsydra's review_queue.py reads the same field.
REPO = re.compile(r"([A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?)/([A-Za-z0-9._-]{1,100})")
GIT_TIMEOUT = 10


def folder_name(name: str) -> bool:
    """Whether NAME is one folder name, so workspace_root/NAME stays under workspace_root."""
    return bool(name) and name not in (".", "..") and "/" not in name and "\\" not in name


def sisters(cfg: dict, path: Path | None = None) -> list[dict]:
    """The [[sisters]] tables, [] when there are none. A roster that is there but malformed
    raises ConfigInvalid rather than dropping entries, since a dropped entry may be a team one."""
    where = path or techne_toml()
    roster = cfg.get("sisters", [])
    if not isinstance(roster, list) or not all(isinstance(s, dict) for s in roster):
        raise ConfigInvalid(f"sisters in {where} must be a list of tables")
    seen: set[str] = set()
    for number, sister in enumerate(roster, 1):
        check_entry(sister, number, where)
        key = sister["name"].lower()
        if key in seen:  # two entries for one name would resolve to two folders
            raise ConfigInvalid(f"[[sisters]] entry {number} in {where} repeats the name {key!r}")
        seen.add(key)
    return roster


def check_entry(sister: dict, number: int, where: Path) -> None:
    """Raise ConfigInvalid when one [[sisters]] table (the NUMBERth in WHERE) is malformed."""
    name = sister.get("name")
    if not isinstance(name, str) or not name:
        raise ConfigInvalid(f"[[sisters]] entry {number} in {where} has no name")
    if not folder_name(name):  # checkout() joins it to the root
        raise ConfigInvalid(
            f"[[sisters]] entry {number} in {where}: name {name!r} must be one folder name"
        )
    entry = f"[[sisters]] entry {number} ({name}) in {where}"
    if "path" in sister:
        own_path(sister, entry)
    if "repo" in sister:
        own_repo(sister, entry)


def entry_named(cfg: dict, name: str, path: Path | None = None) -> dict | None:
    """The [[sisters]] table named NAME, checked alone, or None when there is none. For a reader
    that wants one sister: a malformed entry elsewhere does not hide this one. Raises
    ConfigInvalid when this entry, or the list holding it, is malformed."""
    where = path or techne_toml()
    roster = cfg.get("sisters", [])
    if not isinstance(roster, list):
        raise ConfigInvalid(f"sisters in {where} must be a list of tables")
    same = [
        (number, sister)
        for number, sister in enumerate(roster, 1)
        if isinstance(sister, dict)
        and isinstance(sister.get("name"), str)
        and sister["name"].lower() == name.lower()
    ]
    if len(same) > 1:  # which of them is meant cannot be told, as sisters() refuses too
        raise ConfigInvalid(f"[[sisters]] entry {same[1][0]} in {where} repeats the name {name!r}")
    for number, sister in same:
        if sister["name"] == name:
            check_entry(sister, number, where)
            return sister
    return None


def own_path(sister: dict, entry: str = "a [[sisters]] entry") -> Path | None:
    """The entry's own `path`, `~` expanded, or None when it has none. Raises ConfigInvalid for a
    path that is not a string, is empty, names an unknown `~user`, or is relative: a relative path
    would resolve against whatever folder a script runs in."""
    raw = sister.get("path")
    if raw is None:
        return None
    if not isinstance(raw, str) or not raw:
        raise ConfigInvalid(f"{entry}: path must be a non-empty string")
    return _absolute(raw, f"{entry}: path")


def _absolute(raw: str, what: str) -> Path:
    """RAW as an absolute Path with `~` expanded, or ConfigInvalid naming WHAT: a `~user` that
    names nobody here, a relative path (it would resolve against whatever folder a script runs
    in), or a NUL byte, which no file system path holds and every os call refuses."""
    if "\0" in raw:
        raise ConfigInvalid(f"{what} {raw!r} holds a NUL byte")
    try:
        path = Path(raw).expanduser()
    except RuntimeError as exc:  # Path.expanduser on an unknown ~user
        raise ConfigInvalid(f"{what} {raw!r} names no home folder here") from exc
    if not path.is_absolute():
        raise ConfigInvalid(f"{what} {raw!r} must be absolute or start with ~")
    return path


def real(path: Path) -> Path:
    """PATH with every link followed, as far as it goes. Never raises on a link loop, where
    Path.resolve does before 3.13, so one odd roster entry never stops a reader of the others."""
    return Path(os.path.realpath(path))


def own_repo(sister: dict, entry: str = "a [[sisters]] entry") -> tuple[str, str] | None:
    """The entry's own `repo = "owner/name"`, or None when it has none. Raises ConfigInvalid for
    anything that is not one GitHub owner/name."""
    raw = sister.get("repo")
    if raw is None:
        return None
    found = REPO.fullmatch(raw) if isinstance(raw, str) else None
    if not found or found.group(2) in (".", ".."):
        raise ConfigInvalid(f'{entry}: repo {raw!r} must be "owner/name" as on GitHub')
    return found.group(1), found.group(2)


def required(cfg: dict, path: Path | None = None) -> tuple[Path, str, list[dict]]:
    """(workspace_root, github_user, [[sisters]]) for a script that needs all three. Raises
    ConfigInvalid naming the first that is missing or of the wrong type."""
    where = path or techne_toml()
    for key in ("workspace_root", "github_user", "sisters"):
        if key not in cfg:
            raise ConfigInvalid(f"{where} has no {key}")
    roster = sisters(cfg, where)
    ws, me = workspace_root(cfg), github_user(cfg)
    if ws is None:
        raise ConfigInvalid(f"workspace_root in {where} must be a path")
    if me is None:
        raise ConfigInvalid(f"github_user in {where} must be a login")
    return ws, me, roster


def kind_of(sister: dict) -> str:
    """A [[sisters]] entry's kind, lowercased: "team", "solo" or ""."""
    return str(sister.get("kind", "")).strip().lower()


def is_team(sister: dict) -> bool:
    return kind_of(sister) == "team"


def is_active(sister: dict) -> bool:
    """Whether the sister is in the active roster; status is read in any case, as kind is."""
    return str(sister.get("status", "active")).strip().lower() == "active"


def workspace_root(cfg: dict) -> Path | None:
    """workspace_root with `~` expanded, or None when it is absent or not a string. Raises
    ConfigInvalid for a `~user` that names nobody on this machine, or a relative path, which
    would resolve against whatever folder a script runs in."""
    root = cfg.get("workspace_root")
    if not isinstance(root, str):
        return None
    if not root:
        raise ConfigInvalid("workspace_root is empty")
    return _absolute(root, "workspace_root")


def github_user(cfg: dict) -> str | None:
    user = cfg.get("github_user")
    return user if isinstance(user, str) and user else None


def checkout(cfg: dict, sister: dict) -> Path | None:
    """Where the roster says this sister's checkout is: its `path` when it has one, else
    workspace_root/<name>; None when it has no path and there is no workspace_root. The one place
    that rule lives: every reader of the roster asks here. Not resolved, so a link stays a link."""
    path = own_path(sister)
    if path is not None:
        return path
    root = workspace_root(cfg)
    return root / sister["name"] if root else None


def named_checkout(workspace: Path, name: str, path: Path | None = None) -> Path:
    """NAME's checkout for a read-only reader handed a workspace and a roster name (the sisters
    preamble's "$WORKSPACE" NAME, catchup's bare name): checkout() of the entry by that name in
    techne.toml (PATH, else ~/.claude/techne.toml), with WORKSPACE as its workspace_root, else
    WORKSPACE/NAME, as also when that entry or the file is unusable. Other entries are not read,
    so a malformed one elsewhere changes nothing here."""
    try:
        cfg = load(path)
        sister = entry_named(cfg, name, path) if cfg is not None else None
        if cfg is not None and sister is not None:
            found = checkout({**cfg, "workspace_root": str(workspace)}, sister)
            if found is not None:
                return found
    except ConfigError:
        pass
    return workspace / name


def slug(cfg: dict, sister: dict) -> tuple[str, str] | None:
    """The sister's GitHub (owner, name): its `repo` when it has one (a repo an organization owns),
    else (github_user, <name>); None when it has no repo and there is no github_user."""
    repo = own_repo(sister)
    if repo is not None:
        return repo
    me = github_user(cfg)
    return (me, sister["name"]) if me else None


def same_slug(a: tuple[str, str] | None, b: tuple[str, str] | None) -> bool:
    """Whether two (owner, name) pairs name one repo; GitHub ignores case in both."""
    return bool(a and b) and (a[0].lower(), a[1].lower()) == (b[0].lower(), b[1].lower())


def matches(cfg: dict, sister: dict, checkouts: set[Path], found: tuple[str, str] | None) -> bool:
    """Whether a repo is this sister: one of its CHECKOUTS (resolved here) is the sister's
    checkout, or its GitHub slug FOUND is the sister's slug (another clone), case-insensitive."""
    path = checkout(cfg, sister)
    if path is not None and real(path) in {real(p) for p in checkouts}:
        return True
    return same_slug(found, slug(cfg, sister))


def _git(path: Path, *args: str) -> tuple[str | None, str]:
    """One git call in PATH with the caller's repo overrides dropped: its stdout, or None when it
    failed, and the first line of what it said on failure (git's own reason, such as dubious
    ownership, or the timeout)."""
    here = str(Path(__file__).resolve().parent)
    if here not in sys.path:  # loaded by file path: git_env sits beside this file
        sys.path.append(here)
    from git_env import without_repo_overrides

    env = {**without_repo_overrides(), "GIT_TERMINAL_PROMPT": "0", "GIT_NO_LAZY_FETCH": "1"}
    try:
        proc = subprocess.run(
            ["git", "-C", str(path), *args],
            capture_output=True, text=True, env=env, timeout=GIT_TIMEOUT, check=False,
        )  # fmt: skip
    except subprocess.TimeoutExpired:
        return None, f"git took over {GIT_TIMEOUT} s"
    except OSError as exc:
        return None, str(exc)
    if proc.returncode == 0:
        return proc.stdout.strip(), ""
    return None, next(iter(proc.stderr.strip().splitlines()), "")


def checkout_refusal(
    cfg: dict,
    sister: dict,
    roster: list[dict],
    canonical: Callable[[tuple[str, str]], tuple[str, str]] = lambda s: s,
) -> str | None:
    """Why the sister's checkout must not be acted on, or None. A script that changes a sister's
    checkout (removes its branches or worktrees) asks first, and skips the sister on a reason:
    a wrong path is never guessed around. Refused: no checkout, a path that is missing or not a
    folder, a folder that is not the main checkout of its repository (a subfolder or a linked
    worktree), one that is or sits inside another roster entry's checkout, and one whose origin
    is not the sister's slug. CANONICAL maps a slug to the one GitHub now answers for (a renamed
    or transferred repo), and is asked only when the two differ as written. It never raises: a
    path the filesystem cannot answer for (a link loop, an unreadable folder) is a reason too, so
    one bad entry never stops the other sisters' checks."""
    try:
        return _refusal(cfg, sister, roster, canonical)
    except (OSError, RuntimeError, ValueError) as exc:  # a reason for any path, never a crash
        return f"{checkout(cfg, sister)} cannot be checked: {exc}"


def _refusal(
    cfg: dict,
    sister: dict,
    roster: list[dict],
    canonical: Callable[[tuple[str, str]], tuple[str, str]],
) -> str | None:
    path = checkout(cfg, sister)
    if path is None:
        return "has no path and techne.toml has no workspace_root"
    if not path.is_dir():
        if path.is_symlink() and not path.exists():
            return f"{path} is a link to a missing folder"
        return f"{path} is not a folder" if path.exists() else f"{path} does not exist"
    here = real(path)
    # One call that git before 2.31 answers too (no --path-format): the top of the working tree,
    # then the git and common dirs, relative to PATH when git prints them so. A main checkout is
    # its own top and its git dir is the common one; that holds for a `.git` file
    # (--separate-git-dir) too, and fails for a subfolder and for a linked worktree.
    out, why = _git(path, "rev-parse", "--show-toplevel", "--git-dir", "--git-common-dir")
    found = out.splitlines() if out else []
    if len(found) != 3:
        return f"{path} is not a git checkout" + (f" ({why})" if why else "")
    top, gitdir, common = (real(Path(path, f)) for f in found)
    if top != here:
        return f"{path} is not the top of its repository ({top} is)"
    if gitdir != common:
        main = common.parent if common.name == ".git" else common
        return f"{path} is a linked worktree, not the main checkout ({main} is)"
    for other in roster:
        if other is sister:
            continue
        there = checkout(cfg, other)
        if there is None:
            continue
        there = real(there)
        if here == there:
            return f"{path} is also the checkout of [[sisters]] {other['name']!r}"
        if here.is_relative_to(there):
            return f"{path} is inside the checkout of [[sisters]] {other['name']!r} ({there})"
    want = slug(cfg, sister)
    if want is None:
        return "has no repo and techne.toml has no github_user"
    url, _ = _git(path, "remote", "get-url", "origin")
    from git_env import github_slug  # on sys.path once _git has run

    have = github_slug(url) if url else None
    if have is None:
        return f"{path} has no GitHub origin"
    if not same_slug(have, want) and not same_slug(canonical(have), canonical(want)):
        return (
            f"{path} has origin {'/'.join(have)}, not {'/'.join(want)} → fix its path, or set "
            f'repo = "{"/".join(have)}" in its [[sisters]] entry'
        )
    return None
