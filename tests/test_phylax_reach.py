"""What a session may be made of for the setup doctor to say `ready`: each unknown part is planted
one at a time, and the doctor must then say "not proven" with its name.

CASES is held equal to the table in docs/skills/phylax-setup.md, "What `ready` needs". The session
and its program are stand-ins here; what the real one does is written in installed.py.
"""

from __future__ import annotations

import json
import os
import pathlib
import plistlib
import re
import shutil
import subprocess
import sys
import types

import pytest
from conftest import (
    HOOK_PYTHON,
    ROOT,
    _load,
    claude_session,
    claude_stub,
    doctor_lines,
    run_doctor,
    stub_dir,
)

PHYLAX = ROOT / "plugins" / "phylax"
DOCTOR = PHYLAX / "skills" / "setup" / "scripts" / "doctor.py"
PAGE = ROOT / "docs" / "skills" / "phylax-setup.md"

NEW = {"aKeyOfTomorrow": 1}
PLUGIN = "phylax@techne"
ROW = {"id": PLUGIN, "scope": "user", "enabled": True, "installPath": str(PHYLAX)}
BUILTIN = {"id": "other@builtin", "enabled": True}

USER, SHARED = "config/settings.json", "project/.claude/settings.json"
LOCAL, POLICY = "project/.claude/settings.local.json", "managed/managed-settings.json"
DROP_IN, SAVED = "managed/managed-settings.d/50-x.json", "config/remote-settings.json"
MACHINE = "profiles/com.anthropic.claudecode.plist"
WINDOWS = "c/Program Files/ClaudeCode/managed-settings.json"

# What 2.1.357 puts into the environment of a command, beside CLAUDE_PID and the entry point.
IN_A_COMMAND = """
    CLAUDECODE CLAUDE_CODE_BRIDGE_SESSION_ID CLAUDE_CODE_CHILD_NOTES_DIR CLAUDE_CODE_CHILD_SESSION
    CLAUDE_CODE_EXECPATH CLAUDE_CODE_MESSAGING_SOCKET CLAUDE_CODE_MESSAGING_TOKEN
    CLAUDE_CODE_PERSONS_COREDUMP_FILTER CLAUDE_CODE_SESSION_ATTENDED CLAUDE_CODE_SESSION_ID
    CLAUDE_CODE_STARTER_READS_FOLDER_SETTINGS CLAUDE_CODE_SUPPRESS_SESSION_ATTRIBUTION CLAUDE_EFFORT
""".split()


