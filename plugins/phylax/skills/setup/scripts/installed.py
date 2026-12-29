"""Whether a session here runs the hooks the setup doctor tested, and what those hooks get from it.

`ready` needs a session made of known parts: every start flag, CLAUDE* variable and settings key is
in harmless.py, Claude Code can use every settings file whole, and one phylax is enabled. Anything
else is "not proven", with its name.

A hook gets the environment of the session's own process and the `env` of the settings files. A
Bash command gets more (.bashrc, CLAUDE_ENV_FILE), so the doctor does not test in its own: Look.env
is a hook's. No list says which variables matter: the hooks run in it, and either work or do not.
https://code.claude.com/docs/en/hooks#hook-input-and-output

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
MANAGED = (Path("/etc/claude-code"), Path("/Library/Application Support/ClaudeCode"))
WINDOWS = (Path("C:/Program Files/ClaudeCode"), Path("/mnt/c/Program Files/ClaudeCode"))
PROFILES = Path("/Library/Managed Preferences")
SAVED = "remote-settings.json"  # the copy of those sent from claude.ai
REG = (Path("C:/Windows/System32/reg.exe"), Path("/mnt/c/Windows/System32/reg.exe"))
PROC = Path("/proc")
# Whose `env` wins, lowest first. UNUSED is that of a folder above, and of Windows's settings: WSL
# takes those only with a key that harmless.py leaves out.
# https://code.claude.com/docs/en/settings#settings-precedence
UNUSED, USER, PROJECT, GIVEN, ADMIN = range(5)
TIMEOUT = 20  # seconds for one answer of Claude Code
RELOAD = "fix: run /reload-plugins, then /phylax:setup again"
REINSTALL = "fix: reinstall phylax with /plugin, then run /reload-plugins"
SWITCH = "fix: ask the user whether to take it out, then run /phylax:setup again"
CORRECT = "fix: ask the user to correct it (`claude doctor` names bad values), then run this again"
PLAIN = "fix: start `claude` in a terminal without it, and run /phylax:setup there"
SESSION = "fix: run /phylax:setup in a Claude Code session in a terminal"
NEW = "fix: start a new session, and run /phylax:setup there"
NOWHERE = "fix: none here; to see a guard at work, ask Claude for a command that the guard refuses"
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
    env: dict[str, str] | None  # what a hook of this session gets, where the system shows it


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
    if not text.strip():
        raise ValueError("the file is empty")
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


def main_checkout(folder: Path) -> list[Path]:
    """The main checkout of FOLDER's repository, whose local settings its worktrees use."""
    git = d.which("git")
    argv = [git or "git", "-C", str(folder), "rev-parse", "--git-common-dir"]
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    code, out = d.run(argv, merge_stderr=False, env=env)
    if code == 0:
        return [Path(os.path.normpath(folder / out.strip())).parent]
    if any((top / ".git").exists() for top in (folder, *folder.parents)):
        raise ValueError("git could not name its main checkout")
    return []


def config_folders(env: Mapping[str, str]) -> list[Path]:
    """The user's config folder in a session with ENV, and the one it would have by default."""
    default = Path(env.get("HOME") or os.path.expanduser("~")) / ".claude"
    return [Path(env.get("CLAUDE_CONFIG_DIR") or default), default]


def files(folders: Sequence[Path], user: Path) -> dict[Path, int]:
    """Every settings file a session in one of FOLDERS can read, with USER's and those in the
    folders above, and whose each is."""
    found = {user / "settings.json": USER, user / SAVED: ADMIN}
    for folder in (PROFILES, PROFILES / getpass.getuser()):
        found[folder / "com.anthropic.claudecode.plist"] = ADMIN
    for top in filter(Path.is_absolute, (*MANAGED, *WINDOWS)):
        whose = UNUSED if top in WINDOWS else ADMIN
        found[top / "managed-settings.json"] = whose
        drop_ins = top / "managed-settings.d"
        names = os.listdir(drop_ins) if drop_ins.exists() else []
        found.update({drop_ins / name: whose for name in names if name.endswith(".json")})
    shared, local = Path(".claude/settings.json"), Path(".claude/settings.local.json")
    for folder in folders:
        main = main_checkout(folder)
        for path in (folder / shared, folder / local, *(top / local for top in main)):
            found[path] = PROJECT
        for path in (top / name for top in (*folder.parents, *main) for name in (shared, local)):
            found.setdefault(path, UNUSED)
    return found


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
    env: list[tuple[int, str, dict[str, str]]]  # each `env` block: whose it is, and its place


