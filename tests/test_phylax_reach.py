"""Every place that can switch phylax's hooks off, planted one at a time: the setup doctor must then
say "not proven", never `ready`.

CASES is held equal to the table in docs/skills/phylax-setup.md, "What can switch the hooks off".
`claude` is a stand-in here; what the real one honours is written in installed.py.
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
PLUGIN = "phylax@techne"
ROW = {"id": PLUGIN, "scope": "user", "enabled": True, "installPath": str(PHYLAX)}
BUILTIN = {"id": "other@builtin", "enabled": True}

USER, SHARED = "config/settings.json", "project/.claude/settings.json"
LOCAL, POLICY = "project/.claude/settings.local.json", "managed/managed-settings.json"
DROP_IN, SAVED = "managed/managed-settings.d/50-x.json", "config/remote-settings.json"
MACHINE = "profiles/com.anthropic.claudecode.plist"
WINDOWS = "c/Program Files/ClaudeCode/managed-settings.json"


class World:
    """A machine in a temporary folder: a project, a user, an organization and a session."""

    def __init__(self, top: pathlib.Path, monkeypatch, doctor):
        self.top, self.monkeypatch, self.host = top, monkeypatch, doctor.host
        self.project = self.start = self.folder = top / "project"
        self.rows: list[dict] | None = [BUILTIN, ROW]
        self.invalid: list[str] = []
        self.asked: list[str] = []
        self.tmp = top / "tmp"
        monkeypatch.setattr(self.host.tempfile, "tempdir", str(self.tmp))
        for name in ("tmp", "home", "project/src", "proc", "bin"):
            (top / name).mkdir(parents=True)
        subprocess.run(["git", "init", "-q", str(self.project)], check=True)
        for name in [name for name in os.environ if name.startswith("CLAUDE")]:
            monkeypatch.delenv(name)
        monkeypatch.setenv("HOME", str(top / "home"))
        monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(top / "config"))
        monkeypatch.setenv("PATH", f"{top / 'bin'}{os.pathsep}{os.environ['PATH']}")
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

    def session(self, *flags: str, folder: pathlib.Path | None = None, **env: str) -> None:
        """A session started with FLAGS and ENV, in FOLDER."""
        proc = self.top / "proc" / "42"
        proc.mkdir(exist_ok=True)
        (proc / "cmdline").write_bytes(b"\0".join(a.encode() for a in ("claude", *flags, "")))
        self.folder = folder or self.project
        for name, value in {"CLAUDE_PID": "42", "CLAUDE_CODE_ENTRYPOINT": "cli", **env}.items():
            self.monkeypatch.setenv(name, value)

    def reg_exe(self, hive: str = "", data=None, code: int = 1) -> None:
        """Windows's reg.exe, which prints HIVE's value or exits with CODE."""
        line = f"    Settings    REG_SZ    {json.dumps(data)}"
        said = f"case $2 in {hive}*) echo '{line}'; exit 0 ;; esac" if data else ""
        self.write("c/Windows/System32/reg.exe", f"#!/bin/sh\n{said}\nexit {code}\n").chmod(0o755)

    def lines(self) -> list:
        log = self.top / "asked"
        stub = claude_stub(self.rows, invalid=self.invalid)
        said = f"#!/bin/sh\nprintf '%s|%s\\n' \"$PWD\" \"$*\" >> '{log}'\n{stub}\n"
        self.write("bin/claude", said).chmod(0o755)
        log.write_text("")
        seen = self.host.look(self.start, str(self.folder))
        self.asked = log.read_text().splitlines()
        return [self.host.hooks_on(seen), self.host.installed(PHYLAX, seen)]


@pytest.fixture
def world(tmp_path, monkeypatch):
    return World(tmp_path, monkeypatch, _load("phylax_setup_doctor", DOCTOR))


def writes(name, data):
    return lambda world: world.write(name, data)


def starts(*flags, **env):
    return lambda world: world.session(*flags, **env)


def rows(*listed):
    return lambda world: setattr(world, "rows", list(listed))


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


def broken_checkout(world):
    shutil.rmtree(world.project / ".git")
    world.write("project/.git", "gitdir: /no/such")


def in_a_subfolder(name):
    def planted(world):
        world.write(name, ON)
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


def unreadable_manifest(world):
    second_phylax(world)
    world.write("mine/.claude-plugin/plugin.json", "{")


def wrong_type(world):
    """A value of a wrong type, which makes Claude Code drop the file; `claude doctor` names it."""
    world.write(USER, {"model": 5})
    world.invalid = [f"{world.top / USER} \u203a model: Expected string, but received number"]


def not_a_process(world):
    shutil.rmtree(world.top / "proc" / "42")
    real = world.host.d.run
    ps = lambda argv, *a, **k: (1, "") if argv[0] == "ps" else real(argv, *a, **k)  # noqa: E731
    world.monkeypatch.setattr(world.host.d, "run", ps)


FILES = {
    "Managed settings files": (POLICY, DROP_IN),
    "Settings sent from claude.ai": (SAVED,),
    "macOS configuration profile": (MACHINE,),
    "Windows settings, also in WSL": (WINDOWS,),
    "User settings": (USER,),
    "Project settings, shared and local": (SHARED, LOCAL),
}
FLAGS = "`--bare`, `--safe-mode`, `--plugin-url`, `--add-dir`, `-p`"
VARIABLES = "`CLAUDE_CODE_SIMPLE`, `CLAUDE_CODE_SAFE_MODE`"
BROKEN = "A settings file that is not read whole"
SEVERAL, NONE = "More than one phylax", "A phylax that is off or not installed"
HIDDEN = "A session whose flags cannot be read"
# (the place, as the docs name it; what is planted; what a line then says)
CASES = [
    *(
        (place, writes(name, ON), "is on in {top}/" + name)
        for place in FILES
        for name in FILES[place]
    ),
    *(
        (f"`{key}`", writes(POLICY, {key: value}), f"{key} is on in")
        for key, value in [
            ("disableAllHooks", "yes"),
            ("allowManagedHooksOnly", True),
            ("disableCommandPluginSources", True),
            ("policyHelper", {"path": "/x"}),
        ]
    ),
    ("Settings sent from claude.ai", writes(SAVED, {"settings": ON}), "is on in {top}/" + SAVED),
    ("Windows settings, also in WSL", lambda w: w.reg_exe("HKLM", ON), "is on in the HKLM policy"),
    ("Windows settings, also in WSL", lambda w: w.reg_exe("HKCU", ON), "is on in the HKCU policy"),
    ("Windows settings, also in WSL", lambda w: w.reg_exe(code=5), "registry could not be read"),
    ("Project settings, shared and local", in_a_subfolder(SHARED), "is on in {top}/" + SHARED),
    (
        "Project settings, shared and local",
        in_a_subfolder("project/src/.claude/settings.local.json"),
        "is on in {top}/project/src/",
    ),
    ("Project settings, shared and local", writes(".claude/settings.json", ON), "in {top}/.claude"),
    ("The main checkout's settings, in a worktree", linked_worktree, "is on in {top}/main/"),
    ("The main checkout's settings, in a worktree", broken_checkout, "could not name its main"),
    (BROKEN, writes(USER, "{"), USER + " could not be read"),
    (BROKEN, writes(POLICY, "[]"), POLICY + " could not be read (not an object)"),
    (BROKEN, lambda w: (w.top / USER).mkdir(parents=True), "(not a regular file)"),
    (BROKEN, link_to_zero, "(not a regular file)"),
    (BROKEN, fifo, "(not a regular file)"),
    (BROKEN, writes(USER, json.dumps({"a": "x" * 2**21})), "(too large)"),
    (BROKEN, wrong_type, "model: Expected string"),
    ("`--settings`", starts("--settings", json.dumps(ON)), "is on in --settings"),
    ("`--settings`", starts(f"--settings={json.dumps(ON)}"), "is on in --settings"),
    (
        "`--settings`",
        lambda w: w.session("--settings", str(w.write("mine.json", ON))),
        "is on in --settings",
    ),
    ("`--settings`", starts("--settings", "mine.json"), "was started with --settings"),
    *(
        (FLAGS, starts("--model", "x", flag), f"started with {flag}")
        for flag in FLAGS.split("`")[1::2]
    ),
    (VARIABLES, starts(CLAUDE_CODE_SIMPLE="1"), "SIMPLE is on in this session's environment"),
    (VARIABLES, starts(CLAUDE_CODE_SAFE_MODE="true"), "SAFE_MODE is on in this session's"),
    (VARIABLES, writes(USER, {"env": {"CLAUDE_CODE_SIMPLE": 1}}), "is on in {top}/" + USER),
    (VARIABLES, writes(POLICY, {"env": {"CLAUDE_CODE_SAFE_MODE": "1"}}), "in {top}/" + POLICY),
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
    ("An app that starts the session", starts(CLAUDE_CODE_ENTRYPOINT="claude-vscode"), "an app"),
    ("A background session", starts(CLAUDE_JOB_DIR="/x"), "a background session"),
    (HIDDEN, not_a_process, "flags of this session could not be read"),
    (HIDDEN, starts(CLAUDE_PID=""), "did not run in a Claude Code session"),
]


def test_an_ordinary_session_is_ready(world):
    assert [line.status for line in world.lines()] == ["ok", "ok"], world.lines()
    assert not list(world.tmp.iterdir())  # the bad file the check makes is gone


@pytest.mark.parametrize(
    ("place", "plant", "says"), CASES, ids=[f"{n}-{place}" for n, (place, *_) in enumerate(CASES)]
)
def test_each_place_that_can_switch_the_hooks_off(world, place, plant, says):
    plant(world)
    missing = [line for line in world.lines() if line.status == "missing"]
    assert says.format(top=world.top) in "\n".join(line.detail for line in missing), missing
    for line in missing:  # one next step each
        assert line.detail.startswith("not proven: ")
        assert len(line.fixes) == 1 and line.fixes[0].startswith("fix: ")


def test_the_docs_list_every_place():
    section = PAGE.read_text().split("\n## What can switch the hooks off\n", 1)[1]
    table = re.findall(r"^\| (.+?) \| .+ \|$", section.split("\n## ", 1)[0], re.MULTILINE)
    # Tested elsewhere: the flags in the next section, the prefix in test_phylax_probes.py.
    others = {"`--setting-sources`, `--restricted`, `--plugin-dir`", "`CLAUDE_CODE_SHELL_PREFIX`"}
    assert set(table) - {"Place or key", "---"} == {place for place, *_ in CASES} | others


def test_no_place_outvotes_a_switch(world, subtests):
    """One place says on and every other says off: the check does not work out who wins."""
    places = [name for names in FILES.values() for name in names]
    for name in places:
        world.write(name, OFF)
    assert [line.status for line in world.lines()] == ["ok", "ok"], world.lines()
    for name in places:
        with subtests.test(on=name):
            world.write(name, ON)
            assert world.lines()[0].status == "missing"
            world.write(name, OFF)


def test_a_switch_that_is_plainly_off_is_no_problem(world):
    env = {"CLAUDE_CODE_SIMPLE": "0", "CLAUDE_CODE_SAFE_MODE": "false"}
    world.write(USER, {**OFF, "env": env, "hooks": {"Stop": []}})
    world.session("--settings", json.dumps(OFF), CLAUDE_CODE_SIMPLE="")
    assert [line.status for line in world.lines()] == ["ok", "ok"], world.lines()


# --- what Claude Code is asked ------------------------------------------------------------


def test_claude_code_gets_the_flags_of_the_session_in_their_order(world):
    """It decides what they mean: the last --setting-sources counts, and --restricted always."""
    given = str(world.write("mine.json", {"model": "x"}))
    flags = ["--restricted", "--setting-sources", "project", "--setting-sources=user"]
    world.session("--model", "x", *flags, "--settings", given, "--plugin-dir", "/no/such", "hello")
    assert world.lines()[0].status == "ok", world.lines()
    passed = "--restricted --setting-sources project --setting-sources user"
    passed += f" --settings {given} --plugin-dir /no/such"
    here = f"{world.project}|"
    want = {f"{here}{passed} plugin list --json", f"{here}{passed} doctor", f"{here}doctor"}
    assert set(world.asked) == want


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
    for given in ("", "${CLAUDE_PROJECT_DIR}", "project"):
        line = world.host.hooks_on(world.host.look(world.start, given))
        assert line.status == "missing" and "is not known" in line.detail


@pytest.mark.parametrize("said", ["", "All settings are fine", "exit 1", "exit 1 with flags"])
def test_an_answer_in_new_words_is_not_taken_as_fine(world, said):
    """`claude doctor` has to name a bad file of the check's own before its silence counts."""
    real = world.host.d.run

    def run(argv, *args, **kwargs):
        if said == "exit 1 with flags":
            return (
                (1, "") if argv[-2:] == ["--restricted", "doctor"] else real(argv, *args, **kwargs)
            )
        if argv[-1] == "doctor":
            return (1, "") if said == "exit 1" else (0, said)
        return real(argv, *args, **kwargs)

    world.monkeypatch.setattr(world.host.d, "run", run)
    world.session("--restricted")
    line, _ = world.lines()
    assert line.status == "missing" and "did not say whether settings are valid" in line.detail