class World:
    """A machine in a temporary folder: a project, a user, an organization and a session."""

    def __init__(self, top: pathlib.Path, monkeypatch, doctor):
        self.top, self.monkeypatch, self.host = top, monkeypatch, doctor.host
        self.doctor = doctor
        self.project = self.start = self.folder = top / "project"
        self.rows: list[dict] | None = [BUILTIN, ROW]
        self.invalid: list[str] = []
        self.asked: list[str] = []
        self.quiet: set[str] = set()
        self.tmp = top / "tmp"
        monkeypatch.setattr(self.host.tempfile, "tempdir", str(self.tmp))
        for name in ("tmp", "home", "project/src", "bin"):
            (top / name).mkdir(parents=True)
        subprocess.run(["git", "init", "-q", str(self.project)], check=True)
        for name in [name for name in os.environ if name.startswith("CLAUDE")]:
            monkeypatch.delenv(name)
        monkeypatch.setenv("HOME", str(top / "home"))
        monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(top / "config"))
        monkeypatch.setenv("PATH", f"{top / 'bin'}{os.pathsep}{os.environ['PATH']}")
        # Another version, which the session does not run.
        self.write("bin/claude", "#!/bin/sh\nexit 1\n").chmod(0o755)
        windows = top / "c" / "Program Files" / "ClaudeCode"
        monkeypatch.setattr(self.host, "MANAGED", (top / "managed", windows))
        monkeypatch.setattr(self.host, "PROFILES", top / "profiles")
        monkeypatch.setattr(self.host, "PROC", top / "proc")
        monkeypatch.setattr(self.host, "REG", (top / "c" / "Windows" / "System32" / "reg.exe",))
        self.session()

    def write(self, name: str, data) -> pathlib.Path:
        path = self.top / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.suffix == ".plist":
            path.write_bytes(plistlib.dumps(data))
        else:
            path.write_text(data if isinstance(data, str) else json.dumps(data))
        return path

    def session(self, *flags: str, folder: pathlib.Path | None = None, start=None, **env) -> None:
        """A session started with FLAGS in FOLDER, with START in its own environment. A command in
        it also gets ENV."""
        start = {"CLAUDE_CONFIG_DIR": str(self.top / "config"), **(start or {})}
        self.folder = folder or self.project
        given = claude_session(self.top / "proc", "", *flags, **start)
        for name, value in {**given, **env}.items():
            self.monkeypatch.setenv(name, value)

    def reg_exe(self, hive: str = "", data=None, code: int = 1) -> None:
        """Windows's reg.exe, which prints HIVE's value or exits with CODE."""
        line = f"    Settings    REG_SZ    {json.dumps(data)}"
        said = f"case $2 in {hive}*) echo '{line}'; exit 0 ;; esac" if data else ""
        self.write("c/Windows/System32/reg.exe", f"#!/bin/sh\n{said}\nexit {code}\n").chmod(0o755)

    def lines(self) -> list:
        log = self.top / "asked"
        said = f'printf \'%s|%s|%s\\n\' "$PWD" "$*" "${QUIET}" >> \'{log}\''
        stub = claude_stub(self.rows, invalid=self.invalid)
        self.write("proc-claude", f"#!/bin/sh\n{said}\n{stub}\n")
        log.write_text("")
        seen = self.host.look(self.start, str(self.folder))
        asked = [line.rsplit("|", 1) for line in log.read_text().splitlines()]
        self.asked = [line for line, _ in asked if not line.endswith("|--version")]
        self.quiet = {quiet for line, quiet in asked if not line.endswith("|--version")}
        return [self.host.hooks_on(seen), self.host.installed(PHYLAX, seen)]

    def without_proc(self, said: dict[str, str]) -> None:
        """macOS or Windows, whose ps or PowerShell prints SAID["line"]."""
        shutil.rmtree(self.top / "proc")
        real = self.host.d.run

        def run(argv, *args, **kwargs):
            if argv[0] in ("ps", "powershell.exe"):
                assert argv[0] == ("ps" if said["platform"] == "darwin" else "powershell.exe")
                return 0, said["line"]
            return real(argv, *args, **kwargs)

        self.monkeypatch.setattr(self.host.d, "run", run)
        self.monkeypatch.setenv("CLAUDE_CODE_EXECPATH", str(self.top / "proc-claude"))


QUIET = "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"


@pytest.fixture
def world(tmp_path, monkeypatch):
    return World(tmp_path, monkeypatch, _load("phylax_setup_doctor", DOCTOR))


def ready(world) -> bool:
    return [line.status for line in world.lines()] == ["ok", "ok"]


# --- ordinary sessions are ready ----------------------------------------------------------

BRIEF = "Fix the tests -- then run `x --plugin-dir y`.\n--bare is a flag"
LAUNCHED = ["--session-id", "0b7c", "--settings", "{file}", "--model", "opus", "--remote-control"]


@pytest.mark.parametrize(
    "flags",
    [
        [],
        ["--continue"],
        ["--resume", "0b7c"],
        ["--resume=0b7c", "--fork-session"],
        ["--model", "opus"],
        ["--model=opus", "--verbose", "hello"],
        ["--dangerously-skip-permissions", "-c"],
        ["--append-system-prompt", "--setting-sources", "user"],  # a value and a prompt
        ["--settings", '{"model": "opus"}'],
        ["--", "--bare"],
        [*LAUNCHED, "NAME", BRIEF],
    ],
    ids=" ".join,
)
def test_an_ordinary_session_is_ready(world, flags):
    """With the settings, the variables and the files that a machine in use has."""
    file = world.write("worker.json", {"crossSessionInbound": "x", "subagentPromptCacheTtl": "1h"})
    number = {"CLAUDE_CODE_MAX_CONCURRENT_SUBAGENTS": "3"}
    env = {"CLAUDE_CODE_ENABLE_TELEMETRY": "1", "FOO": "bar"}
    world.write(
        USER,
        {
            **{"model": "opus", "permissions": {"allow": []}, "statusLine": {}, "theme": "dark"},
            **{"env": env, "hooks": {"Stop": []}, "extraKnownMarketplaces": {}},
            **{"disableAllHooks": False, "enabledPlugins": {PLUGIN: True, "gone@x": False}},
        },
    )
    world.write(SHARED, {"$schema": "x", "enabledPlugins": {PLUGIN: True}})
    world.write(SAVED, {"settings": {"cleanupPeriodDays": 30}})
    world.write(LOCAL, {"permissions": {}})
    shown = [flag.replace("{file}", str(file)) for flag in flags]
    world.session(*shown, start=number, **env, **dict.fromkeys(IN_A_COMMAND, "1"))
    assert ready(world), world.lines()
    assert not list(world.tmp.iterdir())  # the bad file the check makes is gone


