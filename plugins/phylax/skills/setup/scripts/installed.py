"""Whether Claude Code will run the hooks the setup doctor tested: which copy of phylax it has
installed, and whether a settings file stops plugin hooks.

A settings file is read as Claude Code reads it, highest level first: managed, project local,
shared project, user. The project is the folder the session started in, which no file names, so
every folder from here up that has settings is read as if it were that one. What no file on this
machine shows (a `--settings` flag, settings sent by claude.ai, an MDM profile or the Windows
registry) is outside this check, and the doctor says so.
https://code.claude.com/docs/en/settings#settings-precedence

Runs on the system python3, so it stays compatible with 3.9 (macOS's).
"""

from __future__ import annotations

import filecmp
import json
import os
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import NamedTuple

import doctor_lib as d  # ty: ignore[import-not-found]

HOOKS_ON, INSTALLED = "hooks-on", "installed"
# https://code.claude.com/docs/en/managed-settings#where-each-mechanism-stores-the-policy
MANAGED = Path(
    {
        "darwin": "/Library/Application Support/ClaudeCode",
        "win32": "C:\\Program Files\\ClaudeCode",
    }.get(sys.platform, "/etc/claude-code")
)
RELOAD = "fix: run /reload-plugins, then /phylax:setup again"
REINSTALL = "fix: reinstall phylax with /plugin, then run /reload-plugins"


class Settings(NamedTuple):
    path: Path
    managed: bool
    data: Mapping


PROJECT_FILES = ("settings.local.json", "settings.json")


def project_folders(start: Path) -> list[Path]:
    """The folders from START up, below the home folder, with settings of their own."""
    folders = (start, *start.parents)
    if Path.home() in folders:
        folders = folders[: folders.index(Path.home())]
    return [f for f in folders if any((f / ".claude" / n).is_file() for n in PROJECT_FILES)]


def settings_files(project: Path | None) -> list[tuple[Path, bool]]:
    """(file, managed) for each settings file of a session started in PROJECT, highest first."""
    try:
        parts = sorted((MANAGED / "managed-settings.d").glob("[!.]*.json"), reverse=True)
    except OSError:
        parts = []
    found = [(path, True) for path in (*parts, MANAGED / "managed-settings.json")]
    if project:
        found += [(project / ".claude" / name, False) for name in PROJECT_FILES]
    config = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude")
    return [*found, (Path(config) / "settings.json", False)]


def read_settings(project: Path | None) -> tuple[list[Settings], list[str]]:
    """Each settings file that exists, and the ones that could not be read, with why."""
    found, unread = [], []
    for path, managed in settings_files(project):
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            if not isinstance(data, dict):
                raise ValueError("not a JSON object")
        except FileNotFoundError:
            continue
        except (OSError, ValueError) as exc:
            unread.append(f"{path} ({exc})")
            continue
        found.append(Settings(path, managed, data))
    return found, unread


def stopped_by(levels: list[Settings]) -> str | None:
    """The setting that stops phylax's hooks, or None. As register.ts reads them, a value that is
    not plainly off counts as on. A plugin the managed settings force on is spared by both keys,
    except by a managed disableAllHooks.
    https://code.claude.com/docs/en/settings-reference#disableallhooks"""

    def first(key: str, among: list[Settings]) -> Settings | None:
        """The highest level that sets KEY, when it sets it to anything but false."""
        found = next((s for s in among if key in s.data), None)
        return found if found and found.data[key] is not False else None

    managed = [s for s in levels if s.managed]
    forced = any(
        name.startswith("phylax@") and value is True
        for s in managed
        for name, value in (s.data.get("enabledPlugins") or {}).items()
    )
    all_off = first("disableAllHooks", levels)
    only_managed = first("allowManagedHooksOnly", managed)
    if all_off and (all_off.managed or not forced):
        return f"disableAllHooks is on in {all_off.path}"
    if only_managed and not forced:
        return f"allowManagedHooksOnly is on in {only_managed.path}, your organization's settings"
    return None


