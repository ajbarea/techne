"""Whether a session here runs the hooks the setup doctor tested.

Claude Code answers most of it: `claude <the session's flags> plugin list --json` names the enabled
plugins, and `claude <flags> doctor` names each settings file it cannot use whole. Neither shows a
switch that turns hooks off, so every place that can hold one is searched here. Nothing here works
out which place wins: one switch that is on, or one place that cannot be read, is "not proven".
https://code.claude.com/docs/en/settings, https://code.claude.com/docs/en/managed-settings

Runs on the system python3, so it stays compatible with 3.9 (macOS's).
"""

from __future__ import annotations

import getpass
import hashlib
import json
import os
import plistlib
import re
import shutil
import stat
import sys
import tempfile
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import NamedTuple

import doctor_lib as d  # ty: ignore[import-not-found]

HOOKS_ON, INSTALLED = "hooks-on", "installed"
# The SHA-256 of each file in hooks/ as this version ships it, in `sha256sum` form.
DIGESTS = Path(__file__).resolve().parent / "hooks.sha256"
LIMIT = 2 * 1024 * 1024  # bytes: what Claude Code allows a --settings file
# Where an organization's settings are, on any system; a folder of another system does not exist.
MANAGED = (
    Path("/etc/claude-code"),
    Path("/Library/Application Support/ClaudeCode"),
    Path("C:/Program Files/ClaudeCode"),
    Path("/mnt/c/Program Files/ClaudeCode"),  # Windows's, as WSL mounts it
)
PROFILES = Path("/Library/Managed Preferences")
REG = (Path("C:/Windows/System32/reg.exe"), Path("/mnt/c/Windows/System32/reg.exe"))
PROC = Path("/proc")
# What can keep phylax's hooks from running, as a settings key or a variable.
KEYS = {
    "disableAllHooks",
    "allowManagedHooksOnly",
    "disableCommandPluginSources",
    "policyHelper",  # a program that makes more settings
}
VARIABLES = {"CLAUDE_CODE_SIMPLE", "CLAUDE_CODE_SAFE_MODE"}
# Session flags: those `claude plugin list` honours too, and those that end the check. A folder
# given with --add-dir can enable plugins, and the list does not show them (2.1.357).
PASSED = {"--settings", "--setting-sources", "--plugin-dir"}
REFUSED = {"--bare", "--safe-mode", "--plugin-url", "--add-dir", "-p", "--print"}
RELOAD = "fix: run /reload-plugins, then /phylax:setup again"
REINSTALL = "fix: reinstall phylax with /plugin, then run /reload-plugins"
SWITCH = "fix: ask the user whether to take it out, then run /phylax:setup again"
CORRECT = "fix: ask the user to correct it (`claude doctor` names bad values), then run this again"
PLAIN = "fix: start `claude` in a terminal, with no other flags, and run /phylax:setup there"
UPDATE = "fix: run `claude update` in a terminal, then /phylax:setup again"
ONE = (
    "fix: ask the user to keep one phylax enabled in /plugin, then to start `claude` in a terminal"
    " with no other flags, and run /phylax:setup there"
)


class Problem(NamedTuple):
    """Why the hooks may not run, and the next step."""

    why: str
    fix: str


class Look(NamedTuple):
    problems: list[Problem]
    lists: list[tuple[Path, list[dict]]]  # what `claude plugin list` says in each folder


# --- the places that can hold a switch ----------------------------------------------------


def load(path: Path) -> dict:
    """The object in the file PATH, empty when there is no file. Raises for any other thing."""
    try:
        if not stat.S_ISREG(os.stat(path).st_mode):
            raise ValueError("not a regular file")
        with open(path, "rb") as fh:
            text = fh.read(LIMIT + 1)
    except (FileNotFoundError, NotADirectoryError):
        return {}
    if len(text) > LIMIT:
        raise ValueError("too large")
    return checked(plistlib.loads(text) if path.suffix == ".plist" else json.loads(text))


def checked(data: object) -> dict:
    if not isinstance(data, dict):
        raise ValueError("not an object")
    return data


