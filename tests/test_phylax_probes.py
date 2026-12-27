"""The phylax setup doctor proves each guard: one planted fault a test, in a copy of the plugin."""

from __future__ import annotations

import json
import os
import pathlib
import shlex
import shutil
import subprocess
import time

import pytest
from conftest import HOOK_PYTHON, ROOT, _load, doctor_lines, run_doctor, stub_dir

PHYLAX = ROOT / "plugins" / "phylax"
SCRIPTS = pathlib.Path("skills") / "setup" / "scripts"
CONFIG = json.loads((PHYLAX / ".claude-plugin" / "plugin.json").read_text())["userConfig"]
OPTIONS = [key for key, value in CONFIG.items() if value["type"] == "boolean"]
GIT = {
    "block_attribution_trailers",
    "block_commits_md",
    "warn_main_checkout_commit",
    "block_secrets",
    "block_long_bodies",
}
BASH = GIT | {"block_background_loops", "block_pkill_full"}
PYTHON = f'exec {shlex.quote(HOOK_PYTHON)} "$@"'
TOOLS = ("git", "gitleaks", "cat", "grep")


def claude(plugins: list[dict] | None) -> str:
    """A stand-in for the claude command, whose `plugin list --json` names PLUGINS."""
    listed = shlex.quote(json.dumps(plugins))
    return (
        f'case "$*" in "plugin list --json") echo {listed} ;; *) echo "2.1.296 (Claude Code)" ;;'
        " esac"
    )


@pytest.fixture
def plugin(tmp_path):
    skipped = shutil.ignore_patterns("__pycache__", "evals", "eval-fixtures", "tests")
    return pathlib.Path(shutil.copytree(PHYLAX, tmp_path / "plugin", ignore=skipped))


def check(
    plugin, home, options=OPTIONS, tools=TOOLS, env=None, listed=None, python=PYTHON, args=()
):
    """Run PLUGIN's doctor with OPTIONS on, as a machine with TOOLS on PATH."""
    row = {"id": "phylax@techne", "enabled": True, "installPath": str(plugin)}
    stubs = {"claude": claude([row] if listed is None else listed), "tmux": "echo 'tmux 3.4'"}
    if python:
        stubs["python3"] = python
    proc, runtime = home / "proc", home / "run"
    for folder in (proc, runtime):
        folder.mkdir(exist_ok=True)
    base = {
        "PHYLAX_RESTART_PROC": str(proc),
        "XDG_RUNTIME_DIR": str(runtime),
        "TMUX_PANE": "%3",
        "GIT_CEILING_DIRECTORIES": str(home.parent),
    }
    done = run_doctor(
        plugin / SCRIPTS / "doctor.py",
        *(f"{key}=true" for key in options),
        *args,
        path=stub_dir(home, stubs, tools),
        home=home,
        env={**base, **(env or {})},
    )
    return done, doctor_lines(done)


def failed(found: dict, options=OPTIONS) -> set[str]:
    return {key for key in options if found[key][0] == "missing"}


def edit_hooks(plugin: pathlib.Path, change) -> None:
    path = plugin / "hooks" / "hooks.json"
    data = json.loads(path.read_text())
    change(data)
    path.write_text(json.dumps(data))


def overwrite(plugin: pathlib.Path, text: str) -> None:
    for script in (plugin / "hooks").glob("*.py"):
        script.write_text(text)


# --- a working install ------------------------------------------------------------------


def files(folder: pathlib.Path) -> dict[str, bytes]:
    found = (p for p in folder.rglob("*") if p.is_file() and "stub-bin" not in p.parts)
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in found}


def test_a_working_install_is_ready_and_the_check_leaves_no_trace(tmp_path, plugin):
    """No line in the denied-calls log, no budget state, no restart record, no temporary folder,
    and nothing in the plugin or in the repository the user stands in."""
    home, tmp = tmp_path / "home", tmp_path / "tmp"
    home.mkdir()
    tmp.mkdir()
    subprocess.run(["git", "init", "-q", str(home)], check=True)
    (home / "COMMITS.md").write_text("mine\n")
    log = home / ".local" / "state" / "phylax" / "denied-calls.jsonl"
    log.parent.mkdir(parents=True)
    log.write_text("")
    before = files(home), files(plugin)
    done, found = check(plugin, home, env={"TMPDIR": str(tmp)})
    assert failed(found) == set(), done.stdout
    assert all(found[key][1].startswith("on and working: ") for key in OPTIONS)
    assert (done.returncode, done.stdout.splitlines()[-1]) == (0, "result: ready")
    assert (files(home), files(plugin)) == before
    assert list(tmp.iterdir()) == []
    assert "cannot see whether Claude Code obeys them in this session" in found["not-seen"][1]


def test_an_option_that_is_off_is_not_tested(tmp_path, plugin):
    overwrite(plugin, "raise SystemExit(3)\n")
    done, found = check(plugin, tmp_path, options=[])
    assert done.returncode == 0
    assert all(found[key][0] == "n/a" and "so off" in found[key][1] for key in OPTIONS)


# --- one planted fault each ---------------------------------------------------------------


def test_no_hooks_in_hooks_json(tmp_path, plugin):
    edit_hooks(plugin, lambda data: data["hooks"].clear())
    done, found = check(plugin, tmp_path)
    assert failed(found) == set(OPTIONS)
    assert "hooks.json starts no hook for Bash" in found["block_secrets"][1]
    assert done.returncode == 1 and "block_secrets" in done.stdout.splitlines()[-1]


