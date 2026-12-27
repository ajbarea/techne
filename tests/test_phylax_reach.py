"""Every place that can switch phylax's hooks off, planted one at a time: the setup doctor must see
it, or say "not proven". Neither is `ready`.

CASES is held equal to the table in docs/skills/phylax-setup.md, "What can switch the hooks off".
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
from conftest import HOOK_PYTHON, ROOT, _load, claude_stub, doctor_lines, run_doctor, stub_dir

PHYLAX = ROOT / "plugins" / "phylax"
DOCTOR = PHYLAX / "skills" / "setup" / "scripts" / "doctor.py"
PAGE = ROOT / "docs" / "skills" / "phylax-setup.md"

ON, OFF = {"disableAllHooks": True}, {"disableAllHooks": False}
ONLY = {"allowManagedHooksOnly": True}
PLUGIN = "phylax@techne"
FORCED = {"enabledPlugins": {PLUGIN: True}}
BLOCKED = {"enabledPlugins": {PLUGIN: False}}
MERGE = {"managedSourcesBehavior": "merge"}
ANY_POLICY = {"model": "sonnet"}

USER, SHARED = "config/settings.json", "project/.claude/settings.json"
LOCAL, POLICY = "project/.claude/settings.local.json", "managed/managed-settings.json"
DROP_IN, SAVED = "managed/managed-settings.d/50-x.json", "config/remote-settings.json"
PROFILE = "profiles/com.anthropic.claudecode.plist"
WINDOWS = "c/Program Files/ClaudeCode/managed-settings.json"


class World:
    """A machine in a temporary folder: a project, a user, an organization and a session."""

    def __init__(self, top: pathlib.Path, monkeypatch, doctor):
        self.top, self.monkeypatch = top, monkeypatch
        self.host, self.sources = doctor.host, doctor.host.sources
        self.project = self.start = top / "project"
        self.rows: list[dict] = [{"id": PLUGIN, "enabled": True, "installPath": str(PHYLAX)}]
        self.missing = ""
        self.wsl = False
        for name in ("home", "project/.git", "project/src", "proc"):
            (top / name).mkdir(parents=True)
        for name in [name for name in os.environ if name.startswith("CLAUDE")]:
            monkeypatch.delenv(name)
        monkeypatch.setenv("HOME", str(top / "home"))
        monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(top / "config"))
        monkeypatch.setattr(self.sources, "MANAGED", top / "managed")
        monkeypatch.setattr(self.sources, "PROFILES", top / "profiles")
        monkeypatch.setattr(self.sources, "PROC", top / "proc")
        monkeypatch.setattr(self.sources, "REG", top / "c" / "Windows" / "System32" / "reg.exe")
        monkeypatch.setattr(self.host, "copies", lambda start: (self.rows, self.missing))
        self.platform("linux")
        self.session()

    def write(self, name: str, data) -> pathlib.Path:
        path = self.top / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(data if isinstance(data, str) else json.dumps(data))
        return path

    def platform(self, name: str) -> None:
        self.monkeypatch.setattr(self.sources, "sys", types.SimpleNamespace(platform=name))

    def session(self, *flags: str, folder: pathlib.Path | None = None, **env: str) -> None:
        """A session started with FLAGS and ENV, in FOLDER."""
        proc = self.top / "proc" / "42"
        shutil.rmtree(proc, ignore_errors=True)
        proc.mkdir()
        (proc / "cmdline").write_bytes(b"\0".join(a.encode() for a in ("claude", *flags, "")))
        (proc / "cwd").symlink_to(folder or self.project)
        for name, value in {"CLAUDE_PID": "42", "CLAUDE_CODE_ENTRYPOINT": "cli", **env}.items():
            self.monkeypatch.setenv(name, value)

    def profile(self, data) -> None:
        self.platform("darwin")
        (self.top / "profiles").mkdir()
        (self.top / PROFILE).write_bytes(plistlib.dumps(data))

    def registry(self, **hives) -> None:
        """The value under HKLM and HKCU, as Python's winreg reads it."""
        self.platform("win32")

        class Key(str):
            def __enter__(self):
                return self

            def __exit__(self, *_):
                return None

        def open_key(root, *_):
            if root not in hives:
                raise FileNotFoundError(root)
            return Key(root)

        winreg = types.SimpleNamespace(
            HKEY_LOCAL_MACHINE="HKLM",
            HKEY_CURRENT_USER="HKCU",
            KEY_READ=1,
            KEY_WOW64_64KEY=2,
            OpenKey=open_key,
            QueryValueEx=lambda key, name: (json.dumps(hives[key]), 1),
        )
        self.monkeypatch.setitem(sys.modules, "winreg", winreg)

    def reg_exe(self, data=None, code: int = 1) -> None:
        """WSL, where Windows's reg.exe prints HKLM's value, or exits with CODE."""
        self.wsl = True
        line = f"    Settings    REG_SZ    {json.dumps(data)}"
        said = f"case $2 in HKLM*) echo '{line}'; exit 0 ;; esac" if data else ""
        self.write("c/Windows/System32/reg.exe", f"#!/bin/sh\n{said}\nexit {code}\n").chmod(0o755)

    def lines(self) -> list:
        found = self.host.reach(self.start, self.wsl)
        return [self.host.hooks_on(found, self.start), self.host.installed(PHYLAX, found)]