# --- anything else is not proven ----------------------------------------------------------


def writes(name, data):
    return lambda world: world.write(name, data)


def starts(*flags, start=None, **env):
    return lambda world: world.session(*flags, start=start, **env)


def rows(*listed):
    return lambda world: setattr(world, "rows", list(listed))


def linked_worktree(world):
    """A worktree outside the main checkout's folder, made by git itself."""
    main, linked = world.top / "main", world.top / "elsewhere" / "linked"
    git = ["git", "-c", "user.name=x", "-c", "user.email=x@example.com"]
    subprocess.run([*git, "init", "-q", str(main)], check=True)
    subprocess.run([*git, "-C", str(main), "commit", "-q", "--allow-empty", "-m", "x"], check=True)
    subprocess.run([*git, "-C", str(main), "worktree", "add", "-q", str(linked)], check=True)
    world.write("main/.claude/settings.local.json", NEW)
    world.start = linked
    world.session(folder=linked)


def broken_checkout(world):
    shutil.rmtree(world.project / ".git")
    world.write("project/.git", "gitdir: /no/such")


def in_a_subfolder(name):
    def planted(world):
        world.write(name, NEW)
        world.start = world.project / "src"

    return planted


def link_to_zero(world):
    path = world.write(USER, {})
    path.unlink()
    path.symlink_to("/dev/zero")


def fifo(world):
    path = world.write(USER, {})
    path.unlink()
    os.mkfifo(path)


def second_phylax(world, manifest="phylax"):
    """An enabled plugin listed as `mine`, whose manifest may say another name, with no hooks."""
    world.write("mine/hooks/hooks.json", {"hooks": {}})
    world.write("mine/.claude-plugin/plugin.json", {"name": manifest})
    world.rows = [ROW, {"id": "mine@x", "enabled": True, "installPath": str(world.top / "mine")}]


def for_another_project(world):
    """An enabled plugin that is listed only as installed for some other project."""
    world.write(USER, {"enabledPlugins": {"other@x": True}})
    row = {"id": "other@x", "enabled": True, "installPath": "/no/such", "projectPath": "/no/such"}
    world.rows = [ROW, row]


def unreadable_manifest(world):
    second_phylax(world)
    world.write("mine/.claude-plugin/plugin.json", "{")


def wrong_type(world):
    """A value of a wrong type, which makes Claude Code drop the file; `claude doctor` names it."""
    world.write(USER, {"model": 5})
    world.invalid = [f"{world.top / USER} \u203a model: Expected string, but received number"]


def not_a_process(world):
    shutil.rmtree(world.top / "proc" / "42")


def another_program(name, stub):
    """The number in CLAUDE_PID is of a program NAME, which runs STUB."""

    def planted(world):
        world.monkeypatch.setattr(world, "write", lambda *a: None)  # keep lines() off this one
        program = world.top / name
        program.write_text(f"#!/bin/sh\n{stub}\n")
        program.chmod(0o755)
        exe = world.top / "proc" / "42" / "exe"
        exe.unlink()
        exe.symlink_to(program)

    return planted