def test_any_change_to_any_hook_leaves_its_options_unproven(tmp_path, plugin, probes):
    """Each shipped hook in turn: gone, with a changed value, and with each field the docs give a
    hook. No list of the bad ones: whatever differs is named, for the options the hook serves."""
    shipped = probes.load(probes.DECLARED)
    assert probes.differences(shipped, shipped) == []
    extra: dict[str, object] = {
        "if": "Bash(x *)",
        "async": True,
        "asyncRewake": True,
        "args": [],
        "once": True,
    }
    extra = {**extra, "shell": "powershell", "statusMessage": "s", "a field of tomorrow": 0}
    seen = 0
    for event, groups in shipped["hooks"].items():
        for g, group in enumerate(groups):
            for h, hook in enumerate(group["hooks"]):
                options = {o for o in OPTIONS if f"OPTION_{o.upper()}" in hook["command"]}
                assert options

                def changed(edit, event=event, g=g, h=h):
                    data = json.loads(json.dumps(shipped))
                    edit(data["hooks"][event][g], data["hooks"][event][g]["hooks"], h)
                    ((why, whose),) = probes.differences(data, shipped)
                    assert event in why
                    return why, whose

                assert changed(lambda _, hooks, h: hooks.pop(h)) == (
                    f"its {event} hook is missing",
                    options,
                )
                for key, value in {**extra, "timeout": 1, "type": "prompt"}.items():
                    why, whose = changed(
                        lambda _, hooks, h, k=key, v=value: hooks[h].update({k: v})
                    )
                    assert why.endswith(f"differs in: {key}") and whose == options
                if len(group["hooks"]) == 1:
                    why, whose = changed(lambda group, *_: group.update(matcher="Other"))
                    assert why.endswith("differs in: matcher") and whose == options
                seen += 1
    assert seen == len(probes.entries(shipped))


@pytest.mark.parametrize(
    ("change", "says"),
    [
        (lambda d: d.pop("modules"), 'its "modules" differs'),
        (
            lambda d: d["hooks"].update(Setup=[{"hooks": [{"type": "command"}]}]),
            "another Setup hook",
        ),
        (lambda d: d["hooks"]["Stop"][0]["hooks"].reverse(), "grouped in another way"),
    ],
)
def test_a_change_that_no_option_owns_is_still_not_ready(tmp_path, plugin, change, says):
    edit_hooks(plugin, change)
    done, found = check(plugin, tmp_path, options=["block_pkill_full"])
    assert found["block_pkill_full"][0] == "ok"
    assert found["hooks-file"][0] == "missing" and says in found["hooks-file"][1]
    assert done.returncode == 1


# A hook with one of these does not run, or does not answer, as the probe's own run does.
@pytest.mark.parametrize(
    "field", [{"if": "Bash(nothing *)"}, {"asyncRewake": True}, {"async": True}, {"args": []}]
)
def test_a_hook_with_a_field_the_check_does_not_follow(tmp_path, plugin, field):
    edit_hooks(plugin, lambda data: data["hooks"]["PreToolUse"][0]["hooks"][0].update(field))
    done, found = check(plugin, tmp_path, options=["block_pkill_full"])
    assert failed(found, ["block_pkill_full"]) and done.returncode == 1
    assert "could not be tested" in found["block_pkill_full"][1]
    assert next(iter(field)) in found["block_pkill_full"][1]


def test_a_copy_without_the_declared_hooks_proves_nothing(tmp_path, plugin):
    (plugin / SCRIPTS / "declared_hooks.json").unlink()
    done, found = check(plugin, tmp_path, options=["block_pkill_full"])
    status, detail = found["block_pkill_full"]
    assert (status, done.returncode) == ("missing", 1)
    assert "not proven" in detail and "declared_hooks.json" in detail
    assert found["hooks-file"][0] == "missing"


def test_a_hook_that_is_never_run_is_still_compared(tmp_path, plugin):
    edit_hooks(plugin, lambda data: data["hooks"].pop("Notification"))
    done, found = check(plugin, tmp_path, options=["restart_on_update"])
    status, detail = found["restart_on_update"]
    assert (status, done.returncode) == ("missing", 1)
    assert "not proven" in detail and "its Notification hook is missing" in detail


@pytest.mark.parametrize("event", ["SessionStart", "UserPromptSubmit", "SessionEnd", "Stop"])
def test_each_event_of_an_option_is_run(tmp_path, plugin, event):
    """The scripts answer every event but EVENT: a comparison of hooks.json sees nothing wrong."""
    for name in ("budget.py", "stale_restart.py"):
        script = plugin / "hooks" / name
        head, start, rest = script.read_text().partition("from __future__ import annotations\n")
        silent = (
            "import io as _io, json as _json, sys as _sys\n"
            "_text = _sys.stdin.read()\n"
            f"if _json.loads(_text)['hook_event_name'] == {event!r}:\n"
            "    _sys.exit(0)\n"
            "_sys.stdin = _io.StringIO(_text)\n"
        )
        script.write_text(head + start + silent + rest)
    options = ["restart_on_update", "budget_mode"]
    done, found = check(plugin, tmp_path, options=options)
    serves = {
        "SessionStart": {"budget_mode"},
        "UserPromptSubmit": set(options),
        "SessionEnd": {"restart_on_update"},
        "Stop": {"restart_on_update"},
    }
    assert failed(found, options) == serves[event], done.stdout
    assert found["hooks-file"][0] == "ok"


