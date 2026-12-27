"""Every place Claude Code takes a value from that can switch hooks or a plugin off, read as this
session read them. A place that cannot be read is named in `unseen`, so the doctor says "not
proven" instead of ready.

The table in docs/skills/phylax-setup.md, "What can switch the hooks off", lists the places; a
test plants each one. Where the docs leave open which file counts (the folder the session started
in, a saved copy of organization settings that may have expired), each reading is a View of its
own, and one that stops the hooks is enough.

https://code.claude.com/docs/en/settings#settings-precedence
https://code.claude.com/docs/en/managed-settings#how-claude-code-combines-managed-sources

Runs on the system python3, so it stays compatible with 3.9 (macOS's).
"""

from __future__ import annotations

import getpass
import json
import os
import plistlib
import re
import sys
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from typing import NamedTuple

import doctor_lib as d  # ty: ignore[import-not-found]

# https://code.claude.com/docs/en/managed-settings#where-each-mechanism-stores-the-policy
WINDOWS = "Program Files/ClaudeCode"
MANAGED = Path(
    {"darwin": "/Library/Application Support/ClaudeCode", "win32": f"C:/{WINDOWS}"}.get(
        sys.platform, "/etc/claude-code"
    )
)
PROFILES = Path("/Library/Managed Preferences")
PROFILE = "com.anthropic.claudecode.plist"
REGISTRY = r"SOFTWARE\Policies\ClaudeCode"
REG = Path("/mnt/c/Windows/System32/reg.exe")  # as WSL mounts it
PROC = Path("/proc")
PROJECT_FILES = ("settings.local.json", "settings.json")
# Keys that say how managed sources combine; a source with only these is passed over.
CONTROL = {"managedSourcesBehavior", "wslInheritsWindowsSettings"}
# Start flags, and the variables they set, that keep an installed plugin's hooks from running.
STOP_FLAGS = ("--bare", "--safe-mode")
STOP_VARIABLES = ("CLAUDE_CODE_SIMPLE", "CLAUDE_CODE_SAFE_MODE")
VALUE_FLAGS = ("--settings", "--setting-sources", "--plugin-dir", "--plugin-url")
NO_SESSION = "the flags of a session, since it ran outside one"
INSIDE = "fix: run /phylax:setup in a Claude Code session"


class Settings(NamedTuple):
    """One settings object, and the file or place it came from."""

    path: str
    data: Mapping


class Source(NamedTuple):
    """One managed source: its parts, highest first. An ADMIN source takes part in a merge."""

    parts: list[Settings]
    admin: bool = True
    helper: bool = True  # whether Claude Code runs a policyHelper this source names


class View(NamedTuple):
    """The settings of a session started in FOLDER, highest level first."""

    folder: Path
    managed: list[Settings]
    merged: bool
    rest: list[Settings]

    def levels(self) -> list[Settings]:
        return [*self.managed, *self.rest]


class Flags(NamedTuple):
    """How the session was started: its folder, if known, and what its flags say."""

    folder: Path | None
    stops: list[str]
    settings: list[Settings]
    loads: set[str] | None  # --setting-sources: user, project, local; --restricted: none
    plugins: list[Path]


class Look(NamedTuple):
    views: list[View]
    flags: Flags
    unseen: list[str]


def truthy(value: object) -> bool:
    return str(value).strip().lower() not in {"", "0", "false", "no", "off", "none"}


def config_folder() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude"))


def parsed(text: str | bytes, path: str, unseen: list[str]) -> list[Settings]:
    try:
        data = json.loads(text)
        if not isinstance(data, dict):
            raise ValueError("not a JSON object")
    except ValueError as exc:
        note(unseen, f"{path} ({exc})")
        return []
    return [Settings(path, data)]


def note(unseen: list[str], why: str) -> None:
    if why not in unseen:
        unseen.append(why)


def read(path: Path, unseen: list[str]) -> list[Settings]:
    """The settings file at PATH: one, or none when there is no file."""
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (FileNotFoundError, NotADirectoryError):
        return []
    except (OSError, ValueError) as exc:
        note(unseen, f"{path} ({exc})")
        return []
    return parsed(text, str(path), unseen)