@pytest.fixture
def world(tmp_path, monkeypatch):
    return World(tmp_path, monkeypatch, _load("phylax_setup_doctor", DOCTOR))


def writes(name, data):
    return lambda world: world.write(name, data)


def starts(*flags, **env):
    return lambda world: world.session(*flags, **env)


def both(*plants):
    return lambda world: [plant(world) for plant in plants]


def rows(*listed, missing=""):
    def plant(world):
        world.rows, world.missing = list(listed), missing

    return plant


def linked_worktree(world):
    """A worktree outside the main checkout's folder, made by git itself."""
    main, linked = world.top / "main", world.top / "elsewhere" / "linked"
    git = ["git", "-c", "user.name=x", "-c", "user.email=x@example.com"]
    subprocess.run([*git, "init", "-q", str(main)], check=True)
    subprocess.run([*git, "-C", str(main), "commit", "-q", "--allow-empty", "-m", "x"], check=True)
    subprocess.run([*git, "-C", str(main), "worktree", "add", "-q", str(linked)], check=True)
    world.write("main/.claude/settings.local.json", ON)
    world.start = linked
    world.session(folder=linked)


def in_a_subfolder(plant):
    def planted(world):
        plant(world)
        world.start = world.project / "src"
        world.session(folder=world.start)

    return planted


def in_home(plant):
    def planted(world):
        plant(world)
        world.start = world.top / "home"
        world.session(folder=world.start)

    return planted


def other_plugin(world, name="phylax"):
    """A plugin called NAME, with hooks that are not the shipped ones."""
    folder = world.top / "mine" / "some-folder"
    (folder / "hooks").mkdir(parents=True)
    world.write("mine/some-folder/.claude-plugin/plugin.json", {"name": name})
    world.write("mine/some-folder/hooks/hooks.json", {"hooks": {}})
    return folder


def not_a_process(world):
    shutil.rmtree(world.top / "proc" / "42")
    world.monkeypatch.setattr(world.sources.d, "run", lambda *_, **__: (1, ""))