@pytest.mark.parametrize(
    ("script", "guards"),
    [
        ("git_guards.py", BASH),
        ("model_guard.py", {"require_subagent_model"}),
        ("budget.py", {"budget_mode"}),
        ("email_greeting.py", {"email_greeting"}),
        ("sent_drafts.py", {"check_sent_drafts"}),
        ("stale_restart.py", {"restart_on_update"}),
    ],
)
def test_one_hook_missing_from_hooks_json(tmp_path, plugin, script, guards):
    def drop(data):
        for groups in data["hooks"].values():
            for group in groups:
                group["hooks"] = [h for h in group["hooks"] if script not in h["command"]]

    edit_hooks(plugin, drop)
    done, found = check(plugin, tmp_path)
    assert failed(found) == guards
    assert done.returncode == 1


@pytest.mark.parametrize("text", [None, "{", "[]"])
def test_a_hooks_json_that_cannot_be_used(tmp_path, plugin, text):
    path = plugin / "hooks" / "hooks.json"
    path.unlink() if text is None else path.write_text(text)
    done, found = check(plugin, tmp_path)
    assert failed(found) == set(OPTIONS) and done.returncode == 1
    assert "no hook starts" in found["block_secrets"][1]


def test_hook_scripts_that_are_gone(tmp_path, plugin):
    for script in (plugin / "hooks").glob("*.py"):
        script.unlink()
    done, found = check(plugin, tmp_path)
    assert failed(found) == set(OPTIONS) and done.returncode == 1
    assert "No such file" in found["require_subagent_model"][1]


# An emptied script allows everything, as one that says yes does.
@pytest.mark.parametrize("text", ["", "import sys\nsys.exit(0)\n"])
def test_hook_scripts_that_allow_everything(tmp_path, plugin, text):
    overwrite(plugin, text)
    done, found = check(plugin, tmp_path)
    assert failed(found) == set(OPTIONS) and done.returncode == 1
    assert found["block_pkill_full"][1] == (
        "on, but not working: sent `pkill -f marker`, expected a refusal, got: it went through"
    )


def test_hook_scripts_that_crash(tmp_path, plugin):
    overwrite(plugin, "raise RuntimeError('planted')\n")
    done, found = check(plugin, tmp_path)
    assert failed(found) == set(OPTIONS) and done.returncode == 1
    for key in OPTIONS:
        assert "RuntimeError: planted" in found[key][1], found[key]


def test_hook_scripts_that_time_out_are_stopped_side_by_side(tmp_path, plugin):
    def quick(data):
        for groups in data["hooks"].values():
            for group in groups:
                for handler in group["hooks"]:
                    handler["timeout"] = 1

    overwrite(plugin, "import time\ntime.sleep(60)\n")
    edit_hooks(plugin, quick)
    began = time.monotonic()
    done, found = check(plugin, tmp_path)
    took = time.monotonic() - began
    assert failed(found) == set(OPTIONS) and done.returncode == 1
    for key in OPTIONS:
        assert "the hook gave no answer in 1 s" in found[key][1], found[key]
    assert took < 20  # two calls for each option, some with two hooks: 32 s one after another


# Refuses every call, in the words each guard uses for a real refusal.
REFUSES_ALL = """\
import json, os
if "Stop" in json.load(__import__("sys").stdin)["hook_event_name"]:
    print(json.dumps({"decision": "block", "reason": "still has to be sent"}))
else:
    words = 'attribution line COMMITS.md 400 loop pkill -f names no model opens with "Hi"'
    why = words + " would add a secret"
    spec = {"hookEventName": "PreToolUse", "permissionDecision": "deny"}
    spec["permissionDecisionReason"] = why
    print(json.dumps({"hookSpecificOutput": spec}))
"""


def test_hook_scripts_that_refuse_everything(tmp_path, plugin):
    overwrite(plugin, REFUSES_ALL)
    done, found = check(plugin, tmp_path)
    assert failed(found) == set(OPTIONS) and done.returncode == 1
    assert found["block_pkill_full"][1].startswith(
        "on, but not working: sent `pkill -x marker`, expected no answer, got: a refusal"
    )


def test_a_refusal_for_another_reason_is_no_proof(tmp_path, plugin):
    """The bad call is refused and the good one passes, but not by the guard being tested."""
    overwrite(
        plugin,
        "import json, sys\n"
        "if '-f' in json.load(sys.stdin)['tool_input']['command']:\n"
        "    spec = {'hookEventName': 'PreToolUse', 'permissionDecision': 'deny'}\n"
        "    spec['permissionDecisionReason'] = 'no scanner'\n"
        "    print(json.dumps({'hookSpecificOutput': spec}))\n",
    )
    _, found = check(plugin, tmp_path, options=["block_pkill_full"])
    assert "got: a refusal: no scanner" in found["block_pkill_full"][1]


def test_one_guard_that_stopped_working_among_working_ones(tmp_path, plugin):
    checks = plugin / "hooks" / "git_checks.py"
    text = checks.read_text()
    assert "        if not option_on(key):\n            return False" in text
    checks.write_text(text.replace("if not option_on(key):", "if True:"))
    done, found = check(plugin, tmp_path)
    assert failed(found) == GIT and done.returncode == 1


# --- what a guard needs -------------------------------------------------------------------


def test_a_missing_gitleaks(tmp_path, plugin):
    tools = [tool for tool in TOOLS if tool != "gitleaks"]
    done, found = check(plugin, tmp_path, tools=tools)
    assert failed(found) == {"block_secrets"} and done.returncode == 1
    assert "no secret scanner is installed" in found["block_secrets"][1]
    assert found["gitleaks"][0] == "missing"