def hooks_on(start: Path) -> d.Check:
    unread: list[str] = []
    for project in project_folders(start) or [None]:
        levels, bad = read_settings(project)
        unread += [path for path in bad if path not in unread]
        why = stopped_by(levels)
        if why:
            where = f" in a session started in {project}" if project else ""
            detail = f"{why}, so Claude Code does not run phylax's hooks{where}"
            fix = "fix: ask the user whether to turn it off"
            return d.Check(d.MISSING, HOOKS_ON, detail, (fix,))
    if unread:
        detail = f"cannot tell whether the hooks are switched off: cannot read {', '.join(unread)}"
        return d.Check(d.MISSING, HOOKS_ON, detail)
    return d.Check(d.OK, HOOKS_ON, "no settings file on this machine switches hooks off")


def same_folder(a: Path, b: Path) -> bool:
    return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))


def same_hooks(a: Path, b: Path) -> bool:
    """Whether A and B hold the same hooks folder, byte for byte."""

    def names(root: Path) -> set[str]:
        files = (p for p in (root / "hooks").rglob("*") if p.is_file())
        return {p.relative_to(root).as_posix() for p in files if "__pycache__" not in p.parts}

    mine = names(a)
    if mine != names(b):
        return False
    return not any(filecmp.cmpfiles(a, b, sorted(mine), shallow=False)[1:])


def applies(row: Mapping, start: Path) -> bool:
    """Whether an install reaches sessions in START: a project's own reaches only that project."""
    project = row.get("projectPath")
    return not project or any(same_folder(Path(project), p) for p in (start, *start.parents))


def copies(start: Path) -> tuple[list[dict], str]:
    """The phylax installs `claude plugin list` names for START, or none and why."""
    claude = d.which("claude")
    if not claude:
        return [], "claude is not on PATH"
    code, out = d.run([claude, "plugin", "list", "--json"], timeout=20, merge_stderr=False)
    try:
        rows = json.loads(out) if code == 0 else None
    except ValueError:
        rows = None
    if not isinstance(rows, list):
        return [], f"`claude plugin list --json` gave no list ({d.first_line(out) or code})"
    mine = [r for r in rows if isinstance(r, dict) and str(r.get("id")).startswith("phylax@")]
    mine = [r for r in mine if applies(r, start)]
    return mine, "" if mine else "Claude Code lists no phylax install for this folder"


def folder_of(row: Mapping) -> Path:
    """The folder a session loads: a plugin from a local marketplace is read where it stands."""
    return Path(str(row.get("readFromFolder") or row.get("installPath")))


def installed(plugin: Path, start: Path) -> d.Check:
    """Whether the tested PLUGIN folder is the one Claude Code will run."""
    rows, why = copies(start)
    if why:
        detail = f"{why}, so this cannot tell whether it will run the tested folder, {plugin}"
        return d.Check(d.OPTIONAL, INSTALLED, detail)
    on = [r for r in rows if r.get("enabled") is not False]
    if not on:
        detail = "phylax is switched off in Claude Code, so none of its hooks run"
        return d.Check(d.MISSING, INSTALLED, detail, ("fix: enable it in /plugin", RELOAD))
    broken = [str(e) for r in on for e in r.get("errors") or []]
    if broken:
        detail = f"Claude Code could not load phylax whole: {'; '.join(broken)}"
        return d.Check(d.MISSING, INSTALLED, detail, (REINSTALL,))
    # With several installs for this folder, no field says which one a session runs.
    elsewhere = [f for f in map(folder_of, on) if not same_folder(f, plugin)]
    if not elsewhere:
        return d.Check(d.OK, INSTALLED, f"Claude Code runs the tested folder, {plugin}")
    differ = [f for f in elsewhere if not same_hooks(f, plugin)]
    others = ", ".join(str(f) for f in differ or elsewhere)
    if not differ:
        detail = f"Claude Code has {others} installed; its hooks equal the tested ones in {plugin}"
        return d.Check(d.OK, INSTALLED, detail)
    detail = f"this tested {plugin}, but new sessions can run {others}, whose hooks differ"
    return d.Check(d.MISSING, INSTALLED, detail, (RELOAD,))