# (the place, as the docs name it; what is planted; what a line then says)
NOT_PROVEN = "not proven: "
CASES = [
    ("`disableAllHooks`", writes(USER, ON), "disableAllHooks is on in {top}/" + USER),
    ("`allowManagedHooksOnly`", writes(POLICY, ONLY), "allowManagedHooksOnly is on in {top}/"),
    ("`enabledPlugins`", writes(USER, BLOCKED), "turns phylax@techne off in {top}/" + USER),
    ("`enabledPlugins`", writes(POLICY, BLOCKED), "turns phylax@techne off in {top}/" + POLICY),
    (
        "`env` in a settings file",
        writes(SHARED, {"env": {"CLAUDE_CODE_SAFE_MODE": "1"}}),
        "the env block of {top}/" + SHARED + " sets CLAUDE_CODE_SAFE_MODE",
    ),
    (
        "`env` in a settings file",
        writes(USER, {"env": {"CLAUDE_CODE_SIMPLE": 1}}),
        "sets CLAUDE_CODE_SIMPLE",
    ),
    (
        "`disableCommandPluginSources`",
        writes(POLICY, {"disableCommandPluginSources": True}),
        NOT_PROVEN + "this check could not see whether phylax came from a marketplace command",
    ),
    ("`policyHelper`", writes(POLICY, {"policyHelper": {"path": "/x"}}), NOT_PROVEN),
    ("Managed settings files", writes(POLICY, ON), "is on in {top}/" + POLICY),
    ("Managed settings files", writes(DROP_IN, ON), "is on in {top}/" + DROP_IN),
    ("Settings sent from claude.ai", writes(SAVED, ON), "is on in {top}/" + SAVED),
    ("Settings sent from claude.ai", writes(SAVED, {"settings": ON}), "is on in {top}/" + SAVED),
    ("macOS configuration profile", lambda w: w.profile(ON), "is on in {top}/" + PROFILE),
    ("Windows registry", lambda w: w.registry(HKLM=ON), "is on in HKLM\\SOFTWARE\\Policies"),
    ("Windows registry", lambda w: w.registry(HKCU=ON), "is on in HKCU\\SOFTWARE\\Policies"),
    (
        "Windows settings inside WSL",
        lambda w: w.reg_exe({"wslInheritsWindowsSettings": True, **ON}),
        "is on in HKLM\\SOFTWARE\\Policies",
    ),
    (
        "Windows settings inside WSL",
        both(
            lambda w: w.reg_exe(),
            writes(WINDOWS, {"wslInheritsWindowsSettings": True, **ON}),
        ),
        "is on in {top}/" + WINDOWS,
    ),
    ("Windows settings inside WSL", lambda w: w.reg_exe(code=5), NOT_PROVEN),
    ("User settings", writes(USER, ON), "is on in {top}/" + USER),
    ("Shared project settings", writes(SHARED, ON), "is on in {top}/" + SHARED),
    (
        "Shared project settings",
        in_home(writes("home/.claude/settings.json", ON)),
        "is on in {top}/home/.claude/settings.json",
    ),
    ("Local project settings", writes(LOCAL, ON), "is on in {top}/" + LOCAL),
    ("Local project settings", in_a_subfolder(writes(LOCAL, ON)), "is on in {top}/" + LOCAL),
    (
        "Local project settings",
        in_a_subfolder(writes("project/src/.claude/settings.local.json", ON)),
        "is on in {top}/project/src/.claude/settings.local.json",
    ),
    (
        "The main checkout's local settings, in a worktree",
        linked_worktree,
        "is on in {top}/main/.claude/settings.local.json",
    ),
    ("A settings file that cannot be read", writes(USER, "{"), NOT_PROVEN),
    ("A settings file that cannot be read", writes(POLICY, "[]"), NOT_PROVEN),
    (
        "A settings file that cannot be read",
        lambda w: (w.top / USER).mkdir(parents=True),
        NOT_PROVEN,
    ),
    ("`--settings`", starts("--settings", json.dumps(ON)), "is on in --settings"),
    ("`--settings`", starts(f"--settings={json.dumps(ON)}"), "is on in --settings"),
    (
        "`--settings`",
        both(writes("project/mine.json", ON), starts("--settings", "mine.json")),
        "is on in {top}/project/mine.json",
    ),
    ("`--settings`", starts("--settings", "gone.json"), NOT_PROVEN),
    (
        "`--setting-sources`, `--restricted`",
        both(writes(USER, FORCED), starts("--setting-sources", "project,local")),
        "leave out the settings file that enables phylax@techne",
    ),
    (
        "`--setting-sources`, `--restricted`",
        both(writes(USER, FORCED), starts("--restricted")),
        "leave out the settings file that enables phylax@techne",
    ),
    ("`--bare`, `--safe-mode`", starts("--bare"), "started with --bare"),
    ("`--bare`, `--safe-mode`", starts("--model", "x", "--safe-mode"), "with --safe-mode"),
    (
        "`CLAUDE_CODE_SIMPLE`, `CLAUDE_CODE_SAFE_MODE`",
        starts(CLAUDE_CODE_SIMPLE="1"),
        "CLAUDE_CODE_SIMPLE is set",
    ),
    (
        "`CLAUDE_CODE_SIMPLE`, `CLAUDE_CODE_SAFE_MODE`",
        starts(CLAUDE_CODE_SAFE_MODE="true"),
        "CLAUDE_CODE_SAFE_MODE is set",
    ),
    (
        "`--plugin-dir`, `CLAUDE_CODE_PLUGIN_DIRS`",
        lambda w: w.session("--plugin-dir", str(other_plugin(w))),
        "can run {top}/mine/some-folder, whose hooks differ",
    ),
    (
        "`--plugin-dir`, `CLAUDE_CODE_PLUGIN_DIRS`",
        lambda w: w.session(f"--plugin-dir={other_plugin(w).parent}"),  # a folder of plugins
        "can run {top}/mine/some-folder, whose hooks differ",
    ),
    (
        "`--plugin-dir`, `CLAUDE_CODE_PLUGIN_DIRS`",
        lambda w: w.session(CLAUDE_CODE_PLUGIN_DIRS=str(other_plugin(w))),
        "can run {top}/mine/some-folder, whose hooks differ",
    ),
    (
        "`--plugin-dir`, `CLAUDE_CODE_PLUGIN_DIRS`",
        starts("--plugin-dir", "/no/such.zip"),
        NOT_PROVEN + "this check could not see the plugin at /no/such.zip",
    ),
    ("`--plugin-url`", starts("--plugin-url", "https://example.com/x.zip"), NOT_PROVEN),
    ("A phylax that is off or not installed", rows(missing="Claude Code lists none"), NOT_PROVEN),
    (
        "A phylax that is off or not installed",
        rows({"id": PLUGIN, "enabled": False, "installPath": str(PHYLAX)}),
        "phylax is switched off in Claude Code",
    ),
    (
        "A project's own phylax, before you trust the folder",
        rows({"id": "phylax@skills-dir", "scope": "project", "installPath": str(PHYLAX)}),
        NOT_PROVEN + "this check could not see whether you trust this folder",
    ),
    (
        "An app that starts the session",
        starts(CLAUDE_CODE_ENTRYPOINT="claude-vscode"),
        NOT_PROVEN + "this check could not see the settings that the app",
    ),
    ("A background session", starts(CLAUDE_JOB_DIR="/x"), NOT_PROVEN),
    ("A run with `-p`", starts("-p", "hello"), NOT_PROVEN),
    ("A session whose flags cannot be read", not_a_process, NOT_PROVEN),
    ("A session whose flags cannot be read", starts(CLAUDE_PID=""), NOT_PROVEN),
]