def test_a_missing_python3(tmp_path, plugin):
    done, found = check(plugin, tmp_path, python=None)
    assert failed(found) == set(OPTIONS) and done.returncode == 1
    assert "python3 is not on PATH" in found["block_secrets"][1]


def test_a_missing_git_leaves_the_git_guards_untested(tmp_path, plugin):
    done, found = check(plugin, tmp_path, tools=("gitleaks", "cat", "grep"))
    assert failed(found) == GIT and done.returncode == 1
    for key in GIT - {"block_long_bodies"}:  # whose calls need no repository
        assert found[key][1] == "on, but could not be tested: git is not on PATH"
    assert "git could not run" in found["block_long_bodies"][1]


# --- hooks that Claude Code would not run ------------------------------------------------------


def test_disable_all_hooks_in_the_users_settings(tmp_path, plugin):
    settings = tmp_path / ".claude" / "settings.json"
    settings.parent.mkdir()
    settings.write_text('{"disableAllHooks": true}')
    done, found = check(plugin, tmp_path, options=["block_pkill_full"])
    status, detail = found["hooks-on"]
    assert status == "missing" and f"disableAllHooks is on in {settings}" in detail
    assert done.returncode == 1 and done.stdout.splitlines()[-1] == "result: missing hooks-on"


@pytest.fixture
def installed(tmp_path, monkeypatch, plugin):
    module = _load("phylax_setup_doctor", PHYLAX / SCRIPTS / "doctor.py").host
    monkeypatch.setattr(module, "MANAGED", tmp_path / "managed")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "user"))
    (tmp_path / "project" / "src").mkdir(parents=True)
    return module


USER, SHARED = "user/settings.json", "project/.claude/settings.json"
LOCAL, POLICY = "project/.claude/settings.local.json", "managed/managed-settings.json"
DROP_IN = "managed/managed-settings.d/50-x.json"
ON, OFF, ONLY = {"disableAllHooks": True}, {"disableAllHooks": False}, {"allowManagedHooksOnly": 1}
FORCED = {"enabledPlugins": {"phylax@techne": True}}


@pytest.mark.parametrize(
    ("written", "stopped"),
    [
        ({}, None),
        ({USER: OFF}, None),
        ({USER: ON}, USER),
        ({SHARED: ON}, SHARED),
        ({LOCAL: ON}, LOCAL),
        ({POLICY: ON}, POLICY),
        ({DROP_IN: ON}, DROP_IN),
        ({USER: {"disableAllHooks": "yes"}}, USER),
        ({USER: {"disableAllHooks": None}}, USER),
        # The highest level that sets it decides.
        ({USER: ON, SHARED: OFF}, None),
        ({SHARED: ON, LOCAL: OFF}, None),
        ({LOCAL: OFF, POLICY: ON}, POLICY),
        ({LOCAL: ON, POLICY: OFF}, None),
        ({POLICY: ON, DROP_IN: OFF}, None),
        ({"managed/managed-settings.d/10-a.json": ON, DROP_IN: OFF}, None),
        # Only the managed settings can keep hooks to their own.
        ({USER: ONLY}, None),
        ({POLICY: ONLY}, POLICY),
        # A plugin the managed settings force on is spared, except by their own disableAllHooks.
        ({USER: ON, POLICY: FORCED}, None),
        ({POLICY: {**ONLY, **FORCED}}, None),
        ({POLICY: {**ON, **FORCED}}, POLICY),
        ({USER: {**ON, **FORCED}}, USER),
    ],
)
def test_which_settings_stop_the_hooks(tmp_path, installed, written, stopped):
    for name, data in written.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data))
    found = installed.hooks_on(tmp_path / "project" / "src")
    assert found.status == ("missing" if stopped else "ok"), found.detail
    assert stopped is None or f"is on in {tmp_path / stopped}" in found.detail


def test_a_settings_file_that_cannot_be_read_is_not_taken_as_fine(tmp_path, installed):
    path = tmp_path / USER
    path.parent.mkdir()
    path.write_text("{")
    found = installed.hooks_on(tmp_path)
    assert found.status == "missing" and str(path) in found.detail


def test_the_home_folder_is_no_project(tmp_path, installed, monkeypatch):
    """~/.claude/settings.json is the user's own file, whatever CLAUDE_CONFIG_DIR says."""
    monkeypatch.setenv("HOME", str(tmp_path / "project"))
    path = tmp_path / SHARED
    path.parent.mkdir()
    path.write_text(json.dumps(ON))
    assert installed.hooks_on(tmp_path / "project" / "src").status == "ok"


def test_a_nearer_settings_folder_does_not_hide_the_one_above_it(tmp_path, installed):
    """Which folder the session started in is unknown, so each one that has settings counts."""
    for name, data in ((SHARED, ON), ("project/src/.claude/settings.json", {"model": "x"})):
        path = tmp_path / name
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(data))
    found = installed.hooks_on(tmp_path / "project" / "src")
    assert found.status == "missing"
    assert f"in a session started in {tmp_path / 'project'}" in found.detail


def test_a_setting_of_the_wrong_type_is_a_line_and_no_crash(tmp_path, installed):
    path = tmp_path / POLICY
    path.parent.mkdir()
    path.write_text('{"enabledPlugins": ["phylax@techne"]}')
    doctor = _load("phylax_setup_doctor", PHYLAX / SCRIPTS / "doctor.py")
    options = doctor.parse_options(["block_pkill_full=true"])
    lines = {c.name: c for c in doctor.checks(doctor.d.Platform("other", False), options)}
    assert lines["hooks-on"].status == "missing"
    assert "could not check" in lines["hooks-on"].detail