FILES = {
    "Managed settings files": (POLICY, DROP_IN),
    "Settings sent from claude.ai": (SAVED,),
    "macOS configuration profile": (MACHINE,),
    "Windows settings, also in WSL": (WINDOWS,),
    "User settings": (USER,),
    "Project settings, shared and local": (SHARED, LOCAL),
}
FLAGS, VARIABLES, KEYS = "Start flags", "`CLAUDE*` variables", "Keys in the settings"
BROKEN = "A settings file that is not read whole"
UNLISTED = "A plugin that settings enable and Claude Code does not list"
SEVERAL, NONE = "More than one phylax", "A phylax that is off or not installed"
SYNCED = "A phylax from claude.ai"
HIDDEN = "The session's own process"
SAID = " is not known to leave the hooks alone"
TAKEN = "config/plugins/synced/me/phylax~g2/.claude-plugin/plugin.json"
# (the place, as the docs name it; what is planted; what a line then says)
CASES = [
    *(
        (place, writes(name, NEW), "aKeyOfTomorrow in {top}/" + name + SAID)
        for place in FILES
        for name in FILES[place]
    ),
    *(
        (KEYS, writes(POLICY, {key: value}), f"{key} in {{top}}/{POLICY}{SAID}")
        for key, value in [
            ("disableAllHooks", True),
            ("disableAllHooks", 0),
            ("disableAllHooks", None),
            ("allowManagedHooksOnly", True),
            ("policyHelper", {"path": "/x"}),
        ]
    ),
    ("Settings sent from claude.ai", writes(SAVED, {"settings": NEW}), "in {top}/" + SAVED),
    ("Windows settings, also in WSL", lambda w: w.reg_exe("HKLM", NEW), "in the HKLM policy"),
    ("Windows settings, also in WSL", lambda w: w.reg_exe("HKCU", NEW), "in the HKCU policy"),
    ("Windows settings, also in WSL", lambda w: w.reg_exe(code=5), "could not be read (reg.exe"),
    ("Project settings, shared and local", in_a_subfolder(SHARED), "in {top}/" + SHARED),
    (
        "Project settings, shared and local",
        in_a_subfolder("project/src/.claude/settings.local.json"),
        "in {top}/project/src/",
    ),
    ("Project settings, shared and local", writes(".claude/settings.json", NEW), "{top}/.claude"),
    ("The main checkout's settings, in a worktree", linked_worktree, "in {top}/main/"),
    ("The main checkout's settings, in a worktree", broken_checkout, "could not name its main"),
    (BROKEN, writes(USER, "{"), USER + " could not be read"),
    (BROKEN, writes(POLICY, "[]"), POLICY + " could not be read (not an object)"),
    (BROKEN, writes(USER, {"env": 1}), USER + " could not be read (not an object)"),
    (BROKEN, lambda w: (w.top / USER).mkdir(parents=True), "(not a regular file)"),
    (BROKEN, link_to_zero, "(not a regular file)"),
    (BROKEN, fifo, "(not a regular file)"),
    (BROKEN, writes(USER, json.dumps({"model": "x" * 2**21})), "(too large)"),
    (BROKEN, wrong_type, "model: Expected string"),
    ("`--settings`", starts("--settings", json.dumps(NEW)), "aKeyOfTomorrow in --settings"),
    ("`--settings`", starts(f"--settings={json.dumps(NEW)}"), "aKeyOfTomorrow in --settings"),
    (
        "`--settings`",
        lambda w: w.session("--settings", str(w.write("mine.json", NEW)), "--settings", "{}"),
        "aKeyOfTomorrow in --settings",
    ),
    ("`--settings`", starts("--settings", "mine.json"), "was started with --settings"),
    (FLAGS, starts("--model", "x", "--a-flag-of-tomorrow"), "with --a-flag-of-tomorrow, which"),
    (FLAGS, starts("--a-flag-of-tomorrow=secret"), "with --a-flag-of-tomorrow, which"),
    (FLAGS, starts("--resume", "--a-flag-of-tomorrow"), "with --a-flag-of-tomorrow, which"),
    (FLAGS, starts("--model=x", "-p", "hello"), "with -p, which"),
    (VARIABLES, starts(CLAUDE_CODE_TOMORROW="0"), "TOMORROW in this session's environment" + SAID),
    (VARIABLES, starts(start={"CLAUDE_TOMORROW": "1"}), "TOMORROW in the start of this session"),
    (VARIABLES, starts(start={"CLAUDE_CODE_CHILD_SESSION": "1"}), "in the start of this session"),
    (VARIABLES, starts(start={"CLAUDE_CONFIG_DIR": "/x"}, CLAUDE_CONFIG_DIR="/y"), "DIR is not"),
    (VARIABLES, writes(USER, {"env": {"CLAUDE_TOMORROW": 1}}), "in the env block of {top}/" + USER),
    (VARIABLES, writes(USER, {"env": {"CLAUDE_CONFIG_DIR": "/x"}}), "CLAUDE_CONFIG_DIR in the env"),
    (
        UNLISTED,
        writes(LOCAL, {"enabledPlugins": {"phylax@mine": True}}),
        "phylax@mine, enabled in {top}/" + LOCAL,
    ),
    (UNLISTED, writes(SHARED, {"enabledPlugins": {"other@mine": ["1.x"]}}), "other@mine, enabled"),
    (UNLISTED, for_another_project, "other@x, enabled in {top}/" + USER),
    (
        UNLISTED,
        starts("--settings", json.dumps({"enabledPlugins": {"phylax@mine": True}})),
        "phylax@mine, enabled in --settings",
    ),
    (SYNCED, writes(TAKEN, {"name": "phylax"}), "gave a phylax of its own"),
    (SYNCED, writes(TAKEN.replace("plugin.json", "x"), {}), "gave a phylax of its own"),
    (SYNCED, writes(TAKEN, "{"), "could not be read"),
    (SYNCED, writes("home/.claude/" + TAKEN[7:], {"name": "phylax"}), "a phylax of its own"),
    (
        SEVERAL,
        rows(ROW, {**ROW, "id": "phylax@other"}),
        "several are enabled (phylax@other, phylax@t",
    ),
    (SEVERAL, second_phylax, "several are enabled (mine@x, phylax@techne)"),
    (SEVERAL, rows(ROW, {"id": "phylax@inline", "installPath": "/no/such"}), "(phylax@inline, "),
    (SEVERAL, unreadable_manifest, "mine/.claude-plugin/plugin.json could not be read"),
    (NONE, rows(BUILTIN), "none is enabled here"),
    (NONE, rows({**ROW, "enabled": False}), "none is enabled here"),
    (NONE, rows({**ROW, "projectPath": "/no/such"}), "none is enabled here"),
    (NONE, rows(), "Claude Code listed no plugins"),
    (NONE, lambda w: setattr(w, "rows", None), "gave no list"),
    (NONE, rows({**ROW, "errors": ["Hook load failed"]}), "whole: Hook load failed"),
    (NONE, rows(ROW, {"id": "inline[0]", "scope": "session", "errors": ["No path"]}), "No path"),
    (
        "A project's own phylax, before you trust the folder",
        rows({**ROW, "id": "phylax@skills-dir", "scope": "project"}),
        "only once you trust the folder",
    ),
    *(
        ("An app that starts the session", starts(CLAUDE_CODE_ENTRYPOINT=app), said)
        for app, said in [
            ("claude-vscode", "an app started this session (claude-vscode)"),
            ("claude-desktop", "an app started this session (claude-desktop)"),
            ("sdk-cli", "an app started this session (sdk-cli)"),
            ("", "an app started this session (unnamed)"),
        ]
    ),
    (HIDDEN, not_a_process, "the process of this session is hidden"),
    (HIDDEN, starts(CLAUDE_PID=""), "did not run in a Claude Code session"),
    (HIDDEN, another_program("bash", "echo '2.1 (Claude Code)'"), "process 42, which should be"),
    (HIDDEN, another_program("claude", "echo 'bash 5.2'"), "process 42, which should be"),
]