def test_an_ordinary_session_is_ready(world):
    assert [line.status for line in world.lines()] == ["ok", "ok"], world.lines()


@pytest.mark.parametrize(
    ("place", "plant", "says"), CASES, ids=[f"{n}-{place}" for n, (place, *_) in enumerate(CASES)]
)
def test_each_place_that_can_switch_the_hooks_off(world, place, plant, says):
    plant(world)
    said = "\n".join(line.detail for line in world.lines() if line.status == "missing")
    assert says.format(top=world.top) in said, world.lines()


def test_the_docs_list_every_place(world):
    """The page's table names each place of CASES, and says `not proven` for those that are."""
    section = PAGE.read_text().split("\n## What can switch the hooks off\n", 1)[1]
    table = dict(re.findall(r"^\| (.+?) \| (.+) \|$", section.split("\n## ", 1)[0], re.MULTILINE))
    prefix = "CLAUDE_CODE_SHELL_PREFIX"  # tested with the hooks it wraps, in test_phylax_probes.py
    listed = {
        place for place in table if place not in ("Place or key", "---") and prefix not in place
    }
    assert listed == {place for place, *_ in CASES}
    for place in listed:
        says = {says for name, _, says in CASES if name == place}
        if all(NOT_PROVEN in text for text in says):
            assert "not proven" in table[place], place


# --- which value counts -------------------------------------------------------------------