# --- the copy Claude Code runs -----------------------------------------------------------------


def other_copy(plugin: pathlib.Path) -> pathlib.Path:
    return pathlib.Path(shutil.copytree(plugin, plugin.with_name("other")))


def row(folder, **more) -> dict:
    return {"id": "phylax@techne", "enabled": True, "installPath": str(folder), **more}


@pytest.mark.parametrize("change", ["edited", "added", "removed"])
def test_an_installed_copy_with_other_hooks(tmp_path, plugin, change):
    other = other_copy(plugin)
    if change == "edited":
        (other / "hooks" / "git_guards.py").write_text("")
    elif change == "added":
        (other / "hooks" / "new.py").write_text("")
    else:
        (other / "hooks" / "budget.py").unlink()
    done, found = check(plugin, tmp_path, options=["block_pkill_full"], listed=[row(other)])
    assert found["block_pkill_full"][0] == "ok"
    status, detail = found["installed"]
    assert status == "missing" and str(plugin) in detail and str(other) in detail
    assert done.returncode == 1 and "/reload-plugins" in done.stdout


def test_which_installs_count(tmp_path, plugin):
    other = other_copy(plugin)

    def installed(*listed):
        return check(plugin, tmp_path, options=["block_pkill_full"], listed=list(listed))[1][
            "installed"
        ]

    assert installed(row(plugin))[0] == "ok"
    assert "its hooks equal the tested ones" in installed(row(other))[1]
    equal = shutil.copytree(plugin, plugin.with_name("equal"))
    (other / "hooks" / "git_guards.py").write_text("")
    # A plugin from a local marketplace is read where it stands, not from the installed copy.
    assert installed(row(other, readFromFolder=str(plugin)))[0] == "ok"
    assert installed(row(plugin, readFromFolder=str(other)))[0] == "missing"
    # Two installs for this folder: either may be the one a session runs.
    mine = row(other, scope="project", projectPath=str(tmp_path))
    assert installed(row(plugin), mine)[0] == installed(mine, row(plugin))[0] == "missing"
    status, detail = installed(row(equal), mine)
    assert status == "missing" and str(other) in detail and str(equal) not in detail
    # Another project's install is not this one's.
    elsewhere = row(other, scope="project", projectPath=str(tmp_path / "elsewhere"))
    assert installed(row(plugin), elsewhere)[0] == "ok"
    assert installed(elsewhere)[0] == "optional"
    assert installed(row(other, scope="project", projectPath=str(tmp_path)))[0] == "missing"
    # Off, broken and unknown.
    assert "switched off" in installed(row(plugin, enabled=False))[1]
    status, detail = installed(row(plugin, errors=["hooks.json is invalid"]))
    assert status == "missing" and "hooks.json is invalid" in detail
    assert installed()[0] == "optional"