@pytest.mark.parametrize(
    ("place", "plant", "says"), CASES, ids=[f"{n}-{place}" for n, (place, *_) in enumerate(CASES)]
)
def test_anything_unknown_is_named_and_not_proven(world, place, plant, says):
    plant(world)
    missing = [line for line in world.lines() if line.status == "missing"]
    assert says.format(top=world.top) in "\n".join(line.detail for line in missing), missing
    assert "secret" not in missing[0].detail  # a flag's value stays out
    for line in missing:  # one next step each
        assert line.detail.startswith("not proven: ")
        assert len(line.fixes) == 1 and line.fixes[0].startswith("fix: ")


def test_the_docs_list_every_place():
    section = PAGE.read_text().split("\n## What `ready` needs\n", 1)[1]
    table = re.findall(r"^\| (.+?) \| .+ \|$", section.split("\n## ", 1)[0], re.MULTILINE)
    others = {"`CLAUDE_CODE_SHELL_PREFIX`"}  # tested in test_phylax_probes.py
    assert set(table) - {"What", "---"} == {place for place, *_ in CASES} | others


def test_no_place_outvotes_another(world, subtests):
    """One place turns the hooks off and every other says no: nobody works out who wins."""
    off, on = {"disableAllHooks": True}, {"disableAllHooks": False}
    places = [name for names in FILES.values() for name in names]
    for name in places:
        world.write(name, on)
    assert ready(world), world.lines()
    for name in places:
        with subtests.test(off=name):
            world.write(name, off)
            assert world.lines()[0].status == "missing"
            world.write(name, on)