def test_every_level_decides_as_claude_code_reads_it(world, subtests):
    """What each combination of files does to a session started in the project folder."""
    for written, stopped in [
        ({USER: OFF}, None),
        ({USER: {"disableAllHooks": "yes"}}, USER),
        ({USER: {"disableAllHooks": None}}, USER),
        # The highest level that sets it decides.
        ({USER: ON, SHARED: OFF}, None),
        ({SHARED: ON, LOCAL: OFF}, None),
        ({LOCAL: OFF, POLICY: ON}, POLICY),
        ({LOCAL: ON, POLICY: OFF}, None),
        ({POLICY: ON, DROP_IN: OFF}, None),
        ({"managed/managed-settings.d/10-a.json": ON, DROP_IN: OFF}, None),
        ({"managed/managed-settings.d/.50-x.json": ON}, None),
        # Only the managed settings can keep hooks to their own.
        ({USER: ONLY}, None),
        ({POLICY: {"allowManagedHooksOnly": False}}, None),
        # A plugin the managed settings force on is spared, except by their own disableAllHooks.
        ({USER: ON, POLICY: FORCED}, None),
        ({POLICY: {**ONLY, **FORCED}}, None),
        ({POLICY: {**ON, **FORCED}}, POLICY),
        ({USER: {**ON, **FORCED}}, USER),
        # Its full id counts: another marketplace's phylax is another plugin.
        ({USER: ON, POLICY: {"enabledPlugins": {"phylax@other": True}}}, USER),
        ({POLICY: {**ONLY, "enabledPlugins": {"phylax@other": True}}}, POLICY),
        # enabledPlugins is read id by id, from the highest level that names the id.
        ({USER: BLOCKED, SHARED: FORCED}, None),
        ({USER: FORCED, LOCAL: BLOCKED}, LOCAL),
        ({USER: {"enabledPlugins": {"phylax@other": False}}}, None),
        ({SHARED: {"env": {"CLAUDE_CODE_SIMPLE": "0"}}, USER: {"env": None}}, None),
        # A saved copy may be out of date, so the settings under it count too.
        ({SAVED: ANY_POLICY, POLICY: ON}, POLICY),
        ({SAVED: ON, POLICY: ANY_POLICY}, SAVED),
    ]:
        with subtests.test(written=written):
            for name, data in written.items():
                world.write(name, data)
            line, _ = world.lines()
            assert line.status == ("missing" if stopped else "ok"), line.detail
            assert stopped is None or str(world.top / stopped) in line.detail
            for name in written:
                (world.top / name).unlink()


def test_how_managed_sources_combine(world, subtests):
    """The first source with a policy applies alone, unless it says `merge`."""

    def profile(data):
        def plant(world):
            shutil.rmtree(world.top / "profiles", ignore_errors=True)
            world.profile(data)

        return plant

    def windows(**hives):
        return lambda world: world.registry(**hives)

    inherits = {"wslInheritsWindowsSettings": True}
    for plant, policy, stopped in [
        (profile(ANY_POLICY), ON, None),
        (profile({"managedSourcesBehavior": "first-wins"}), ON, POLICY),
        (profile({**ANY_POLICY, **MERGE}), ONLY, POLICY),
        (profile({"allowManagedHooksOnly": False, **MERGE}), ONLY, POLICY),
        (profile({**OFF, **MERGE}), ON, None),
        (windows(HKLM=ANY_POLICY), ON, None),
        (windows(HKCU=ON), ANY_POLICY, None),
        (windows(HKLM={**ANY_POLICY, **MERGE}, HKCU=ON), ANY_POLICY, None),
        (lambda w: w.reg_exe(ON), ANY_POLICY, None),  # Windows did not say WSL inherits it
        (lambda w: w.reg_exe(inherits), ON, POLICY),
        (lambda w: w.reg_exe({**inherits, **ANY_POLICY}), ON, None),
    ]:
        with subtests.test(policy=policy, stopped=stopped):
            world.wsl = False
            world.platform("linux")
            plant(world)
            world.write(POLICY, policy)
            line, _ = world.lines()
            assert line.status == ("missing" if stopped else "ok"), line.detail
            assert stopped is None or str(world.top / stopped) in line.detail


def test_a_session_started_in_a_subfolder_does_not_read_the_projects_shared_file(world):
    """Claude Code reads .claude/settings.json from the folder the session started in only."""
    in_a_subfolder(both(writes(USER, ON), writes(SHARED, OFF)))(world)
    line, _ = world.lines()
    assert line.status == "missing" and str(world.top / USER) in line.detail
    # This session started in the project folder, but the next one can start here.
    world.session(folder=world.project)
    line, _ = world.lines()
    assert line.status == "missing"
    assert f"in a session started in {world.start}" in line.detail


def test_the_local_file_of_the_start_folder_can_be_the_only_one_read(world):
    """As on Windows, where Claude Code does not look at the root of the repository."""
    world.write(LOCAL, OFF)
    in_a_subfolder(writes("project/src/.claude/settings.local.json", ON))(world)
    line, _ = world.lines()
    assert line.status == "missing" and "project/src/.claude" in line.detail


def test_the_users_own_settings_make_no_project_of_the_home_folder(world):
    world.monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(world.top / "home" / ".claude"))
    world.write("home/.claude/settings.json", ON)
    world.write("home/work/.claude/settings.json", OFF)
    world.start = world.top / "home" / "work"
    world.session(folder=world.start)
    line, _ = world.lines()
    assert line.status == "ok", line.detail


