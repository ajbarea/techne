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
import time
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

# What 2.1.357 puts into the environment of a command, beside those of claude_session().
IN_A_COMMAND = """
    CLAUDECODE CLAUDE_CODE_BRIDGE_SESSION_ID CLAUDE_CODE_CHILD_NOTES_DIR CLAUDE_CODE_CHILD_SESSION
    CLAUDE_CODE_EXECPATH CLAUDE_CODE_MESSAGING_TOKEN
    CLAUDE_CODE_PERSONS_COREDUMP_FILTER CLAUDE_CODE_SESSION_ATTENDED CLAUDE_CODE_SESSION_ID
    CLAUDE_CODE_STARTER_READS_FOLDER_SETTINGS CLAUDE_EFFORT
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
        monkeypatch.setattr(self.host, "MANAGED", (top / "managed",))
        monkeypatch.setattr(self.host, "WINDOWS", (windows,))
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
        own = {name: os.environ[name] for name in ("HOME", "PATH", "CLAUDE_CONFIG_DIR")}
        start = {**own, **(start or {})}
        self.folder = folder or self.project
        given = claude_session(self.top / "proc", "", *flags, **start)
        for name, value in {**given, **own, **env}.items():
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
    env["CLAUDE_CODE_SUPPRESS_SESSION_ATTRIBUTION"] = "1"
    world.write(
        USER,
        {
            **{"model": "opus", "permissions": {"allow": []}, "statusLine": {}, "theme": "dark"},
            **{"env": env, "hooks": {"Stop": []}, "extraKnownMarketplaces": {}},
            **{"disableAllHooks": False, "enabledPlugins": {PLUGIN: True, "gone@x": False}},
            **{"effortLevel": "high", "defaultShell": "bash", "spellcheck": False},
        },
    )
    # Claude Code does not list a synced plugin while it is kept off the network.
    world.write(SHARED, {"$schema": "x", "enabledPlugins": {PLUGIN: True, "notes@synced": True}})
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


def linked_worktree(world, name="settings.local.json", data=NEW):
    """A worktree outside the main checkout's folder, made by git itself."""
    main, linked = world.top / "main", world.top / "elsewhere" / "linked"
    git = ["git", "-c", "user.name=x", "-c", "user.email=x@example.com"]
    subprocess.run([*git, "init", "-q", str(main)], check=True)
    subprocess.run([*git, "-C", str(main), "commit", "-q", "--allow-empty", "-m", "x"], check=True)
    subprocess.run([*git, "-C", str(main), "worktree", "add", "-q", str(linked)], check=True)
    world.write(f"main/.claude/{name}", data)
    world.start = linked
    world.session(folder=linked)


def broken_checkout(world):
    shutil.rmtree(world.project / ".git")
    world.write("project/.git", "gitdir: /no/such")


def two_places(*names):
    """Settings files that give one variable two values."""

    def planted(world):
        for name in names:
            world.write(name, {"env": {"FOO": name}})

    return planted


def in_a_subfolder(name, data=NEW):
    def planted(world):
        world.write(name, data)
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


def another_program(world):
    """The number in CLAUDE_PID is of a program that is not Claude Code."""
    world.monkeypatch.setattr(world, "write", lambda *a: None)  # keep lines() off this one
    (world.top / "proc-claude").write_text("#!/bin/sh\necho 'bash 5.2'\n")


def of_the_session(name, text):
    """The session's process has another NAME in its /proc folder than this command."""

    def planted(world):
        path = world.top / "proc" / "42" / name
        path.unlink()
        path.symlink_to(text) if name in ("root", "ns/mnt") else path.write_text(text)

    return planted


def another_user(world):
    of_the_session("status", "Name:\ty\nUmask:\t0022\nUid:\t2\t2\t2\t2\n")(world)


def given_file(change):
    """A --settings file, and what happens to it once the session has started."""

    def planted(world):
        file = world.write("mine.json", {"disableAllHooks": True})
        world.session("--settings", str(file))
        time.sleep(0.05)
        change(world, file)

    return planted


def replaced_link(world, file):
    """The file was a link, and the link now names an older file."""
    old = world.write("old.json", {})
    link = world.top / "link.json"
    link.symlink_to(file)
    time.sleep(0.05)
    world.session("--settings", str(link))
    time.sleep(0.05)
    link.unlink()
    link.symlink_to(old)