def block(data: Mapping) -> dict[str, str]:
    """The `env` of a settings file, as text. Raises for a name or a value no process can have."""
    env = checked(data.get("env") or {})
    env = {k: v if isinstance(v, str) else json.dumps(v) for k, v in env.items()}
    for name, value in env.items():
        if not name or "=" in name or b"\0" in os.fsencode(name + value):
            raise ValueError("a variable that cannot be set")
    return env


def search(settings: Settings, whose: int, place: str, read: Callable[[], Mapping]) -> None:
    """Add what READ finds in PLACE to SETTINGS."""
    try:
        data = read()
        if Path(place).name == SAVED and isinstance(data.get("settings"), dict):
            data = data["settings"]
        settings.problems.extend(judge(data, place))
        settings.env.append((whose, place, block(data)))
        plugins = checked(data.get("enabledPlugins") or {})
        settings.enabled.update({k: place for k, on in plugins.items() if on is not False})
    except Unseen as exc:
        settings.problems.append(Problem(*exc.args))
    except Exception as exc:  # each parser has errors of its own
        why = f"{place} could not be read ({d.first_line(str(exc))})"
        settings.problems.append(Problem(why, CORRECT))


def search_all(settings: Settings, folders: Sequence[Path], user: Path) -> None:
    """Every place on this machine that can hold settings."""
    try:
        found = files(folders, user)
    except (OSError, ValueError) as exc:
        why = f"the settings files could not be listed ({exc})"
        settings.problems.append(Problem(why, CORRECT))
        found = {}
    for path, whose in found.items():
        search(settings, whose, str(path), lambda path=path: load(path))
    for hive in ("HKLM", "HKCU"):
        place = f"the {hive} policy in the registry"
        search(settings, UNUSED, place, lambda hive=hive: registry(hive))


def hook_env(start: Mapping[str, str], settings: Settings) -> dict[str, str]:
    """What a hook gets: START, the environment of the session's process, and each `env` over it.

    Two managed places, or two --settings, that disagree are not proven. So is a project's value
    that this command does not have: Claude Code uses that file only in a trusted folder, and
    keeps some names out of it."""
    env, last = dict(start), {}
    for whose, place, values in sorted(settings.env, key=lambda entry: entry[0]):
        for name, value in values.items() if whose != UNUSED else ():
            other = last.get(name)
            if other and other[0] == whose and whose != PROJECT and env[name] != value:
                why = f"{name} has one value in {other[1]} and another in {place}"
                settings.problems.append(Problem(why, SWITCH))
            env[name], last[name] = value, (whose, place)
    for name, (whose, place) in last.items():
        if whose == PROJECT and os.environ.get(name) != env[name]:
            why = f"this command has another {name} than the env block of {place} gives"
            settings.problems.append(Problem(why, SWITCH))
    return env


# --- the session --------------------------------------------------------------------------


class Process(NamedTuple):
    """The session's own process."""

    program: str  # what to start for the same Claude Code
    args: list[str]
    env: dict[str, str]  # the variables it was started with
    began: float | None  # a time by which it ran, as file times count, or None


