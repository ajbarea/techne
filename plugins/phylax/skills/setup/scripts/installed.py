"""Whether a session here runs the hooks the setup doctor tested.

`ready` needs a session made of known parts: every start flag, CLAUDE* variable and settings key is
in harmless.py, Claude Code can use every settings file whole, and one phylax is enabled. Anything
else is "not proven", with its name. Nothing here works out which setting wins.

Claude Code itself says which plugins are enabled (`claude plugin list --json`) and which settings
it cannot use (`claude doctor`). It is asked through the program this session runs.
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
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import NamedTuple

import doctor_lib as d  # ty: ignore[import-not-found]
import harmless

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
SAVED = "remote-settings.json"  # the copy of those sent from claude.ai
REG = (Path("C:/Windows/System32/reg.exe"), Path("/mnt/c/Windows/System32/reg.exe"))
PROC = Path("/proc")
TIMEOUT = 20  # seconds for one answer of Claude Code
RELOAD = "fix: run /reload-plugins, then /phylax:setup again"
REINSTALL = "fix: reinstall phylax with /plugin, then run /reload-plugins"
SWITCH = "fix: ask the user whether to take it out, then run /phylax:setup again"
CORRECT = "fix: ask the user to correct it (`claude doctor` names bad values), then run this again"
PLAIN = "fix: start `claude` in a terminal without it, and run /phylax:setup there"
SESSION = "fix: run /phylax:setup in a Claude Code session in a terminal"
HIDDEN = "fix: run this outside any sandbox or container that hides the session's process"
INTEROP = "fix: let WSL start Windows programs (interop in /etc/wsl.conf), then run this again"
UPDATE = "fix: run `claude update` in a terminal, then /phylax:setup again"
ONE = "fix: ask the user to keep one phylax enabled in /plugin, then run /reload-plugins"
SYNCED = "fix: ask the user to turn that plugin off on claude.ai, then start a new session"
PLUGIN = "fix: ask the user to install it or to switch it off in /plugin, then run /reload-plugins"


class Problem(NamedTuple):
    """Why the hooks may not run, and the next step."""

    why: str
    fix: str


class Unseen(Exception):
    """Something the check could not see: a Problem's why and fix."""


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
    return checked(plistlib.loads(text)) if path.suffix == ".plist" else parsed(text)


def parsed(text: str | bytes) -> dict:
    return checked(json.loads(text))


def is_inline(value: str) -> bool:
    """Whether --settings got the settings themselves instead of a file's name."""
    return value.lstrip().startswith("{")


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
        raise Unseen(f"the {hive} policy could not be read (reg.exe exit {code})", INTEROP)
    return parsed(found.group(1))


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


def config_folder() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude"))


def files(folders: Sequence[Path]) -> list[Path]:
    """Every settings file a session in one of FOLDERS can read, and those in the folders above."""
    user = config_folder()
    found = [user / "settings.json", user / SAVED]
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


def unknown(names: Iterable[str], known: Collection[str], place: str) -> list[Problem]:
    said = "is not known to leave the hooks alone"
    return [Problem(f"{n} in {place} {said}", SWITCH) for n in names if n not in known]


def is_claudes(name: str) -> bool:
    return name.upper().startswith("CLAUDE")


def judge(data: Mapping, place: str) -> list[Problem]:
    """What a settings file holds that is not known to be harmless."""
    off = {key for key in harmless.WHEN_FALSE if data.get(key) is False}
    env = filter(is_claudes, checked(data.get("env") or {}))
    found = unknown(data, harmless.SETTINGS | off, place)
    return found + unknown(env, harmless.VARIABLES, f"the env block of {place}")


class Settings(NamedTuple):
    problems: list[Problem]
    enabled: dict[str, str]  # {plugin id: a place that enables it}


def search(settings: Settings, place: str, read: Callable[[], Mapping]) -> None:
    """Add what READ finds in PLACE to SETTINGS."""
    try:
        data = read()
        if Path(place).name == SAVED and isinstance(data.get("settings"), dict):
            data = data["settings"]
        settings.problems.extend(judge(data, place))
        plugins = checked(data.get("enabledPlugins") or {})
        settings.enabled.update({k: place for k, on in plugins.items() if on is not False})
    except Unseen as exc:
        settings.problems.append(Problem(*exc.args))
    except Exception as exc:  # each parser has errors of its own
        why = f"{place} could not be read ({d.first_line(str(exc))})"
        settings.problems.append(Problem(why, CORRECT))