def registry(hive: str) -> dict:
    """The policy that Windows keeps under HIVE, on Windows or in WSL. reg.exe exits 1 for none."""
    program = next((str(path) for path in REG if path.is_absolute() and path.is_file()), None)
    if program is None:
        return {}
    key = f"{hive}\\SOFTWARE\\Policies\\ClaudeCode"
    code, out = d.run([program, "query", key, "/v", "Settings", "/reg:64"], merge_stderr=False)
    if code == 1:
        return {}
    found = re.search(r"^\s*Settings\s+REG_\w+\s+(.*)", out, re.DOTALL | re.MULTILINE)
    if code != 0 or not found:
        raise ValueError(f"reg.exe gave no answer (exit {code})")
    return checked(json.loads(found.group(1)))


def main_checkout(folder: Path, env: Mapping[str, str]) -> list[Path]:
    """The main checkout of FOLDER's repository, whose local settings its worktrees use."""
    git = d.which("git")
    argv = [git or "git", "-C", str(folder), "rev-parse", "--git-common-dir"]
    code, out = d.run(argv, merge_stderr=False, env=env)
    if code == 0:
        return [Path(os.path.normpath(folder / out.strip())).parent]
    if any((top / ".git").exists() for top in (folder, *folder.parents)):
        raise ValueError("git could not name its main checkout")
    return []