def test_the_next_step_fits_the_problem(world):
    """A tool that did not start is no reason to correct a settings file."""
    world.reg_exe(code=5)
    assert "interop" in world.lines()[0].fixes[0]
    not_a_process(world)
    assert all("sandbox or container" in line.fixes[0] for line in world.lines())


# --- what Claude Code is asked ------------------------------------------------------------


def test_the_running_program_is_asked_with_the_settings_of_the_session(world):
    """In their order, and nothing else the session was started with."""
    given = str(world.write("mine.json", {"model": "x"}))
    world.session("--model", "x", "--settings", given, '--settings={"model": "y"}', "hello")
    assert ready(world), world.lines()
    here, passed = f"{world.project}|", f'--settings {given} --settings {{"model": "y"}}'
    want = {f"{here}{passed} plugin list --json", f"{here}{passed} doctor", f"{here}doctor"}
    assert set(world.asked) == want
    assert world.quiet == {"1"}  # no question goes to the network


def test_no_question_to_claude_code_waits_long(world):
    real, waits = world.host.d.run, []

    def run(argv, timeout=10, **kwargs):
        waits.append(timeout)
        return real(argv, timeout, **kwargs)

    world.monkeypatch.setattr(world.host.d, "run", run)
    assert ready(world)
    assert len(waits) > 4 and max(waits) <= 30


def test_a_crash_of_the_check_is_not_ready(world):
    def look(*args):
        raise RuntimeError("x")

    world.monkeypatch.setattr(world.host, "look", look)
    argv = ["block_pkill_full=true", f"project={world.project}"]
    options, values = world.doctor.parse_options(argv), world.doctor.parse_values(argv)
    found = world.doctor.checks(world.doctor.d.detect_platform(), options, values)
    status = {line.name: line.status for line in found}
    assert (status["hooks-on"], status["installed"]) == ("missing", "missing")


def test_claude_code_is_asked_in_the_first_folder_and_in_the_current_one(world):
    """Which of the two it reads its settings from depends on how the session got here."""
    world.start = world.top / "home"
    world.lines()
    folders = {line.partition("|")[0] for line in world.asked}
    assert folders == {str(world.project), str(world.top / "home")}
    # An install for this project does not reach the other folder.
    world.rows = [{**ROW, "projectPath": str(world.project)}]
    assert world.lines()[1].status == "missing"
    world.start = world.project / "src"
    assert world.lines()[1].status == "ok"


def test_the_folder_a_session_started_in_has_to_be_known(world):
    world.lines()
    for given in ("", ".", "${CLAUDE_PROJECT_DIR}", "project", str(world.top / "no-such")):
        line = world.host.hooks_on(world.host.look(world.start, given))
        assert line.status == "missing" and "is not known" in line.detail