def search_all(settings: Settings, folders: Sequence[Path]) -> None:
    """Every place on this machine that can hold settings."""
    try:
        paths = files(folders)
    except (OSError, ValueError) as exc:
        why = f"the settings files could not be listed ({exc})"
        settings.problems.append(Problem(why, CORRECT))
        paths = []
    for path in paths:
        search(settings, str(path), lambda path=path: load(path))
    for hive in ("HKLM", "HKCU"):
        search(settings, f"the {hive} policy in the registry", lambda hive=hive: registry(hive))


# --- the session --------------------------------------------------------------------------


class Process(NamedTuple):
    """The session's own process."""

    program: str  # what to start for the same Claude Code
    args: list[str]
    exact: bool  # whether ARGS are split as they were given
    env: dict[str, str] | None  # the variables it was started with, where the system shows them


def process() -> Process:
    pid = os.environ.get("CLAUDE_PID", "")
    if not pid.isdecimal():
        raise Unseen("this did not run in a Claude Code session", SESSION)
    folder = PROC / pid
    if PROC.is_dir():
        try:
            given = [
                (folder / name).read_bytes().decode("utf-8", "surrogateescape").split("\0")[:-1]
                for name in ("cmdline", "environ")
            ]
            named = os.readlink(folder / "exe")
        except OSError as exc:
            raise Unseen(f"the process of this session is hidden ({exc})", HIDDEN) from exc
        env = {name: value for name, _, value in (pair.partition("=") for pair in given[1])}
        # By this path the program is the running one, also after an update replaced its file.
        found = Process(str(folder / "exe"), given[0][1:], True, env)
    else:
        ask = f"(Get-CimInstance Win32_Process -Filter 'ProcessId={pid}').CommandLine"
        argv = ["ps", "-ww", "-o", "args=", "-p", pid]
        if sys.platform == "win32":
            argv = ["powershell.exe", "-NoProfile", "-Command", ask]
        _, line = d.run(argv, timeout=TIMEOUT)
        split = re.match(r"""\s*("[^"]+"|\S+)(.*)""", line, re.DOTALL)
        named, rest = split.groups() if split else ("", "")
        program = os.environ.get("CLAUDE_CODE_EXECPATH", "")
        found = Process(program, rest.split(), False, None)
    if "claude" not in named.lower() or "(Claude Code)" not in version(found.program):
        raise Unseen(f"process {pid}, which should be this session, is not Claude Code", HIDDEN)
    return found


def version(program: str) -> str:
    return d.run([program, "--version"], timeout=TIMEOUT)[1] if os.path.isabs(program) else ""


def flags_of(process: Process) -> tuple[list[str], list[Problem]]:
    """The --settings values of PROCESS, and each flag that is not known to be harmless."""
    given, found = [], []
    args = iter(process.args)
    for arg in args:
        if process.exact and arg == "--":
            break  # what follows is a prompt
        if not arg.startswith("-") or arg == "-":
            continue
        name, joined, value = arg.partition("=")
        takes = harmless.FLAGS.get(name)
        # `ps` drops an empty value, so what looks like a flag there counts as one.
        if takes and not joined and process.exact:
            value = next(args, "")
        readable = process.exact and (is_inline(value) or os.path.isabs(value))
        if name == "--settings" and readable:
            given.append(value)
        elif takes is None or name == "--settings":
            why = f"this session was started with {d.first_line(name, 40)}"
            found.append(Problem(f"{why}, which is not known to leave the hooks alone", PLAIN))
    return given, found


def variables(process: Process) -> list[Problem]:
    """The CLAUDE* variables of the session, and of this command, that are not known."""
    known = harmless.VARIABLES | harmless.AT_START
    here = filter(is_claudes, os.environ)
    found = unknown(here, known | harmless.IN_A_COMMAND, "this session's environment")
    if process.env is not None:
        found += unknown(filter(is_claudes, process.env), known, "the start of this session")
        if process.env.get("CLAUDE_CONFIG_DIR") != os.environ.get("CLAUDE_CONFIG_DIR"):
            why = "CLAUDE_CONFIG_DIR is not the one this session was started with"
            found.append(Problem(why, SESSION))
    host = os.environ.get("CLAUDE_CODE_ENTRYPOINT", "")
    if host != "cli":
        why = f"an app started this session ({host or 'unnamed'}) and can add settings of its own"
        found.append(Problem(why, SESSION))
    return found