def moved_folder(world, file):
    """The file is in a folder behind two links, and the second now names another folder."""
    for name in ("v1", "v2"):
        world.write(f"{name}/s.json", {})
    (world.top / "current").symlink_to("latest")
    (world.top / "latest").symlink_to("v1")
    world.session("--settings", str(world.top / "current" / "s.json"))
    time.sleep(0.05)
    (world.top / "latest").unlink()
    (world.top / "latest").symlink_to("v2")


def target_of_a_link(world, file):
    link = world.top / "link.json"
    link.symlink_to(file)
    world.session("--settings", str(link))
    time.sleep(0.05)
    file.write_text("{}")


def without_a_socket(world):
    world.session("--settings", str(world.write("mine.json", {})))
    (world.top / "proc" / "42.sock").unlink()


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
HIDDEN, PLACE = "The session's own process", "Where that process runs"
ENV = "The variables that a hook gets"
UNSAVED = "CLAUDE_CODE_SKIP_PROMPT_HISTORY"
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
    *(
        ("Project settings, shared and local", writes(name, NEW), "in {top}/" + name)
        for name in (".claude/settings.json", ".claude/settings.local.json")
    ),
    ("The main checkout's settings, in a worktree", linked_worktree, "in {top}/main/"),
    (
        "The main checkout's settings, in a worktree",
        lambda w: linked_worktree(w, "settings.json"),
        "in {top}/main/",
    ),
    ("The main checkout's settings, in a worktree", broken_checkout, "could not name its main"),
    (BROKEN, writes(USER, "{"), USER + " could not be read"),
    (BROKEN, writes(USER, "\n"), USER + " could not be read (the file is empty)"),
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
    # The session then writes no transcript, which a hook reads.
    (VARIABLES, starts(start={UNSAVED: "1"}), UNSAVED + " in the start of this session" + SAID),
    (VARIABLES, writes(USER, {"env": {UNSAVED: "1"}}), UNSAVED + " in the env block of {top}/"),
    (ENV, writes(SHARED, {"env": {"FOO": "secret"}}), "another FOO than the env block of {top}/"),
    (ENV, writes(LOCAL, {"env": {"PATH": "/nowhere"}}), "another PATH than the env block of {top}"),
    (ENV, in_a_subfolder(SHARED.replace("project", "project/src"), {"env": {"FOO": "1"}}), "FOO"),
    (ENV, two_places(POLICY, DROP_IN), "FOO has one value in {top}/"),
    (ENV, two_places(POLICY, SAVED), "FOO has one value in {top}/"),
    (ENV, two_places(POLICY, MACHINE), "FOO has one value in {top}/"),
    (
        ENV,
        starts("--settings", '{"env": {"FOO": "1"}}', "--settings", '{"env": {"FOO": "2"}}'),
        "FOO has one value in --settings and another in --settings",
    ),
    (BROKEN, writes(USER, {"env": {"A=B": "x"}}), "(a variable that cannot be set)"),
    (BROKEN, writes(USER, {"env": {"": "x"}}), "(a variable that cannot be set)"),
    (BROKEN, writes(USER, {"env": {"FOO": "a\0b"}}), "(a variable that cannot be set)"),
    (BROKEN, writes(USER, '{"env": {"FOO": "\\ud800"}}'), USER + " could not be read"),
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
    (NONE, rows(BUILTIN), "none is enabled in {top}/project"),
    (NONE, rows({**ROW, "enabled": False}), "none is enabled in {top}/project"),
    (NONE, rows({**ROW, "projectPath": "/no/such"}), "none is enabled in {top}/project"),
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
    ("`--settings`", given_file(lambda w, f: f.write_text("{}")), "changed since this session"),
    ("`--settings`", given_file(lambda w, f: f.unlink()), "changed since this session"),
    ("`--settings`", given_file(replaced_link), "changed since this session"),
    ("`--settings`", given_file(moved_folder), "changed since this session"),
    ("`--settings`", given_file(target_of_a_link), "changed since this session"),
    ("`--settings`", without_a_socket, "changed since this session"),
    (HIDDEN, not_a_process, "the process of this session is hidden"),
    (HIDDEN, lambda w: shutil.rmtree(w.top / "proc"), "does not show the environment"),
    (HIDDEN, starts(CLAUDE_PID=""), "did not run in a Claude Code session"),
    (HIDDEN, another_program, "process 42, which should be"),
    (PLACE, of_the_session("ns/mnt", "mnt:[2]"), "session differ in: mnt namespace"),
    (PLACE, of_the_session("root", "/box"), "session differ in: root folder"),
    (PLACE, of_the_session("limits", "Max processes 1 1 processes\n"), "differ in: limits"),
    (PLACE, another_user, "session differ in: Uid"),
]


