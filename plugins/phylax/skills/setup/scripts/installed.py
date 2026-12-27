"""Whether Claude Code will run the hooks the setup doctor tested: which copy of phylax sessions
load, and whether a setting, a flag or a variable stops plugin hooks.

sources.py reads the places a value can come from. What one of them could not show makes the line
"not proven", so the doctor is not ready.

Runs on the system python3, so it stays compatible with 3.9 (macOS's).
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import NamedTuple

import doctor_lib as d  # ty: ignore[import-not-found]
import sources

HOOKS_ON, INSTALLED = "hooks-on", "installed"
# The SHA-256 of each file in hooks/ as this version ships it, in `sha256sum` form.
DIGESTS = Path(__file__).resolve().parent / "hooks.sha256"
RELOAD = "fix: run /reload-plugins, then /phylax:setup again"
REINSTALL = "fix: reinstall phylax with /plugin, then run /reload-plugins"


class Reach(NamedTuple):
    """What decides whether sessions run phylax's hooks: the settings, and the phylax copies
    Claude Code can load, or why those are unknown."""

    seen: sources.Look
    rows: list[dict]
    why: str


def reach(start: Path, wsl: bool = False) -> Reach:
    seen = sources.look(start, wsl)
    rows, why = copies(start)
    mine = [*session_copies(seen), *rows]
    return Reach(seen, mine, "" if mine else why)


# --- what can stop the hooks --------------------------------------------------------------


def first(key: str, among: Sequence[sources.Settings]) -> sources.Settings | None:
    """The highest level that sets KEY, when it sets it to anything but false. As register.ts
    reads them, a value that is not plainly off counts as on."""
    found = next((s for s in among if key in s.data), None)
    return found if found and found.data[key] is not False else None


def enabling(plugin: str, among: Sequence[sources.Settings]) -> tuple[object, str]:
    """What the highest level that names PLUGIN, a full id, in enabledPlugins says, and where."""
    for level in among:
        said = (level.data.get("enabledPlugins") or {}).get(plugin)
        if said is not None:
            return said, level.path
    return None, ""


def in_env(among: Sequence[sources.Settings]) -> str | None:
    """A variable that stops the hooks, set by the `env` block of a settings file."""
    for name in sources.STOP_VARIABLES:
        said = ((s, (s.data.get("env") or {}).get(name)) for s in among)
        level, value = next(((s, v) for s, v in said if v is not None), (None, ""))
        if level and sources.truthy(value):
            return f"the env block of {level.path} sets {name}"
    return None


def switched_off(view: sources.View, ids: Sequence[str], loads: set[str] | None) -> str | None:
    """Why none of the phylax copies in IDS is enabled in VIEW, or None."""
    why = None
    for plugin in ids:
        said, path = enabling(plugin, view.levels())
        # Only an installed plugin needs a setting that enables it.
        needs = plugin.rpartition("@")[2] not in ("inline", "skills-dir", "synced")
        if said is False:
            why = f"enabledPlugins turns {plugin} off in {path}"
        elif said is None and needs and loads is not None:
            why = f"this session's flags leave out the settings file that enables {plugin}"
        else:
            return None
    return why


def stopped_by(view: sources.View, ids: Sequence[str], loads: set[str] | None) -> str | None:
    """What keeps phylax's hooks from running in VIEW, or None. A copy that the managed settings
    force on, by its full id, is spared by both hook keys, except by a managed disableAllHooks.
    https://code.claude.com/docs/en/settings-reference#disableallhooks"""
    forced = any(enabling(plugin, view.managed)[0] is True for plugin in ids)
    all_off = first("disableAllHooks", view.levels())
    if all_off and (all_off in view.managed or not forced):
        return f"disableAllHooks is on in {all_off.path}"
    # In a merge the strictest source decides this key, else the highest that sets it.
    groups = [[part] for part in view.managed] if view.merged else [view.managed]
    only = next(filter(None, (first("allowManagedHooksOnly", group) for group in groups)), None)
    if only and not forced:
        return f"allowManagedHooksOnly is on in {only.path}, your organization's settings"
    return in_env(view.levels()) or switched_off(view, ids, loads)


def unsure(found: Reach) -> list[str]:
    """What this check could not see that can stop the hooks."""
    notes = list(found.seen.unseen)
    if any(r.get("scope") == "project" and r["id"] == "phylax@skills-dir" for r in found.rows):
        sources.note(notes, "whether you trust this folder, which its own phylax needs")
    for view in found.seen.views:
        level = first("disableCommandPluginSources", view.managed)
        if level:
            what = "whether phylax came from a marketplace command, which it blocks"
            sources.note(notes, f"{what} ({level.path})")
    return notes