# --- what Claude Code says ----------------------------------------------------------------


def invalid(text: str) -> list[str]:
    """The settings problems that `claude doctor` lists."""
    section = text.partition("\nInvalid settings\n")[2].partition("\n\n")[0]
    return [line[2:] for line in section.splitlines() if line.startswith("- ")]


def ask(program: str, given: Sequence[str], box: Path) -> tuple[list[dict], list[Problem]]:
    """The plugins Claude Code lists in this folder with the settings GIVEN to the session, and the
    settings it says it cannot use whole. It also reads one bad file of ours in BOX, so that an
    answer in new words is not taken as fine."""
    flags = [arg for value in given for arg in ("--settings", value)]
    (box / "settings.json").write_text('{"disableAllHooks": "a text"}', encoding="utf-8")
    # Claude Code and the npm it asks write their temporary files and logs here. The first
    # variable keeps both off the network; synced plugins are then not listed: see synced().
    env = {**os.environ, "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1"}
    env.update(dict.fromkeys(("TMPDIR", "TEMP", "TMP", "npm_config_logs_dir"), str(box)))
    with ThreadPoolExecutor(3) as pool:
        calls = [
            ([program, *flags, "plugin", "list", "--json"], env),
            ([program, *flags, "doctor"], env),
            ([program, "doctor"], {**env, "CLAUDE_CONFIG_DIR": str(box)}),
        ]
        run = [pool.submit(d.run, a, TIMEOUT, merge_stderr=False, env=e) for a, e in calls]
        (listed, rows), (told, text), (tried, trial) = (each.result() for each in run)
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
    try:
        session = process()
    except Unseen as exc:
        return Look([Problem(*exc.args)], [])
    known = os.path.isabs(project) and os.path.isdir(project)
    folders = list(dict.fromkeys((Path(project) if known else start, start)))
    given, problems = flags_of(session)
    problems += variables(session)
    if not known:
        problems.append(Problem("the folder this session started in is not known", SESSION))
    settings, lists = Settings(problems, {}), []
    for value in given:
        text = value if is_inline(value) else None
        search(settings, "--settings", lambda v=value, t=text: parsed(t) if t else load(Path(v)))
    search_all(settings, folders)
    problems += synced()
    box, before = Path(tempfile.mkdtemp(prefix="phylax-check-")), os.getcwd()
    try:
        for folder in folders:
            os.chdir(folder)
            plugins, found = ask(session.program, given, box)
            lists.append((folder, plugins))
            problems += found
            shown = {r.get("id") for r in plugins if applies(r, folder)}
            hidden = [i for i in settings.enabled if i not in shown and not i.endswith("@synced")]
            for name in hidden if plugins else ():
                where = f"{name}, enabled in {settings.enabled[name]}"
                why = f"{where}, is not in `claude plugin list`, which can miss a plugin that loads"
                problems.append(Problem(why, PLUGIN))
    finally:
        os.chdir(before)
        shutil.rmtree(box, ignore_errors=True)
    return Look(list(dict.fromkeys(problems)), lists)


def synced() -> list[Problem]:
    """A phylax that Claude Code took over from the user's claude.ai account.
    https://code.claude.com/docs/en/plugins/loading#synced-plugins"""
    found = []
    for user in dict.fromkeys((config_folder(), Path(os.path.expanduser("~/.claude")))):
        for folder in (user / "plugins" / "synced").glob("*/*"):
            try:  # an update is kept beside the first copy, as NAME~g2
                if is_phylax({"id": folder.name.partition("~")[0], "installPath": folder}):
                    found.append(Problem(f"claude.ai gave a phylax of its own ({folder})", SYNCED))
            except ValueError as exc:
                found.append(Problem(str(exc), SYNCED))
    return found


def hooks_on(seen: Look) -> d.Check:
    if not seen.problems:
        return d.Check(
            d.OK,
            HOOKS_ON,
            "every flag, variable and setting of this session is known to leave the hooks alone",
        )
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

    if not seen.lists:
        return bad("Claude Code could not be asked", seen.problems[0].fix)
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