@pytest.mark.parametrize(
    ("place", "plant", "says"), CASES, ids=[f"{n}-{place}" for n, (place, *_) in enumerate(CASES)]
)
def test_anything_unknown_is_named_and_not_proven(world, place, plant, says):
    plant(world)
    missing = [line for line in world.lines() if line.status == "missing"]
    assert says.format(top=world.top) in "\n".join(line.detail for line in missing), missing
    assert "secret" not in missing[0].detail  # the value of a flag or a variable stays out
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
    without_a_socket(world)  # a new session would have none either
    assert "in a terminal without it" in world.lines()[0].fixes[0]
    given_file(lambda w, f: f.write_text("{}"))(world)
    assert "start a new session" in world.lines()[0].fixes[0]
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


def test_a_settings_file_behind_links_that_stayed_is_known(world):
    world.write("v1/s.json", {})
    (world.top / "latest").symlink_to("v1")
    (world.top / "current").symlink_to("latest")
    time.sleep(0.05)
    world.session("--settings", str(world.top / "current" / "s.json"))
    assert ready(world), world.lines()


def test_no_question_to_claude_code_waits_long(world):
    real, waits = world.host.d.run, []

    def run(argv, timeout=10, **kwargs):
        waits.append(timeout)
        return real(argv, timeout, **kwargs)

    world.monkeypatch.setattr(world.host.d, "run", run)
    assert ready(world)
    assert len(waits) > 4 and max(waits) <= 30


@pytest.mark.parametrize("broken", ["look", "installed"])
def test_a_crash_of_the_check_is_not_ready(world, broken):
    def crash(*args):
        raise RuntimeError("x")

    assert ready(world), world.lines()
    world.monkeypatch.setattr(world.host, broken, crash)
    argv = ["block_pkill_full=true", f"project={world.project}"]
    options, values = world.doctor.parse_options(argv), world.doctor.parse_values(argv)
    # The check takes on the environment of the session, which ends with this test.
    world.monkeypatch.setattr(os, "environ", dict(os.environ))
    found = world.doctor.checks(world.doctor.d.detect_platform(), options, values)
    status = {line.name: line.status for line in found}
    assert status["installed"] == "missing"
    assert status["hooks-on"] == ("missing" if broken == "look" else "ok")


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


def test_a_plugin_of_the_main_checkout_reaches_a_worktree_beside_it(world):
    linked_worktree(world, data={"enabledPlugins": {PLUGIN: True, "other@x": True}})
    main = {"scope": "local", "projectPath": str(world.top / "main")}
    other = {"id": "other@x", "enabled": True, "installPath": "/no/such"}
    world.rows = [{**ROW, **main}, {**other, **main}]
    assert ready(world), world.lines()


def test_a_plugin_of_the_first_folder_can_be_off_in_the_current_one(world):
    """Claude Code lists it there as disabled, so it is not one that the list leaves out."""
    world.write(LOCAL, {"enabledPlugins": {"other@x": True}})
    world.start = world.top / "home"
    row = {"id": "other@x", "installPath": "/no/such", "projectPath": str(world.project)}
    real = world.host.ask
    monkeypatch = world.monkeypatch

    def ask(*given):
        _, problems = real(*given)
        return [ROW, {**row, "enabled": pathlib.Path.cwd() == world.project}], problems

    monkeypatch.setattr(world.host, "ask", ask)
    assert ready(world), world.lines()


def test_the_folder_a_session_started_in_has_to_be_known(world):
    world.lines()
    for given in ("", ".", "${CLAUDE_PROJECT_DIR}", "project", str(world.top / "no-such")):
        line = world.host.hooks_on(world.host.look(world.start, given))
        assert line.status == "missing" and "is not known" in line.detail