@pytest.mark.parametrize("said", ["", "All settings are fine", "exit 1", "exit 1 with flags"])
def test_an_answer_in_new_words_is_not_taken_as_fine(world, said):
    """`claude doctor` has to name a bad file of the check's own before its silence counts."""
    real = world.host.d.run

    def run(argv, *args, **kwargs):
        if said == "exit 1 with flags":
            return (1, "") if argv[-2:] == ["{}", "doctor"] else real(argv, *args, **kwargs)
        if argv[-1] == "doctor":
            return (1, "") if said == "exit 1" else (0, said)
        return real(argv, *args, **kwargs)

    world.monkeypatch.setattr(world.host.d, "run", run)
    world.session("--settings", "{}")
    line, _ = world.lines()
    assert line.status == "missing" and "did not say whether settings are valid" in line.detail


def test_a_copy_with_other_hooks_is_not_the_tested_one(world):
    folder = second_phylax(world) or world.top / "mine"
    world.rows = [{**ROW, "readFromFolder": str(folder)}]
    assert f"a session can run {folder}" in world.lines()[1].detail


def test_a_plugin_with_another_name_is_not_phylax(world):
    second_phylax(world, "other")
    world.write(TAKEN.replace("phylax~g2", "other"), {"name": "other"})
    assert ready(world), world.lines()


def test_flags_that_only_ps_shows_are_never_split_by_guess(world, subtests):
    """macOS and Windows give one line, so a value with a space in it is not known."""
    said: dict[str, str] = {}
    world.without_proc(said)
    for platform in ("darwin", "win32"):
        fake = types.SimpleNamespace(platform=platform, stdout=sys.stdout)
        world.monkeypatch.setattr(world.host, "sys", fake)
        for line, status in [
            ("claude\n", "ok"),
            ("claude --continue\n", "ok"),
            ("claude --resume 0b7c\n", "ok"),
            ("claude --model opus\n", "ok"),
            ('"C:\\Program Files\\claude.exe" --model opus\n', "ok"),
            ("claude --bare\n", "missing"),
            ("claude --append-system-prompt a -- b --bare\n", "missing"),
            ("claude --append-system-prompt --setting-sources user\n", "missing"),
            ("claude --settings /a b.json\n", "missing"),
            ("claude --settings=/a b.json\n", "missing"),
            ("bash --login\n", "missing"),
            ("\n", "missing"),
        ]:
            with subtests.test(platform=platform, line=line):
                said.update(platform=platform, line=line)
                assert world.lines()[0].status == status, world.lines()


@pytest.mark.parametrize("program", ["", "claude", "/no/such"])
def test_without_the_running_program_nothing_is_proven(world, program):
    """Not even with a `claude` on PATH, which can be another version."""
    world.without_proc({"platform": "darwin", "line": "claude\n"})
    world.monkeypatch.setattr(
        world.host, "sys", types.SimpleNamespace(platform="darwin", stdout=sys.stdout)
    )
    assert ready(world)
    world.write("bin/claude", f"#!/bin/sh\n{claude_stub([ROW])}\n")
    world.monkeypatch.setenv("CLAUDE_CODE_EXECPATH", program)
    assert [line.status for line in world.lines()] == ["missing", "missing"]


def test_a_sign_the_console_lacks_is_a_line_and_no_crash(world):
    wrong_type(world)
    stdout = types.SimpleNamespace(encoding="ascii")
    world.monkeypatch.setattr(
        world.host, "sys", types.SimpleNamespace(platform="linux", stdout=stdout)
    )
    assert "settings.json ? model" in world.lines()[0].detail


# --- the whole check ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("flags", "status", "says"),
    [
        ([], "ok", "every flag, variable and setting of this session is known"),
        (["--settings", json.dumps(NEW)], "missing", "aKeyOfTomorrow in --settings"),
    ],
)
def test_the_doctor_reads_the_flags_of_its_own_session(tmp_path, flags, status, says):
    proc = tmp_path / "proc"
    done = run_doctor(
        DOCTOR,
        "block_pkill_full=true",
        f"project={tmp_path}",
        path=stub_dir(tmp_path, {"python3": f'exec "{HOOK_PYTHON}" "$@"'}, ("git", "cat", "grep")),
        home=tmp_path,
        env=claude_session(proc, claude_stub([ROW]), *flags),
        proc=proc,
    )
    found = doctor_lines(done)["hooks-on"]
    assert found[0] == status and says in found[1]
    assert done.stdout.splitlines()[-1] == (
        "result: ready" if status == "ok" else "result: missing hooks-on"
    )