def test_a_copy_that_differs_only_in_its_bytes(tmp_path, plugin, installed):
    """Same name, size and time: what a quick comparison would call equal."""
    other = other_copy(plugin)
    path = other / "hooks" / "budget.py"
    stamp = path.stat()
    path.write_bytes(path.read_bytes().replace(b"import", b"import"[::-1], 1))
    os.utime(path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    assert path.stat().st_size == stamp.st_size
    assert not installed.same_hooks(plugin, other)


def test_a_hook_that_no_longer_fails_closed(tmp_path, plugin):
    def drop(data):
        data["hooks"]["PreToolUse"][0]["hooks"][0].pop("onFailure")

    edit_hooks(plugin, drop)
    done, found = check(plugin, tmp_path, options=["block_pkill_full"])
    assert "differs in: onFailure" in found["block_pkill_full"][1] and done.returncode == 1


@pytest.mark.parametrize(
    ("change", "says"),
    [("unnamed", "names no mod"), ("empty", "is empty"), ("gone", "cannot be read")],
)
def test_a_copy_without_its_guard_mod(tmp_path, plugin, change, says):
    module = plugin / "hooks" / "register.ts"
    if change == "unnamed":
        edit_hooks(plugin, lambda data: data.pop("modules"))
    elif change == "empty":
        module.write_text("\n")
    else:
        module.unlink()
    _, found = check(plugin, tmp_path, options=["block_long_bodies"])
    assert found["block_long_bodies"][0] == "ok"
    assert found["mod"][0] == "optional" and says in found["mod"][1]


# --- the user's own switches ------------------------------------------------------------------


def test_a_guard_switched_off_in_git_config_is_the_users_choice(tmp_path, plugin):
    (tmp_path / ".gitconfig").write_text("[phylax]\n\tblockCommitsMd = false\n")
    options = ["block_commits_md", "block_long_bodies"]
    done, found = check(plugin, tmp_path, options=options)
    assert found["block_commits_md"][0] == "n/a"
    assert "phylax.blockCommitsMd to false for every repo" in found["block_commits_md"][1]
    assert found["block_long_bodies"][0] == "ok" and done.returncode == 0


def test_a_guard_switched_off_in_this_repo_is_tested_and_named(tmp_path, plugin):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    config = ["git", "-C", str(tmp_path), "config", "phylax.blockCommitsMd", "off"]
    subprocess.run(config, check=True)
    _, found = check(plugin, tmp_path, options=["block_commits_md"])
    status, detail = found["block_commits_md"]
    assert status == "ok" and "switched off in this repo by its git config" in detail


def test_the_users_session_does_not_reach_the_probes(tmp_path, plugin):
    """Settings of the session the doctor runs in would switch a guard off or move its answer."""
    env = {
        "CLAUDE_CODE_SUBAGENT_MODEL": "opus",
        "CLAUDE_CODE_SUBAGENT_MODEL_FORCE": "1",
        "CLAUDE_PLUGIN_OPTION_REQUIRE_SUBAGENT_MODEL": "false",
        "PHYLAX_GUARD_CHECKED": "1",
        "PHYLAX_BUDGET": "normal",
        "GIT_DIR": str(tmp_path / "nowhere"),
    }
    options = [key for key in OPTIONS if key != "restart_on_update"]
    done, found = check(plugin, tmp_path, options=options, env=env)
    assert failed(found, options) == set(), done.stdout


def test_a_session_whose_folder_is_gone_still_gets_its_lines(tmp_path, monkeypatch):
    doctor = _load("phylax_setup_doctor", PHYLAX / SCRIPTS / "doctor.py")
    gone = tmp_path / "gone"
    gone.mkdir()
    monkeypatch.chdir(gone)
    gone.rmdir()
    found = doctor.option_lines(doctor.parse_options(["block_long_bodies=true"]), None)
    assert [c.status for c in found if c.name == "block_long_bodies"] == ["ok"], found
    monkeypatch.chdir(tmp_path)


# A zone whose time of day differs from this machine's, whatever the hour.
ZONES = ["Etc/GMT+12", "Etc/GMT+6", "Etc/GMT", "Etc/GMT-6", "Etc/GMT-12"]


def test_the_users_option_values_reach_the_hooks(tmp_path, plugin, probes):
    zone = next(z for z in ZONES if probes.greeting_now(z) != probes.greeting_now(""))
    want = probes.greeting_now(zone)
    done, found = check(plugin, tmp_path, ["email_greeting"], args=[f"email_timezone={zone}"])
    status, detail = found["email_greeting"]
    assert status == "ok" and want in detail, done.stdout
    case = probes.Case("x", probes.PASS, tmp_path)
    env = probes.environment(
        "email_greeting", {"email_timezone": zone}, plugin, case, tmp_path / "state"
    )
    assert env["CLAUDE_PLUGIN_OPTION_EMAIL_TIMEZONE"] == zone


GGSHIELD = """\
echo "$*" >> "$HOME/ggshield-calls"
echo '{"scans": []}'
"""


def test_the_made_up_key_is_sent_nowhere_unless_asked(tmp_path, plugin):
    """With ggshield in use the default test scans with gitleaks and says what it left out."""
    calls = tmp_path / "ggshield-calls"
    env = {"GITGUARDIAN_API_KEY": "placeholder"}
    done, found = check(plugin, tmp_path, ["block_secrets"], env=env)
    assert found["ggshield"][0] == "n/a"  # the key alone, without the program

    tools = tmp_path / "with"
    tools.mkdir()

    def run(*more):
        stubs = {"claude": claude([]), "python3": PYTHON, "ggshield": GGSHIELD}
        done = run_doctor(
            plugin / SCRIPTS / "doctor.py",
            "block_secrets=true",
            *more,
            path=stub_dir(tools, stubs, TOOLS),
            home=tmp_path,
            env=env,
        )
        return done, doctor_lines(done)

    done, found = run()
    assert found["block_secrets"][0] == "ok" and done.returncode == 0, done.stdout
    assert found["ggshield"][0] == "optional" and "not tested" in found["ggshield"][1]
    assert "test_ggshield=true" in done.stdout and not calls.exists()
    done, found = run("test_ggshield=true")
    assert calls.exists()
    # This stand-in finds nothing, so the test of the real path fails, as it must.
    assert found["block_secrets"][0] == "missing" and done.returncode == 1


def test_a_stopped_check_leaves_nothing_behind(tmp_path, plugin):
    """The made-up key is in the temporary folder, and a hook may still run."""
    tmp, pids = tmp_path / "tmp", tmp_path / "pids"
    tmp.mkdir()
    pids.mkdir()
    overwrite(
        plugin,
        "import os, pathlib, time\n"
        f"pathlib.Path({str(pids)!r}, str(os.getpid())).touch()\n"
        "time.sleep(60)\n",
    )
    stubs = {"claude": claude([]), "python3": PYTHON}
    env = {"HOME": str(tmp_path), "TMPDIR": str(tmp), "PATH": stub_dir(tmp_path, stubs, TOOLS)}
    script = str(plugin / SCRIPTS / "doctor.py")
    proc = subprocess.Popen([HOOK_PYTHON, script, "block_secrets=true"], env=env, cwd=tmp_path)
    try:
        wait_for(lambda: any(pids.iterdir()))
        proc.terminate()
        assert proc.wait(15) == 143
    finally:
        proc.kill()
    assert list(tmp.iterdir()) == []
    wait_for(lambda: not any(running(int(p.name)) for p in pids.iterdir()))


def wait_for(done, seconds=15):
    end = time.monotonic() + seconds
    while not done():
        assert time.monotonic() < end
        time.sleep(0.05)


def running(pid: int) -> bool:
    found = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True)
    return bool(found.stdout.strip()) and not found.stdout.strip().startswith("Z")