# --- the organization's settings ---------------------------------------------------------


def file_source(folder: Path, unseen: list[str]) -> Source:
    """managed-settings.json, and the drop-in files that a later name lays over it."""
    drop_ins = folder / "managed-settings.d"
    try:
        names = sorted(n for n in os.listdir(drop_ins) if n.endswith(".json") and n[0] != ".")
    except (FileNotFoundError, NotADirectoryError):
        names = []
    except OSError as exc:
        note(unseen, f"{drop_ins} ({exc})")
        names = []
    paths = [*(drop_ins / name for name in reversed(names)), folder / "managed-settings.json"]
    return Source([part for path in paths for part in read(path, unseen)])


def profile_source(unseen: list[str]) -> Source:
    """A macOS configuration profile, for the machine or for this user."""
    parts = []
    for path in (PROFILES / PROFILE, PROFILES / getpass.getuser() / PROFILE):
        try:
            parts.append(Settings(str(path), dict(plistlib.loads(path.read_bytes()))))
        except (FileNotFoundError, NotADirectoryError):
            continue
        except Exception as exc:  # plistlib raises what its parser raises
            note(unseen, f"{path} ({exc})")
    return Source(parts)


def registry_source(hive: str, unseen: list[str]) -> Source:
    """The Windows policy value under HIVE, HKLM or HKCU."""
    path = f"{hive}\\{REGISTRY}"
    text = _reg_exe(path) if sys.platform == "linux" else _winreg(hive)
    if isinstance(text, Exception):
        note(unseen, f"{path} ({text})")
    parts = parsed(text, path, unseen) if isinstance(text, str) else []
    return Source(parts, admin=hive == "HKLM", helper=hive == "HKLM")