def process() -> Process:
    pid = os.environ.get("CLAUDE_PID", "")
    if not pid.isdecimal():
        raise Unseen("this did not run in a Claude Code session", SESSION)
    if not PROC.is_dir():
        raise Unseen("this system does not show the environment that its hooks get", NOWHERE)
    folder = PROC / pid
    try:
        args, pairs = (
            (folder / name).read_bytes().decode("utf-8", "surrogateescape").split("\0")[:-1]
            for name in ("cmdline", "environ")
        )
        env = {name: value for name, _, value in (pair.partition("=") for pair in pairs) if name}
        # By this path the program is the running one, also after an update replaced its file.
        found = Process(str(folder / "exe"), args[1:], env, began(folder))
        other = differences(folder)
    except OSError as exc:
        raise Unseen(f"the process of this session is hidden ({exc})", HIDDEN) from exc
    if "(Claude Code)" not in d.run([found.program, "--version"], timeout=TIMEOUT)[1]:
        raise Unseen(f"process {pid}, which should be this session, is not Claude Code", HIDDEN)
    if other:
        raise Unseen(f"this command and its session differ in: {', '.join(other)}", HIDDEN)
    return found


def began(folder: Path) -> float | None:
    """A time by which the process in FOLDER ran. Its start in `stat` counts the ticks since the
    computer started, and WSL's clock drifts from those by hours. The socket a session makes when
    it starts has a file time, and so has FOLDER, from when something first looked at it."""
    socket = os.environ.get("CLAUDE_CODE_MESSAGING_SOCKET", "")
    try:
        return min(os.stat(socket).st_ctime, os.stat(folder).st_ctime)
    except OSError:
        return None


def differences(folder: Path) -> list[str]:
    """What the process in FOLDER, and so each hook it starts, has another of than this command:
    a namespace (its mounts, network, users), its root folder, a limit, or its rights."""
    namespaces = os.listdir(folder / "ns")

    def seen(of: Path) -> dict[str, str]:
        found = {f"{name} namespace": os.readlink(of / "ns" / name) for name in namespaces}
        found["root folder"] = os.readlink(of / "root")
        found["limits"] = (of / "limits").read_text()
        for line in (of / "status").read_text().splitlines():
            name, _, value = line.partition(":")
            if name in ("Umask", "Uid", "Gid", "Groups", "CapEff", "NoNewPrivs", "Seccomp"):
                found[name] = value
        return found

    its, mine = seen(folder), seen(PROC / "self")
    return sorted(name for name in its.keys() | mine.keys() if its.get(name) != mine.get(name))


def flags_of(process: Process) -> tuple[list[str], list[Problem]]:
    """The --settings values of PROCESS, and each flag that is not known to be harmless."""
    given, found = [], []
    args = iter(process.args)
    for arg in args:
        if arg == "--":
            break  # what follows is a prompt
        if not arg.startswith("-") or arg == "-":
            continue
        name, joined, value = arg.partition("=")
        takes = harmless.FLAGS.get(name)
        if takes and not joined:
            value = next(args, "")
        if name == "--settings" and (is_inline(value) or os.path.isabs(value)):
            given.append(value)
            if not is_inline(value) and changed_since(value, process.began):
                why = "the file given with --settings can have changed since this session read it"
                found.append(Problem(why, NEW if process.began else PLAIN))
        elif takes is None or name == "--settings":
            why = f"this session was started with {d.first_line(name, 40)}"
            found.append(Problem(f"{why}, which is not known to leave the hooks alone", PLAIN))
    return given, found


def changed_since(path: str, began: float | None) -> bool:
    """Whether the file PATH, or a link on the way to it, can have changed since the time BEGAN."""
    try:
        times, ways = [os.stat(path).st_ctime], [Path(path)]
        for way in ways:  # a link adds the way it names
            for link in filter(Path.is_symlink, (way, *way.parents)):
                times.append(os.lstat(link).st_ctime)
                ways.append(link.parent / os.readlink(link))
    except OSError:
        return True
    return began is None or max(times) > began


def variables(process: Process) -> list[Problem]:
    """The CLAUDE* variables of the session, and of this command, that are not known."""
    known = harmless.VARIABLES | harmless.AT_START
    here = filter(is_claudes, os.environ)
    found = unknown(here, known | harmless.IN_A_COMMAND, "this session's environment")
    found += unknown(filter(is_claudes, process.env), known, "the start of this session")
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