def test_the_folder_a_session_started_in_counts_beside_the_current_one(world):
    world.write("other/.claude/settings.json", ON)
    world.session(folder=world.top / "other")
    line, _ = world.lines()
    assert line.status == "missing" and str(world.top / "other") in line.detail


def test_a_nearer_settings_folder_does_not_hide_the_one_above_it(world):
    """A new session can start in either, so each folder that has settings counts."""
    world.write(SHARED, ON)
    world.write("project/src/.claude/settings.json", ANY_POLICY)
    world.start = world.project / "src"
    world.session(folder=world.start)
    line, _ = world.lines()
    assert line.status == "missing"
    assert f"in a session started in {world.project}" in line.detail


def test_a_plugin_folder_with_another_name_is_not_phylax(world):
    world.session("--plugin-dir", str(other_plugin(world, "other")))
    assert [line.status for line in world.lines()] == ["ok", "ok"]


def test_a_session_only_copy_can_be_the_tested_one(world):
    world.rows, world.missing = [], "Claude Code lists none"
    world.session("--plugin-dir", str(PHYLAX))
    assert [line.status for line in world.lines()] == ["ok", "ok"], world.lines()


def test_a_prompt_is_no_flag(world):
    world.session("--", "--bare")
    assert [line.status for line in world.lines()] == ["ok", "ok"]


def test_flags_that_only_ps_shows_are_never_split_by_guess(world):
    """macOS and Windows give one line, so a value with a space in it is not known."""
    shutil.rmtree(world.top / "proc" / "42")
    said = {}
    real = world.write("a", OFF)  # what a guess at the first word would read
    world.monkeypatch.setattr(world.sources.d, "run", lambda *_, **__: (0, said["line"]))
    for platform in ("darwin", "win32"):
        world.platform(platform)
        world.monkeypatch.setattr(
            world.sources, "registry_source", lambda *_: world.sources.Source([])
        )
        for line, status, says in [
            ("claude --model opus\n", "ok", ""),
            ("claude --bare\n", "missing", "started with --bare"),
            (f"claude --settings {real} b.json\n", "missing", "not proven"),
            ("\n", "missing", "not proven"),
        ]:
            said["line"] = line
            found, _ = world.lines()
            assert found.status == status and says in found.detail, (platform, line, found)


def test_a_setting_of_the_wrong_type_is_a_line_and_no_crash(world, monkeypatch):
    world.write(POLICY, {"enabledPlugins": [PLUGIN]})
    monkeypatch.chdir(world.project)
    doctor = sys.modules["phylax_setup_doctor"]
    options = doctor.parse_options(["block_pkill_full=true"])
    lines = {c.name: c for c in doctor.checks(doctor.d.Platform("other", False), options)}
    assert lines["hooks-on"].status == "missing"
    assert "could not check" in lines["hooks-on"].detail


# --- the whole check, with a real process as the session -----------------------------------


@pytest.mark.parametrize(
    ("flags", "status", "says"),
    [
        ([], "ok", "no settings file, flag or variable"),
        (["--settings", json.dumps(ON)], "missing", "disableAllHooks is on in --settings"),
    ],
)
def test_the_doctor_reads_the_flags_of_its_own_session(tmp_path, flags, status, says):
    argv = ["claude", "-c", "import sys; sys.stdin.read()", *flags]
    listed = [{"id": PLUGIN, "enabled": True, "installPath": str(PHYLAX)}]
    stubs = {"claude": claude_stub(listed), "python3": f'exec "{HOOK_PYTHON}" "$@"'}
    with subprocess.Popen(
        argv, executable=sys.executable, stdin=subprocess.PIPE, cwd=tmp_path
    ) as session:
        done = run_doctor(
            DOCTOR,
            "block_pkill_full=true",
            path=stub_dir(tmp_path, stubs, ("git", "cat", "grep")),
            home=tmp_path,
            env={"CLAUDE_PID": str(session.pid), "CLAUDE_CODE_ENTRYPOINT": "cli"},
        )
        assert session.stdin
        session.stdin.close()
    found = doctor_lines(done)["hooks-on"]
    assert found[0] == status and says in found[1]
    assert done.stdout.splitlines()[-1] == (
        "result: ready" if status == "ok" else "result: missing hooks-on"
    )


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
    assert {"register.ts", "hooks.json", "git_checks.py"} <= world.host.shipped().keys()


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