def _winreg(hive: str) -> str | OSError | None:
    if sys.platform != "win32":
        return None
    import winreg

    root = {"HKLM": winreg.HKEY_LOCAL_MACHINE, "HKCU": winreg.HKEY_CURRENT_USER}[hive]
    try:
        with winreg.OpenKey(root, REGISTRY, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
            return str(winreg.QueryValueEx(key, "Settings")[0])
    except FileNotFoundError:
        return None
    except OSError as exc:
        return exc


def _reg_exe(path: str) -> str | OSError | None:
    """The value as Windows's own reg.exe prints it, run from WSL. It exits 1 for no value."""
    if not REG.is_file():  # no Windows drive is mounted, so nothing in WSL can read it
        return None
    code, out = d.run([str(REG), "query", path, "/v", "Settings"], merge_stderr=False)
    if code == 1:
        return None
    found = re.search(r"^\s*Settings\s+REG_(?:EXPAND_)?SZ\s+(.*)", out, re.DOTALL | re.MULTILINE)
    if code != 0 or not found:
        return OSError("reg.exe did not run" if code is None else f"reg.exe exit {code}")
    return found.group(1).strip()


def endpoint_sources(wsl: bool, unseen: list[str]) -> list[Source]:
    """The sources on this machine, highest first."""
    files = file_source(MANAGED, unseen)
    if sys.platform == "darwin":
        return [profile_source(unseen), files]
    if sys.platform == "win32":
        return [registry_source("HKLM", unseen), files, registry_source("HKCU", unseen)]
    if not wsl:
        return [files]
    # https://code.claude.com/docs/en/settings-reference#wslinheritswindowssettings
    above = [registry_source("HKLM", unseen), file_source(REG.parents[2] / WINDOWS, unseen)]
    inherits = [value(s.parts, "wslInheritsWindowsSettings") for s in above]
    if not any(v is not None and str(v).lower() != "false" for v in inherits):
        return [files]
    mine = registry_source("HKCU", unseen)
    if str(value(mine.parts, "wslInheritsWindowsSettings")).lower() != "true":
        mine = Source([], admin=False, helper=False)
    return [*above, *([] if any(has_policy(s) for s in above) else [files]), mine]


def saved_source(unseen: list[str]) -> Source:
    """The copy Claude Code keeps of the settings an organization sends from claude.ai. With no
    copy, an interactive session applies none.
    https://code.claude.com/docs/en/server-managed-settings#fetch-and-caching-behavior"""
    parts = read(config_folder() / "remote-settings.json", unseen)
    inner = [p.data["settings"] for p in parts if isinstance(p.data.get("settings"), dict)]
    return Source([Settings(parts[0].path, inner[0])] if inner else parts, helper=False)


def value(parts: Sequence[Settings], key: str) -> object:
    """KEY's value in the first of PARTS that sets it, or None."""
    return next((p.data[key] for p in parts if p.data.get(key) is not None), None)


def has_policy(source: Source) -> bool:
    return any(v is not None and k not in CONTROL for p in source.parts for k, v in p.data.items())


def selected(sources: Sequence[Source], unseen: list[str]) -> tuple[list[Settings], bool]:
    """The managed settings that apply, and whether they are merged from every admin source.
    Otherwise the first source with a policy key applies alone."""
    behaviour = "managedSourcesBehavior"
    says = (s for s in sources if s.admin and (has_policy(s) or value(s.parts, behaviour)))
    top = next(says, None)
    merged = top is not None and value(top.parts, behaviour) == "merge"
    live = [s for s in sources if has_policy(s)]
    chosen = [s for s in live if s.admin] if merged else live[:1]
    for part in (p for s in chosen if s.helper for p in s.parts):
        if part.data.get("policyHelper") is not None:
            note(unseen, f"the settings that the policyHelper in {part.path} makes")
    return [part for source in chosen for part in source.parts], merged


# --- how the session was started ---------------------------------------------------------


def command_line(pid: str) -> tuple[list[str], bool] | None:
    """The arguments of process PID, and whether they are split as they were given."""
    try:
        raw = (PROC / pid / "cmdline").read_bytes()
        return raw.decode("utf-8", "replace").split("\0")[1:], True
    except OSError:
        pass
    if sys.platform == "win32":
        ask = f"(Get-CimInstance Win32_Process -Filter 'ProcessId={pid}').CommandLine"
        code, out = d.run(["powershell.exe", "-NoProfile", "-Command", ask], timeout=20)
    else:
        code, out = d.run(["ps", "-ww", "-o", "args=", "-p", pid])
    return (out.split()[1:], False) if code == 0 and out.strip() else None


def flag_values(args: Sequence[str], exact: bool) -> Iterator[tuple[str, str]]:
    """(flag, its value) for each of ARGS; a flag alone gets the argument after it."""
    for n, arg in enumerate(args):
        if exact and arg == "--":
            return
        name, given, text = arg.partition("=")
        yield name, text if given else "".join(args[n + 1 : n + 2])


def session_flags(start: Path, unseen: list[str]) -> Flags:
    flags = Flags(None, [], [], None, [])
    stops = [name for name in STOP_VARIABLES if truthy(os.environ.get(name, ""))]
    flags.stops.extend(f"{name} is set" for name in stops)
    folders = os.environ.get("CLAUDE_CODE_PLUGIN_DIRS", "").split(os.pathsep)
    paths = [Path(os.path.expanduser(folder)) for folder in folders if folder]
    flags.plugins.extend(path for path in paths if path.is_absolute())
    pid = os.environ.get("CLAUDE_PID", "")
    found = command_line(pid) if pid.isdecimal() else None
    if found is None:
        note(unseen, NO_SESSION if not pid else "the flags this session was started with")
        return flags
    host = os.environ.get("CLAUDE_CODE_ENTRYPOINT", "")
    if host != "cli":
        note(unseen, f"the settings that the app which started this session ({host}) can pass")
    if os.environ.get("CLAUDE_JOB_DIR"):
        note(unseen, "the flags this background session took over")
    try:
        folder = Path(os.readlink(PROC / pid / "cwd"))
    except OSError:
        folder = None
    args, exact = found
    loads: set[str] | None = None
    for name, text in flag_values(args, exact):
        if name in STOP_FLAGS:
            flags.stops.append(f"this session was started with {name}")
        elif name == "--restricted":
            loads = set()
        elif name in ("-p", "--print"):
            note(unseen, "organization settings, which a run with -p can use without saving them")
        elif name in VALUE_FLAGS and not exact:
            note(unseen, f"the value of {name}, which this session was started with")
        elif name == "--settings" and text.lstrip().startswith("{"):
            flags.settings[:] = parsed(text, "--settings", unseen)
        elif name == "--settings":
            path = (folder or start) / os.path.expanduser(text)
            flags.settings[:] = read(path, unseen)
            if not flags.settings:
                note(unseen, f"{path}, given with --settings")
        elif name == "--setting-sources" and loads is None:
            loads = {part.strip() for part in text.split(",")}
        elif name == "--plugin-dir":
            flags.plugins.append((folder or start) / os.path.expanduser(text))
        elif name == "--plugin-url":
            note(unseen, f"the plugin this session loads from {name}")
    return flags._replace(folder=folder, loads=loads)


# --- the project's and the user's settings -----------------------------------------------


def main_checkout(folder: Path, unseen: list[str]) -> Path | None:
    """The root of the main checkout of FOLDER's repository, whose settings.local.json its
    worktrees and subfolders use, found through git's common directory.
    https://code.claude.com/docs/en/settings#where-claude-code-keeps-the-local-file-in-a-git-repository"""
    for top in (folder, *folder.parents):
        dot_git = top / ".git"
        if dot_git.is_dir():
            return top
        if not dot_git.is_file():
            continue
        try:
            own = top / dot_git.read_text(encoding="utf-8").partition("gitdir:")[2].strip()
            shared = own / "commondir"
            if not shared.is_file():
                return top  # a submodule, or a repository kept elsewhere
            return Path(os.path.normpath(own / shared.read_text(encoding="utf-8").strip())).parent
        except (OSError, ValueError) as exc:
            note(unseen, f"{dot_git} ({exc})")
            return top
    return None


def start_folders(start: Path, flags: Flags, user: Path) -> list[Path]:
    """Where the session may have started: here, in the folder its process stands in, or in a
    folder above with settings of its own. The user's own file makes no project."""

    def has_own(folder: Path) -> bool:
        files = (folder / ".claude" / name for name in PROJECT_FILES)
        return any(path.is_file() and path != user for path in files)

    first = [start, *([flags.folder] if flags.folder else [])]
    above = [folder for folder in start.parents if has_own(folder)]
    return list(dict.fromkeys([*first, *above]))


def look(start: Path, wsl: bool = False) -> Look:
    """All of it, for a session that START is a folder of."""
    unseen: list[str] = []
    flags = session_flags(start, unseen)
    endpoint, saved = endpoint_sources(wsl, unseen), saved_source(unseen)
    managed = [selected(endpoint, unseen)]
    if has_policy(saved) or value(saved.parts, "managedSourcesBehavior"):
        managed.append(selected([saved, *endpoint], unseen))
    user = config_folder() / "settings.json"

    def loads(name: str) -> bool:
        return flags.loads is None or name in flags.loads

    views = []
    for folder in start_folders(start, flags, user):
        root = main_checkout(folder, unseen)
        here = folder / ".claude" / PROJECT_FILES[0]
        shared = folder / ".claude" / PROJECT_FILES[1]
        # The main checkout's file wins; in some cases only the start folder's is read.
        for local in ([root / ".claude" / PROJECT_FILES[0], here] if root else [here], [here]):
            paths = [
                *(dict.fromkeys(local) if loads("local") else []),
                *([shared] if loads("project") else []),
                *([user] if loads("user") else []),
            ]
            rest = [part for path in paths for part in read(path, unseen)]
            for policy, merged in managed:
                view = View(folder, policy, merged, [*flags.settings, *rest])
                if view not in views:
                    views.append(view)
    return Look(views, flags, unseen)