@pytest.mark.parametrize(
    "said", ["", "All settings are fine", "exit 1", "with flags", "for the bad file"]
)
def test_an_answer_in_new_words_is_not_taken_as_fine(world, said):
    """`claude doctor` has to name a bad file of the check's own before its silence counts."""
    real = world.host.d.run

    def run(argv, *args, **kwargs):
        if said in ("with flags", "for the bad file"):  # it answers as ever, but exits 1
            mine = argv[-1] == "doctor" and (argv[-2] == "{}") == (said == "with flags")
            code, out = real(argv, *args, **kwargs)
            return (1 if mine else code), out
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


def test_a_system_without_proc_still_names_what_is_wrong(world):
    """macOS and Windows: never `ready`, but a switch that is on is named all the same."""
    shutil.rmtree(world.top / "proc")
    world.write(USER, {"disableAllHooks": True})
    said = world.lines()[0].detail
    assert "does not show the environment" in said and "disableAllHooks in" in said


# --- what a hook gets ---------------------------------------------------------------------


def hook_env(world) -> dict[str, str]:
    world.lines()
    env = world.host.look(world.start, str(world.folder)).env
    assert env is not None
    return env


def test_each_env_block_counts_in_claude_codes_order(world):
    """Managed settings win over --settings, then the project's local, shared, and the user's."""
    world.monkeypatch.setenv("FOO", "")
    order = [USER, SHARED, LOCAL, "given.json", POLICY]
    for name in order:
        file = world.write(name, {"env": {"FOO": name, f"FROM_{order.index(name)}": 1}})
        flags = ["--settings", str(file)] if name == "given.json" else []
        world.session(*flags, start={"FOO": "start", "BAR": "start"}, FOO=name, FROM_1="1")
        world.monkeypatch.setenv("FROM_2", "1")
        if name == POLICY:
            world.session("--settings", str(world.top / "given.json"), start={"BAR": "start"})
        env = hook_env(world)
        assert (env["FOO"], env["BAR"]) == (name, "start")
        assert ready(world), world.lines()
    assert {f"FROM_{n}": "1" for n in range(5)}.items() <= env.items()


def test_what_only_this_command_has_is_not_in_it(world):
    world.session(start={"PATH": "/start"}, ONLY_HERE="1")
    env = hook_env(world)
    assert env["PATH"] == "/start" and "ONLY_HERE" not in env and "CLAUDE_PID" not in env


def test_an_env_block_that_no_hook_gets_is_left_out(world):
    """Of a folder above, and of Windows, whose settings WSL takes only with a key of their own."""
    for name in (".claude/settings.json", "project/.claude/settings.json", WINDOWS):
        world.write(name, {"env": {"FOO": name}})
    world.reg_exe("HKLM", {"env": {"FOO": "registry"}})
    world.session(folder=world.project / "src")
    world.start = world.project / "src"
    assert ready(world), world.lines()
    assert "FOO" not in hook_env(world)


def test_the_local_settings_at_the_top_of_a_repository_reach_a_subfolder(world):
    world.write(LOCAL, {"env": {"FOO": "bar"}})
    world.session(folder=world.project / "src", FOO="bar")
    world.start = world.project / "src"
    assert hook_env(world)["FOO"] == "bar" and ready(world), world.lines()


def test_the_users_settings_are_those_of_the_session(world):
    """This command can have another CLAUDE_CONFIG_DIR, or another home, than its session."""
    world.write("other/settings.json", NEW)
    world.session(start={"CLAUDE_CONFIG_DIR": str(world.top / "other")})
    assert f"in {world.top}/other/settings.json" in world.lines()[0].detail
    world.write("house/.claude/settings.json", NEW)
    world.session(start={"CLAUDE_CONFIG_DIR": "", "HOME": str(world.top / "house")})
    assert f"in {world.top}/house/.claude/settings.json" in world.lines()[0].detail


def test_claude_code_is_asked_with_the_variables_of_the_session(world):
    world.session(start={"FOO": "start"}, FOO="command")
    world.lines()
    program, log = world.top / "proc-claude", world.top / "asked"
    program.write_text(program.read_text().replace(f"${QUIET}", "$FOO"))
    log.write_text("")
    world.host.look(world.start, str(world.folder))
    asked = {line.rpartition("|")[2] for line in log.read_text().splitlines() if "--v" not in line}
    assert asked == {"start"}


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
        ([], "ok", "every start flag, CLAUDE* variable and settings key of this session is known"),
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
        host = _load("phylax_setup_doctor", DOCTOR).host
        # Its place is this one, so an ordinary session is not taken for a sandboxed one.
        assert host.differences(host.PROC / str(session.pid)) == []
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