def files(folders: Sequence[Path]) -> list[Path]:
    """Every settings file a session in one of FOLDERS can read, and those in the folders above."""
    user = Path(os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude"))
    found = [user / "settings.json", user / "remote-settings.json"]
    for folder in (PROFILES, PROFILES / getpass.getuser()):
        found.append(folder / "com.anthropic.claudecode.plist")
    for managed in filter(Path.is_absolute, MANAGED):
        found.append(managed / "managed-settings.json")
        drop_ins = managed / "managed-settings.d"
        if drop_ins.exists():
            found += [drop_ins / name for name in os.listdir(drop_ins) if name.endswith(".json")]
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    for folder in folders:
        for top in (folder, *folder.parents, *main_checkout(folder, env)):
            found += [top / ".claude" / name for name in ("settings.json", "settings.local.json")]
    return list(dict.fromkeys(found))


def switches(data: Mapping) -> list[str]:
    """The switches that are on in DATA, at any depth. A value that is not plainly off is on."""
    found = []
    for key, value in data.items():
        off = str(value).strip().lower() in {"", "0", "false", "no", "off"}
        if (key in KEYS and value is not False) or (key in VARIABLES and not off):
            found.append(key)
        elif isinstance(value, dict):
            found += switches(value)
    return found


def search(name: str, read: Callable[[], Mapping]) -> list[Problem]:
    try:
        return [Problem(f"{key} is on in {name}", SWITCH) for key in switches(read())]
    except Exception as exc:  # each parser has errors of its own
        return [Problem(f"{name} could not be read ({d.first_line(str(exc))})", CORRECT)]


def searched(folders: Sequence[Path]) -> list[Problem]:
    """The switches that are on in any place on this machine, and the places that hide them."""
    found = search("this session's environment", lambda: {**os.environ})
    try:
        paths = files(folders)
    except (OSError, ValueError) as exc:
        return [Problem(f"the settings files could not be listed ({exc})", CORRECT)]
    for path in paths:
        found += search(str(path), lambda path=path: load(path))
    for hive in ("HKLM", "HKCU"):
        found += search(f"the {hive} policy in the registry", lambda hive=hive: registry(hive))
    return found


# --- the session --------------------------------------------------------------------------


def command_line() -> tuple[list[str], bool]:
    """The arguments of this session's process, and whether they are split as they were given."""
    pid = os.environ.get("CLAUDE_PID", "")
    if not pid.isdecimal():
        raise ValueError("this did not run in a Claude Code session")
    if (PROC / pid / "cmdline").is_file():
        raw = (PROC / pid / "cmdline").read_bytes()
        return raw.decode("utf-8", "surrogateescape").split("\0")[1:-1], True
    ask = f"(Get-CimInstance Win32_Process -Filter 'ProcessId={pid}').CommandLine"
    argv = ["ps", "-ww", "-o", "args=", "-p", pid]
    if sys.platform == "win32":
        argv = ["powershell.exe", "-NoProfile", "-Command", ask]
    code, out = d.run(argv, timeout=20)
    if code != 0 or not out.strip():
        raise ValueError("the flags of this session could not be read")
    return out.split()[1:], False


def session() -> tuple[list[str], list[Problem]]:
    """The flags of this session that `claude plugin list` needs too, and what is in the way."""
    try:
        args, exact = command_line()
    except (OSError, ValueError) as exc:
        return [], [Problem(str(exc), PLAIN)]
    flags, found = [], []
    host = os.environ.get("CLAUDE_CODE_ENTRYPOINT", "")
    if host != "cli":
        why = f"an app started this session ({host or 'unnamed'}) and can add settings of its own"
        found.append(Problem(why, PLAIN))
    if os.environ.get("CLAUDE_JOB_DIR"):
        found.append(Problem("a background session can have flags of an earlier one", PLAIN))
    for n, arg in enumerate(args):
        name, given, value = arg.partition("=")
        value = value if given else "".join(args[n + 1 : n + 2])
        inline = name == "--settings" and value.lstrip().startswith("{")
        # A value that `ps` may have split, or a path that depends on a folder, is not passed on.
        sure = exact and (inline or name == "--setting-sources" or os.path.isabs(value))
        sure = sure and "--" not in args[:n]  # what follows is a prompt
        if name in REFUSED or (name in PASSED and not sure):
            found.append(Problem(f"this session was started with {name}", PLAIN))
        elif name == "--restricted":
            flags.append(name)
        elif name in PASSED:
            flags += [name, value]
            if name == "--settings":
                read = json.loads if inline else lambda path: load(Path(path))
                found += search(name, lambda value=value, read=read: checked(read(value)))
    return flags, found


# --- what Claude Code says ----------------------------------------------------------------


def invalid(text: str) -> list[str]:
    """The settings problems that `claude doctor` lists."""
    section = text.partition("\nInvalid settings\n")[2].partition("\n\n")[0]
    return [line[2:] for line in section.splitlines() if line.startswith("- ")]


def ask(folder: Path, flags: Sequence[str], box: Path) -> tuple[list[dict], list[Problem]]:
    """The plugins Claude Code lists in FOLDER, and the settings it says it cannot use whole. It
    also reads one bad file of ours in BOX, so that an answer in new words is not taken as fine."""
    claude = d.which("claude")
    if not claude:
        return [], [
            Problem("claude is not on PATH", "fix: put claude on PATH, then run this again")
        ]
    (box / "settings.json").write_text('{"disableAllHooks": "a text"}', encoding="utf-8")
    env = {**os.environ, "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1"}
    # Claude Code and the npm it asks write their temporary files and logs here.
    env.update(dict.fromkeys(("TMPDIR", "TEMP", "TMP", "npm_config_logs_dir"), str(box)))
    before = os.getcwd()
    os.chdir(folder)
    try:
        with ThreadPoolExecutor(3) as pool:
            calls = [
                ([claude, *flags, "plugin", "list", "--json"], env),
                ([claude, *flags, "doctor"], env),
                ([claude, "doctor"], {**env, "CLAUDE_CONFIG_DIR": str(box)}),
            ]
            run = [pool.submit(d.run, a, 20, merge_stderr=False, env=e) for a, e in calls]
            (listed, rows), (told, text), (tried, trial) = (each.result() for each in run)
    finally:
        os.chdir(before)
    try:
        plugins = json.loads(rows) if listed == 0 else None
    except ValueError:
        plugins = None
    if not isinstance(plugins, list):
        return [], [Problem("`claude plugin list --json` gave no list", UPDATE)]
    if told != 0 or tried != 0 or "disableAllHooks" not in "".join(invalid(trial)):
        return plugins, [Problem("`claude doctor` did not say whether settings are valid", UPDATE)]
    return plugins, [Problem(said, CORRECT) for said in invalid(text)]


def look(start: Path, project: str) -> Look:
    """All of it, for a session that started in PROJECT and now stands in START. Claude Code can
    take its settings from either, so both have to be in order."""
    known = os.path.isabs(project)
    root = Path(project) if known else start
    flags, problems = session()
    if not known:
        problems.append(Problem("the folder this session started in is not known", PLAIN))
    folders, lists = list(dict.fromkeys((root, start))), []
    problems += searched(folders)
    box = Path(tempfile.mkdtemp(prefix="phylax-check-"))
    try:
        for folder in folders:
            plugins, found = ask(folder, flags, box)
            lists.append((folder, plugins))
            problems += found
    finally:
        shutil.rmtree(box, ignore_errors=True)
    return Look(list(dict.fromkeys(problems)), lists)


def hooks_on(seen: Look) -> d.Check:
    if not seen.problems:
        return d.Check(d.OK, HOOKS_ON, "nothing this check can see switches the hooks off")
    detail = "not proven: " + "; ".join(problem.why for problem in seen.problems)
    encoding = sys.stdout.encoding or "utf-8"  # `claude doctor` writes signs some consoles lack
    detail = detail.encode(encoding, "replace").decode(encoding)
    return d.Check(d.MISSING, HOOKS_ON, detail, (seen.problems[0].fix,))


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


def folder_of(row: Mapping) -> Path:
    """The folder a session loads: a plugin from a local marketplace is read where it stands."""
    return Path(str(row.get("readFromFolder") or row.get("installPath")))


def is_phylax(row: Mapping) -> bool:
    """Whether ROW is an enabled phylax. Its manifest's name decides which plugin's hooks run, and
    can differ from the name in its id."""
    if row.get("enabled") is False or str(row.get("id")).endswith("@builtin"):
        return False
    manifest = folder_of(row) / ".claude-plugin" / "plugin.json"
    try:
        named = load(manifest).get("name")
    except Exception as exc:  # what the parser raises
        raise ValueError(f"{manifest} could not be read ({exc})") from exc
    return "phylax" in (named, str(row.get("id")).partition("@")[0])


def applies(row: Mapping, start: Path) -> bool:
    """Whether an install reaches sessions in START: a project's own reaches only that project."""
    project = row.get("projectPath")
    folders = [os.path.realpath(folder) for folder in (start, *start.parents)]
    return not project or os.path.realpath(project) in folders


def installed(plugin: Path, seen: Look) -> d.Check:
    """Whether the tested PLUGIN folder is the one phylax a session here runs."""

    def bad(detail: str, fix: str) -> d.Check:
        return d.Check(d.MISSING, INSTALLED, f"not proven: {detail}", (fix,))

    for start, rows in seen.lists:
        if not rows:
            return bad("Claude Code listed no plugins", UPDATE)
        # A plugin given with a flag that did not load has an error and no name.
        lost = [r for r in rows if r.get("scope") == "session" and r.get("errors")]
        try:
            mine = [r for r in rows if is_phylax(r) and applies(r, start)]
        except ValueError as exc:
            return bad(str(exc), "fix: ask the user to reinstall that plugin with /plugin")
        ids = sorted({str(r.get("id")) for r in mine})
        if len(ids) != 1:
            which = f"several are enabled ({', '.join(ids)})" if ids else "none is enabled here"
            return bad(f"a session runs one phylax, and {which}", ONE)
        if any(r.get("scope") == "project" and ids[0].endswith("@skills-dir") for r in mine):
            return bad("a project's own phylax runs only once you trust the folder", ONE)
        broken = [str(e) for r in (*lost, *mine) for e in r.get("errors") or []]
        if broken:
            return bad(f"Claude Code could not load it whole: {'; '.join(broken)}", REINSTALL)
        for folder in map(folder_of, mine):
            if digests(folder) != digests(plugin):
                return bad(f"this tested {plugin}, but a session can run {folder}", RELOAD)
    detail = f"Claude Code runs one phylax, and its hooks are those tested in {plugin}"
    return d.Check(d.OK, INSTALLED, detail)