def test_a_hook_past_its_time_leaves_no_child_running(tmp_path, probes):
    case = probes.Case("x", probes.PASS, tmp_path)
    env = probes.environment("budget_mode", {}, PHYLAX, case, tmp_path / "state")
    hook = {"command": f"sleep 60 & echo $! > {shlex.quote(str(tmp_path))}/pid; wait", "timeout": 1}
    answer = probes.start(hook, case, "", env)
    assert answer == probes.Answer(probes.FAILED, "the hook gave no answer in 1 s")
    pid = int((tmp_path / "pid").read_text())
    wait_for(lambda: not running(pid))


def test_a_probes_repository_ignores_the_users_git_setup(tmp_path, probes, monkeypatch):
    template, other = tmp_path / "template", tmp_path / "other.git"
    (template / "info").mkdir(parents=True)
    (template / "info" / "exclude").write_text("bad.py\n")
    home = tmp_path / "home"
    home.mkdir()
    (home / ".gitconfig").write_text(f"[init]\n\ttemplateDir = {template}\n")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("GIT_DIR", str(other))
    repo = probes.new_repo(tmp_path / "one")
    assert (repo / ".git" / "HEAD").is_file() and not other.exists()
    exclude = repo / ".git" / "info" / "exclude"
    assert not exclude.exists() or "bad.py" not in exclude.read_text()
    monkeypatch.setenv("GIT_TEMPLATE_DIR", str(template))
    exclude = probes.new_repo(tmp_path / "two") / ".git" / "info" / "exclude"
    assert not exclude.exists() or "bad.py" not in exclude.read_text()


def test_the_users_choice_is_read_from_the_folder_named(tmp_path, probes, monkeypatch):
    """GIT_DIR of the session would make every folder look like that one repository."""
    other = tmp_path / "other"
    subprocess.run(["git", "init", "-q", str(other)], check=True)
    config = ["git", "-C", str(other), "config", "phylax.blockSecrets", "false"]
    subprocess.run(config, check=True)
    assert probes.off_in_git(other) == {"phylax.blocksecrets"}
    monkeypatch.setenv("GIT_DIR", str(other / ".git"))
    assert probes.off_in_git(tmp_path) == set()


# --- the parts ----------------------------------------------------------------------------


@pytest.fixture
def probes():
    return _load("phylax_setup_doctor", PHYLAX / SCRIPTS / "doctor.py").probes


@pytest.mark.parametrize(
    ("matcher", "tool", "runs"),
    [
        (None, "Bash", True),
        ("", "Bash", True),
        ("*", "Bash", True),
        ("Bash|Monitor", "Monitor", True),
        ("Bash, Monitor", "Monitor", True),
        ("Bash", "BashOutput", False),
        ("mcp__.*__create_draft", "mcp__a__create_draft", True),
        ("^Bash$", "BashOutput", False),
        ("Bash.*", "MyBashTool", True),
    ],
)
def test_matchers_are_read_as_claude_code_reads_them(probes, matcher, tool, runs):
    assert probes.matches(matcher, tool) is runs


@pytest.mark.parametrize(
    ("group", "hook", "field"),
    [({}, {"async": True}, "async"), ({}, {"type": "http"}, "type"), ({"if": "x"}, {}, "if")],
)
def test_a_hook_the_check_cannot_follow_is_not_run(probes, group, hook, field):
    group = {**group, "hooks": [{"type": "command", **hook}]}
    with pytest.raises(probes.Untestable, match=field):
        probes.handlers_for({"PreToolUse": [group]}, "PreToolUse", "Bash")


def test_the_strongest_answer_decides(probes):
    ranked = [probes.FAILED, probes.ODD, probes.DENY, probes.MOVE, probes.WARN, probes.PASS]
    for n, kind in enumerate(ranked):
        answers = [probes.Answer(k) for k in reversed(ranked[n:])]
        assert probes.first(answers).kind == probes.first(answers[::-1]).kind == kind


INPUT = {"model": "opus", "prompt": "p"}
MOVED = {"model": "sonnet", "prompt": "p"}


DENIED = {"permissionDecision": "deny", "permissionDecisionReason": "r"}


def spec(event="PreToolUse", **fields) -> dict:
    return {"hookSpecificOutput": {"hookEventName": event, **fields}}


def decided(decision, **more) -> dict:
    return spec(permissionDecision=decision, permissionDecisionReason="r", **more)