@pytest.mark.skipif(not pathlib.Path("/proc/self/exe").exists(), reason="needs Linux's /proc")
def test_a_real_process_that_is_not_claude_code_is_not_taken_for_the_session(tmp_path):
    """It is called `claude`, and its number stands in CLAUDE_PID."""
    argv = ["claude", "-c", "import sys; sys.stdin.read()"]
    with subprocess.Popen(argv, executable=sys.executable, stdin=subprocess.PIPE) as session:
        done = run_doctor(
            DOCTOR,
            "block_pkill_full=true",
            f"project={tmp_path}",
            path=stub_dir(tmp_path, {"claude": claude_stub([ROW])}, ("git", "cat", "grep")),
            home=tmp_path,
            env={"CLAUDE_PID": str(session.pid), "CLAUDE_CODE_ENTRYPOINT": "cli"},
        )
        assert session.stdin
        session.stdin.close()
    found = doctor_lines(done)["hooks-on"]
    assert found[0] == "missing" and "is not Claude Code" in found[1]


# --- the shipped files --------------------------------------------------------------------


@pytest.fixture
def copy(tmp_path):
    skipped = shutil.ignore_patterns("__pycache__", "evals", "eval-fixtures", "tests")
    return pathlib.Path(shutil.copytree(PHYLAX, tmp_path / "copy", ignore=skipped))


def test_the_digests_are_those_of_the_shipped_hooks(world):
    """After a change to a hook, write them again:
    cd plugins/phylax/hooks && git ls-files | xargs sha256sum > ../skills/setup/scripts/hooks.sha256
    """
    assert world.host.digests(PHYLAX) == world.host.shipped()
    assert {"register.ts", "hooks.json"} <= world.host.shipped().keys()


def test_any_file_that_differs_from_the_shipped_one_is_named(world, copy):
    assert world.host.changes(copy) == []
    for path in sorted((copy / "hooks").iterdir()):
        before = path.read_bytes()
        path.write_bytes(before + b"\n")
        assert world.host.changes(copy) == [f"{path.name} was changed"]
        path.unlink()
        assert world.host.changes(copy) == [f"{path.name} is missing"]
        path.write_bytes(before)
    # A module beside the hooks would be imported in place of Python's own.
    (copy / "hooks" / "json.py").write_text("")
    assert world.host.changes(copy) == ["json.py was added"]


def test_line_endings_and_caches_are_no_change(world, copy):
    """git can write CRLF on Windows, Python writes caches, and a Mac writes .DS_Store."""
    for path in (copy / "hooks").iterdir():
        path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
    (copy / "hooks" / "__pycache__").mkdir()
    (copy / "hooks" / "__pycache__" / "budget.pyc").write_bytes(b"x")
    (copy / "hooks" / ".DS_Store").write_bytes(b"x")
    assert world.host.changes(copy) == []
    world.rows = [{"id": PLUGIN, "enabled": True, "installPath": str(copy)}]
    assert [line.status for line in world.lines()] == ["ok", "ok"]


def test_an_update_brings_its_own_digests(tmp_path, copy):
    """A later version with other hooks is judged by the digests it ships, not by these."""
    module = copy / "hooks" / "register.ts"
    module.write_text(module.read_text() + "// the next version\n")
    host = _load("phylax_next_doctor", copy / DOCTOR.relative_to(PHYLAX)).host

    def changed():
        code = "import sys; sys.path[:0] = sys.argv[1:3]; import installed, pathlib; "
        code += "print(installed.changes(pathlib.Path(sys.argv[3])))"
        scripts = str(copy / DOCTOR.parent.relative_to(PHYLAX))
        argv = [HOOK_PYTHON, "-B", "-c", code, scripts, str(copy / "_shared"), str(copy)]
        return subprocess.run(argv, capture_output=True, text=True, check=True).stdout.strip()

    assert changed() == "['register.ts was changed']"
    written = "".join(f"{digest}  {name}\n" for name, digest in host.digests(copy).items())
    (copy / DOCTOR.parent.relative_to(PHYLAX) / "hooks.sha256").write_text(written)
    assert changed() == "[]"