def ask(session: Process, given: Sequence[str], box: Path) -> tuple[list[dict], list[Problem]]:
    """The plugins Claude Code lists in this folder with the settings GIVEN to the session, and the
    settings it says it cannot use whole. It also reads one bad file of ours in BOX, so that an
    answer in new words is not taken as fine."""
    flags = [arg for value in given for arg in ("--settings", value)]
    (box / "settings.json").write_text('{"disableAllHooks": "a text"}', encoding="utf-8")
    # Claude Code and the npm it asks write their temporary files and logs here. The first
    # variable keeps both off the network; synced plugins are then not listed: see synced().
    env = {**session.env, "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1"}
    env.update(dict.fromkeys(("TMPDIR", "TEMP", "TMP", "npm_config_logs_dir"), str(box)))
    with ThreadPoolExecutor(3) as pool:
        calls = [
            ([session.program, *flags, "plugin", "list", "--json"], env),
            ([session.program, *flags, "doctor"], env),
            ([session.program, "doctor"], {**env, "CLAUDE_CONFIG_DIR": str(box)}),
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
    session, given, problems = None, [], []
    try:
        session = process()
        given, problems = flags_of(session)
        problems += variables(session)
    except Unseen as exc:
        problems.append(Problem(*exc.args))
    known = os.path.isabs(project) and os.path.isdir(project)
    folders = list(dict.fromkeys((Path(project) if known else start, start)))
    if not known:
        problems.append(Problem("the folder this session started in is not known", SESSION))
    users = config_folders(session.env if session else os.environ)
    settings, lists = Settings(problems, {}, []), []
    for value in given:
        text = value if is_inline(value) else None
        read = (lambda t=text: parsed(t)) if text else (lambda v=value: load(Path(v)))
        search(settings, GIVEN, "--settings", read)
    search_all(settings, folders, users[0])
    problems += synced(users)
    if session is None:
        return Look(list(dict.fromkeys(problems)), [], None)
    env = hook_env(session.env, settings)
    box, before = Path(tempfile.mkdtemp(prefix="phylax-check-")), os.getcwd()
    try:
        for folder in folders:
            os.chdir(folder)
            plugins, found = ask(session, given, box)
            lists.append((folder, plugins))
            problems += found
            # One that is listed as off here can be on in the other folder.
            here = [r for r in plugins if r.get("enabled") is False or applies(r, folder)]
            shown = {r.get("id") for r in here}
            hidden = [i for i in settings.enabled if i not in shown and not i.endswith("@synced")]
            for name in hidden if plugins else ():
                where = f"{name}, enabled in {settings.enabled[name]}"
                why = f"{where}, is not installed for {folder} in `claude plugin list`, which can"
                why += " miss a plugin that loads"
                problems.append(Problem(why, PLUGIN))
    finally:
        os.chdir(before)
        shutil.rmtree(box, ignore_errors=True)
    return Look(list(dict.fromkeys(problems)), lists, env)


def synced(users: Sequence[Path]) -> list[Problem]:
    """A phylax that Claude Code took over from the user's claude.ai account.
    https://code.claude.com/docs/en/plugins/loading#synced-plugins"""
    found = []
    for user in dict.fromkeys(users):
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
            "every start flag, CLAUDE* variable and settings key of this session is known to leave"
            " the hooks alone, and the calls ran in the environment that its hooks get",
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
    """Whether an install reaches sessions in START: a project's own reaches only that project and
    the worktrees of its repository.
    https://code.claude.com/docs/en/worktrees#what-worktrees-share-with-the-main-checkout"""
    project = row.get("projectPath")
    if not project:
        return True
    try:
        main = main_checkout(start)
    except ValueError:  # files() names it
        main = []
    return os.path.realpath(project) in map(os.path.realpath, (start, *start.parents, *main))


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
            which = (
                f"several are enabled ({', '.join(ids)})" if ids else f"none is enabled in {start}"
            )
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