# https://code.claude.com/docs/en/hooks#json-output, and the events' own decision sections.
@pytest.mark.parametrize(
    ("event", "said", "kind"),
    [
        ("PreToolUse", {}, "odd"),
        ("PreToolUse", [], "odd"),
        ("PreToolUse", decided("deny"), "deny"),
        ("PreToolUse", decided("allow"), "pass"),
        ("PreToolUse", spec(permissionDecision="allow"), "pass"),
        ("PreToolUse", spec(additionalContext="c"), "warn"),
        ("PreToolUse", {**spec(additionalContext="c"), "systemMessage": "c"}, "warn"),
        ("PreToolUse", spec(updatedInput=MOVED, additionalContext="c"), "move"),
        # Not the event's own name, or none.
        (
            "PreToolUse",
            {"hookSpecificOutput": {**DENIED, "hookEventName": "Stop"}},
            "odd",
        ),
        (
            "PreToolUse",
            {"hookSpecificOutput": DENIED},
            "odd",
        ),
        # Another decision, no reason, or a field of its own.
        ("PreToolUse", decided("ask"), "odd"),
        ("PreToolUse", decided("defer"), "odd"),
        ("PreToolUse", decided("DENY"), "odd"),
        ("PreToolUse", spec(permissionDecision="deny"), "odd"),
        ("PreToolUse", spec(permissionDecision="deny", permissionDecisionReason=" "), "odd"),
        ("PreToolUse", decided("deny", updatedInput=INPUT), "odd"),
        ("PreToolUse", decided("allow", updatedInput=INPUT), "odd"),
        ("PreToolUse", {**decided("deny"), "continue": True}, "odd"),
        ("PreToolUse", {**decided("allow"), "continue": False}, "odd"),
        # The new input replaces the old one whole.
        ("PreToolUse", spec(updatedInput={"model": "sonnet"}, additionalContext="c"), "odd"),
        ("PreToolUse", spec(updatedInput=INPUT, additionalContext="c"), "odd"),
        # Another event's shape.
        ("PreToolUse", {"decision": "block", "reason": "r"}, "odd"),
        ("PreToolUse", {"decision": "deny", "reason": "r"}, "odd"),
        ("Stop", {"decision": "block", "reason": "r"}, "deny"),
        ("Stop", {"decision": "block"}, "odd"),
        ("Stop", {"decision": "approve", "reason": "r"}, "odd"),
        ("Stop", spec("Stop", additionalContext="c"), "odd"),
        ("SessionStart", spec("SessionStart", additionalContext="c"), "warn"),
        ("SessionStart", spec("UserPromptSubmit", additionalContext="c"), "odd"),
        ("UserPromptSubmit", spec("UserPromptSubmit", permissionDecision="allow"), "odd"),
    ],
)
def test_what_an_answer_means(probes, event, said, kind):
    case = probes.Case("x", probes.PASS, ROOT, "Agent", INPUT, event=event)
    assert probes.read(case, 0, json.dumps(said), "").kind == kind


@pytest.mark.parametrize(
    ("code", "out", "kind"),
    [
        (0, "", "pass"),
        (0, "checked", "odd"),
        (0, '{"decision": "block"', "odd"),
        (0, "note\n" + json.dumps(decided("deny")), "odd"),
        (2, "", "failed"),
        (1, json.dumps(decided("deny")), "failed"),
    ],
)
def test_what_an_exit_code_and_other_output_mean(probes, code, out, kind):
    assert probes.read(probes.Case("x", probes.PASS, ROOT), code, out, "").kind == kind


def test_false_values_are_the_guards_own(probes, monkeypatch):
    monkeypatch.syspath_prepend(str(PHYLAX / "hooks"))
    import git_checks  # ty: ignore[import-not-found]

    assert git_checks.FALSE_VALUES == probes.FALSE_VALUES
    for option in GIT:
        assert git_checks.repo_key(option) == probes.git_key(option)


def test_windows_runs_a_hook_in_git_bash(probes, tmp_path, monkeypatch):
    monkeypatch.delenv("CLAUDE_CODE_GIT_BASH_PATH", raising=False)
    git, bash = tmp_path / "Git" / "cmd" / "git.exe", tmp_path / "Git" / "bin" / "bash.exe"
    monkeypatch.setattr(probes.shutil, "which", lambda name: str(git))
    with pytest.raises(probes.Untestable, match="Git Bash"):
        probes.shell_argv("x", win=True)
    for path in (git, bash):
        path.parent.mkdir(parents=True)
        path.write_text("")
    assert probes.shell_argv("x", win=True) == [str(bash), "-c", "x"]
    monkeypatch.setenv("CLAUDE_CODE_GIT_BASH_PATH", "D:\\bash.exe")
    assert probes.shell_argv("x", win=True) == ["D:\\bash.exe", "-c", "x"]
    assert probes.shell_argv("x", win=False) == ["/bin/sh", "-c", "x"]


@pytest.mark.parametrize("win", [False, True])
def test_a_hook_writes_only_into_the_probes_folder(probes, tmp_path, monkeypatch, win):
    monkeypatch.delenv("GIT_CONFIG_GLOBAL", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path / "me"))
    case = probes.Case("x", probes.PASS, tmp_path)
    state = tmp_path / "state"
    env = probes.environment("budget_mode", {}, PHYLAX, case, state, win=win)
    written = ["XDG_STATE_HOME", "XDG_RUNTIME_DIR", "TMPDIR", "CLAUDE_CONFIG_DIR"]
    written += ["CLAUDE_PLUGIN_DATA", *(["HOME", "TEMP", "TMP"] if win else [])]
    for name in written:
        assert pathlib.Path(env[name]).is_relative_to(state), name
    on = {k for k, v in env.items() if k.startswith("CLAUDE_PLUGIN_OPTION_") and v == "true"}
    assert on == {"CLAUDE_PLUGIN_OPTION_BUDGET_MODE"}
    # git still reads the user's settings, where a guard can be switched off.
    kept = env["GIT_CONFIG_GLOBAL"] if win else os.path.join(env["HOME"], ".gitconfig")
    assert kept == str(tmp_path / "me" / ".gitconfig")


def test_the_made_up_key_never_reaches_the_report(probes, tmp_path):
    bad, _ = probes.secret(tmp_path, {})
    key = (bad.cwd / "bad.py").read_text().split('"')[1]
    assert key.startswith("ghp_") and len(key) == 40
    assert key not in bad.what and key not in bad.tool_input["command"]
    assert key not in (PHYLAX / SCRIPTS / "probes.py").read_text()


def test_an_unknown_time_zone_is_no_reason_to_skip_the_greeting(probes):
    assert probes.greeting_now("Mars/Olympus") == probes.greeting_now("")
    assert probes.greeting_now("UTC").startswith("Good ")