def test_without_claude_nothing_is_proven(world):
    world.monkeypatch.setattr(world.host.d, "which", lambda name: name == "git" and "git")
    assert [line.status for line in world.lines()] == ["missing", "missing"]
    assert "claude is not on PATH" in world.lines()[0].detail


def test_a_copy_with_other_hooks_is_not_the_tested_one(world):
    folder = second_phylax(world) or world.top / "mine"
    world.rows = [{**ROW, "readFromFolder": str(folder)}]
    assert f"a session can run {folder}" in world.lines()[1].detail


def test_a_plugin_with_another_name_is_not_phylax(world):
    second_phylax(world, "other")
    assert [line.status for line in world.lines()] == ["ok", "ok"], world.lines()


def test_a_flag_after_two_dashes_is_not_passed_on(world):
    """What stands there is a prompt, so to pass it on would ask about another session."""
    world.session("--", "--setting-sources", "user")
    assert world.lines()[0].status == "missing"
    world.session("--", "hello")
    assert world.lines()[0].status == "ok"


def test_flags_that_only_ps_shows_are_never_split_by_guess(world, subtests):
    """macOS and Windows give one line, so a value with a space in it is not known."""
    shutil.rmtree(world.top / "proc" / "42")
    real, said = world.host.d.run, {}

    def run(argv, *args, **kwargs):
        if argv[0] in ("ps", "powershell.exe"):
            assert argv[0] == ("ps" if said["platform"] == "darwin" else "powershell.exe")
            return 0, said["line"]
        return real(argv, *args, **kwargs)

    world.monkeypatch.setattr(world.host.d, "run", run)
    for platform in ("darwin", "win32"):
        fake = types.SimpleNamespace(platform=platform, stdout=sys.stdout)
        world.monkeypatch.setattr(world.host, "sys", fake)
        for line, status in [
            ("claude --model opus\n", "ok"),
            ("claude --bare\n", "missing"),
            ("claude --append-system-prompt a -- b --bare\n", "missing"),
            ("claude --settings /a b.json\n", "missing"),
            ("claude --setting-sources user\n", "missing"),
            ("\n", "missing"),
        ]:
            with subtests.test(platform=platform, line=line):
                said.update(platform=platform, line=line)
                assert world.lines()[0].status == status


def test_a_sign_the_console_lacks_is_a_line_and_no_crash(world):
    wrong_type(world)
    stdout = types.SimpleNamespace(encoding="ascii")
    world.monkeypatch.setattr(
        world.host, "sys", types.SimpleNamespace(platform="linux", stdout=stdout)
    )
    assert "settings.json ? model" in world.lines()[0].detail


# --- the whole check, with a real process as the session -----------------------------------


@pytest.mark.parametrize(
    ("flags", "status", "says"),
    [
        ([], "ok", "nothing this check can see"),
        (["--settings", json.dumps(ON)], "missing", "disableAllHooks is on in --settings"),
    ],
)
def test_the_doctor_reads_the_flags_of_its_own_session(tmp_path, flags, status, says):
    argv = ["claude", "-c", "import sys; sys.stdin.read()", *flags]
    stubs = {"claude": claude_stub([ROW]), "python3": f'exec "{HOOK_PYTHON}" "$@"'}
    with subprocess.Popen(
        argv, executable=sys.executable, stdin=subprocess.PIPE, cwd=tmp_path
    ) as session:
        done = run_doctor(
            DOCTOR,
            "block_pkill_full=true",
            f"project={tmp_path}",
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