def hooks_on(found: Reach, start: Path) -> d.Check:
    flags, ids = found.seen.flags, [str(row["id"]) for row in found.rows]
    for view in found.seen.views:
        why = "; ".join(flags.stops) or stopped_by(view, ids, flags.loads)
        if why:
            mine = view.folder == (flags.folder or start)
            where = "" if mine else f" in a session started in {view.folder}"
            detail = f"{why}, so Claude Code does not run phylax's hooks{where}"
            fix = "fix: ask the user whether to turn it off"
            return d.Check(d.MISSING, HOOKS_ON, detail, (fix,))
    unseen = unsure(found)
    if unseen:
        detail = f"not proven: this check could not see {'; '.join(unseen)}"
        fixes = (sources.INSIDE,) if sources.NO_SESSION in unseen else ()
        return d.Check(d.MISSING, HOOKS_ON, detail, fixes)
    detail = "no settings file, flag or variable of this session switches the hooks off"
    return d.Check(d.OK, HOOKS_ON, detail)


# --- the copy that runs -------------------------------------------------------------------


def digests(plugin: Path) -> dict[str, str]:
    """{name: SHA-256} of the files in PLUGIN's hooks folder. CRLF counts as LF, since git may
    write it on Windows; hidden files and Python's caches are left out."""
    root, found = plugin / "hooks", {}
    for path in root.rglob("*"):
        name = path.relative_to(root)
        if path.is_file() and not any(p[0] == "." or p == "__pycache__" for p in name.parts):
            text = path.read_bytes().replace(b"\r\n", b"\n")
            found[name.as_posix()] = hashlib.sha256(text).hexdigest()
    return found


def shipped() -> dict[str, str]:
    """The digests() of the hooks folder this version ships."""
    lines = DIGESTS.read_text(encoding="utf-8").splitlines()
    return {name: digest for digest, name in (line.split(maxsplit=1) for line in lines)}


def changes(plugin: Path) -> list[str]:
    """How PLUGIN's hooks folder differs from the one this version ships."""
    mine, want = digests(plugin), shipped()
    said = [f"{name} is missing" for name in sorted(want.keys() - mine.keys())]
    said += [f"{name} was added" for name in sorted(mine.keys() - want.keys())]
    both = sorted(mine.keys() & want.keys())
    return said + [f"{name} was changed" for name in both if mine[name] != want[name]]


def same_folder(a: Path, b: Path) -> bool:
    return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))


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


def session_copies(seen: sources.Look) -> list[dict]:
    """The phylax copies this session's flags or variables load, which replace an installed one.
    https://code.claude.com/docs/en/plugins/loading#name-conflicts"""
    rows, manifest = [], Path(".claude-plugin") / "plugin.json"
    for path in seen.flags.plugins:
        if not path.is_dir():
            sources.note(seen.unseen, f"the plugin at {path}, which this session was given")
            continue
        inner = [] if (path / manifest).is_file() else sorted(path.iterdir())
        for folder in (path, *(p for p in inner if p.is_dir())):
            said = sources.read(folder / manifest, seen.unseen)
            if (said[0].data.get("name") if said else folder.name) == "phylax":
                rows.append({"id": "phylax@inline", "enabled": True, "installPath": str(folder)})
    return rows


def folder_of(row: Mapping) -> Path:
    """The folder a session loads: a plugin from a local marketplace is read where it stands."""
    return Path(str(row.get("readFromFolder") or row.get("installPath")))


def installed(plugin: Path, found: Reach) -> d.Check:
    """Whether the tested PLUGIN folder is the one Claude Code will run."""
    if found.why:
        detail = f"not proven: {found.why}, so whether sessions run the tested {plugin} is unknown"
        return d.Check(d.MISSING, INSTALLED, detail)
    on = [r for r in found.rows if r.get("enabled") is not False]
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
    differ = [f for f in elsewhere if digests(f) != digests(plugin)]
    others = ", ".join(str(f) for f in differ or elsewhere)
    if not differ:
        detail = f"Claude Code has {others} installed; its hooks equal the tested ones in {plugin}"
        return d.Check(d.OK, INSTALLED, detail)
    detail = f"this tested {plugin}, but new sessions can run {others}, whose hooks differ"
    return d.Check(d.MISSING, INSTALLED, detail, (RELOAD,))
