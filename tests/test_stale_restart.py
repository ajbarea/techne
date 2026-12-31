"""Tests for the opt-in restart_on_update hook in plugins/phylax/hooks/stale_restart.py.

The safety check is tested in process against fixture session files and a fake /proc.
The hook and the handoff run as subprocesses, the way Claude Code and the launcher run
them, with stub `claude`, `tmux` and shell executables on PATH. Handoff cases signal real
child processes, since sending SIGTERM to the right pid, and nothing else, is the point.
"""

from __future__ import annotations

import json
import mmap
import os
import pathlib
import pty
import re
import shlex
import shutil
import signal
import subprocess
import time
import uuid

import pytest
from conftest import HOOK_PYTHON, _load, hook_env, hook_handlers, hook_shell

ROOT = pathlib.Path(__file__).resolve().parent.parent
PLUGIN = ROOT / "plugins" / "phylax"
SCRIPT = PLUGIN / "hooks" / "stale_restart.py"
HOOKS_JSON = PLUGIN / "hooks" / "hooks.json"
ENTRY = PLUGIN / "hooks" / "restart_hook.py"
MANIFEST = PLUGIN / ".claude-plugin" / "plugin.json"
OPTION = "restart_on_update"
EVENTS = ("SessionStart", "Notification", "Stop", "UserPromptSubmit", "SessionEnd")

OLD, NEW = "2.1.287", "2.1.288"
SID = "11111111-2222-3333-4444-555555555555"
OTHER = "99999999-2222-3333-4444-555555555555"
PROMPT = "aaaaaaaa-0000-4000-8000-000000000001"
SAID = "All done."
QUIET_TURN = {
    "hook_event_name": "Stop",
    "session_id": SID,
    "prompt_id": PROMPT,
    "last_assistant_message": SAID,
    "background_tasks": [],
    "session_crons": [],
}
IDLE = {"hook_event_name": "Notification", "notification_type": "idle_prompt", "session_id": SID}
# Only a session that saves is stopped, so nothing in the new window may keep it from saving.
SKIP, CHILD = "CLAUDE_CODE_SKIP_PROMPT_HISTORY", "CLAUDE_CODE_CHILD_SESSION"
SAVES = f"-u {SKIP} -u {CHILD}"
WSL = {"WSL_DISTRO_NAME": "Ubuntu", "WT_SESSION": "x", "CLAUDE_PID": "4242"}
TMUX_STUB = (
    'case "$1" in display-message) echo "$STUB_PANE_PID" ;; '
    '*) echo "tmux $*" >> "$STUB_LOG" ;; esac'
)


@pytest.fixture(scope="module")
def sr():
    return _load("phylax_stale_restart", SCRIPT)


def stub(path: pathlib.Path, body: str) -> pathlib.Path:
    path.write_text(f"#!/bin/sh\n{body}\n")
    path.chmod(0o755)
    return path


def write_stat(proc: pathlib.Path, pid: int, comm: str, ppid: int, start: str, state="S"):
    d = proc / str(pid)
    d.mkdir(parents=True, exist_ok=True)
    (d / "environ").write_bytes(b"HOME=/home/u\0")
    # Fields 5..21 between ppid and starttime are irrelevant to the hook.
    fields = [str(pid), f"({comm})", state, str(ppid)] + ["0"] * 17 + [start, "0", "0"]
    (d / "stat").write_text(" ".join(fields) + "\n")


def write_cmdline(proc: pathlib.Path, pid: int, argv: list[str]) -> None:
    (proc / str(pid) / "cmdline").write_bytes(b"\0".join(a.encode() for a in argv) + b"\0")


def real_start(pid: int) -> str:
    return pathlib.Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[19]


def session(pid: int, start: str, **over) -> dict:
    data = {
        "pid": pid,
        "sessionId": SID,
        "cwd": "/work",
        "procStart": start,
        "version": OLD,
        "kind": "interactive",
        "status": "idle",
        "name": "probe",
    }
    data.update(over)
    return data


@pytest.fixture
def env(tmp_path, sr, monkeypatch):
    """Fixture dirs, the module pointed at them, and an environment for subprocesses."""
    sessions, proc, runtime, bin_, home = (
        tmp_path / n for n in ("sessions", "proc", "run", "bin", "home")
    )
    for d in (sessions, proc, runtime, bin_, home):
        d.mkdir()
    state = runtime / f"phylax-restart-{os.getuid()}"
    state.mkdir(mode=0o700)
    versions = tmp_path / "share" / "claude" / "versions"
    versions.mkdir(parents=True)
    stub(versions / NEW, 'echo "$@" >> "$STUB_LOG"')
    (bin_ / "claude").symlink_to(versions / NEW)
    monkeypatch.setattr(sr, "SESSIONS", sessions)
    monkeypatch.setattr(sr, "PROC", proc)
    monkeypatch.setattr(sr, "STATE", state)
    monkeypatch.setenv("HOME", str(home))
    for name in ("ANTHROPIC_MODEL", "CLAUDE_CONFIG_DIR", "CLAUDE_PID"):
        monkeypatch.delenv(name, raising=False)
    sub = hook_env(
        drop=("TMUX", "WT_", "WSL_", "ANTHROPIC_MODEL", "CLAUDE_CONFIG_DIR", "CLAUDE_PID"),
        PATH=f"{bin_}:/usr/bin:/bin",
        HOME=str(home),
        PHYLAX_RESTART_SESSIONS=str(sessions),
        PHYLAX_RESTART_PROC=str(proc),
        XDG_RUNTIME_DIR=str(runtime),
        PHYLAX_RESTART_COUNTDOWN="0",
        PHYLAX_RESTART_TERM_WAIT="3",
        PHYLAX_RESTART_SHELL_WAIT="1",
        PHYLAX_RESTART_LATE_WAIT="1",
        STUB_LOG=str(tmp_path / "stub.log"),
        SHELL="/bin/bash",
    )
    saved = tmp_path / f"{SID}.jsonl"
    write_transcript(saved, [])
    return {
        "sr": sr,
        "transcript": str(saved),
        "sessions": sessions,
        "proc": proc,
        "bin": bin_,
        "state": state,
        "env": sub,
        "log": tmp_path / "stub.log",
        "tmp": tmp_path,
        "home": home,
    }


def calls(env) -> list[str]:
    return env["log"].read_text().splitlines() if env["log"].exists() else []


def put_session(env, data: dict) -> None:
    (env["sessions"] / f"{data['pid']}.json").write_text(json.dumps(data))


def hook_log(env) -> str:
    path = env["state"] / "log"
    return path.read_text() if path.exists() else ""


def user_settings(env, model: str) -> None:
    (env["home"] / ".claude").mkdir(exist_ok=True)
    (env["home"] / ".claude" / "settings.json").write_text(json.dumps({"model": model}))


def user_line(prompt: str = PROMPT, content: object = "hi") -> str:
    message = {"role": "user", "content": content}
    return json.dumps({"type": "user", "promptId": prompt, "message": message}) + "\n"


def reply_line(text: str = SAID, model: str = "claude-opus-5-5") -> str:
    message = {"model": model, "content": [{"type": "text", "text": text}]}
    return json.dumps({"type": "assistant", "message": message}) + "\n"


OLDER = user_line("older") + reply_line()


def chained(text: str, after: str | None = None) -> tuple[str, str | None]:
    """TEXT as Claude Code writes it, each message naming the one before it, from AFTER on; and
    the last one's id."""
    out = []
    for line in text.splitlines(keepends=True):
        if '"message"' in line or '"system"' in line:
            entry = {"parentUuid": after, **json.loads(line), "uuid": str(uuid.uuid4())}
            after = entry["uuid"]
            line = json.dumps(entry, separators=(",", ":")) + "\n"
        out.append(line)
    return "".join(out), after


def write_transcript(path: pathlib.Path, models: list[str]) -> str:
    """The turn QUIET_TURN ends, in replies by MODELS."""
    replies = [reply_line(model=m) for m in models or ["<synthetic>"]]
    end = '{"type": "system", "content": "assistant"}\n'
    path.write_text(chained(user_line() + "".join(replies) + end)[0])
    return str(path)


def seen_path(env, pid: int, start: str) -> pathlib.Path:
    return env["state"] / f"saved-{pid}-{start}.json"


def write_seen(env, sr, pid: int, start: str, path: str) -> None:
    """The hook has followed the process from its start, through the turn QUIET_TURN ends."""
    seen = None
    env["state"].mkdir(mode=0o700, exist_ok=True)
    fresh = {"lost": None, "prompt": None, "at": 0, "marks": [], **sr.looked(path, 0)}
    seen = sr.watched({**QUIET_TURN, "transcript_path": path}, "Stop", fresh)
    seen_path(env, pid, start).write_text(json.dumps(seen))


# --- the safety check ----------------------------------------------------------


@pytest.fixture
def live(env, sr):
    """A fake live claude process 4242 with start time 777, after a quiet turn."""
    write_stat(env["proc"], 4242, "claude", 4000, "777")
    sr.record_turn(QUIET_TURN, SID, 4242)
    write_seen(env, sr, 4242, "777", env["transcript"])
    return session(4242, "777")


def test_session_blocker_passes_an_idle_interactive_session(sr, live):
    assert sr.session_blocker(live) is None


@pytest.mark.parametrize(
    ("over", "reason"),
    [
        ({"kind": "bg"}, "not interactive"),
        ({"status": "busy"}, "not idle"),
        ({"status": "shell"}, "not idle"),
        ({"status": None}, "not idle"),
        ({"procStart": "778"}, "pid reused"),
        ({"pid": 4243}, "pid reused"),
        ({"pid": "4242"}, "pid reused"),
    ],
)
def test_session_blocker_refuses(sr, live, over, reason):
    live.update(over)
    assert reason in sr.session_blocker(live)


def test_session_blocker_refuses_a_missing_session_or_a_zombie(sr, env, live):
    assert sr.session_blocker(None) == "no live session file"
    write_stat(env["proc"], 4242, "claude", 4000, "777", state="Z")
    assert "pid reused" in sr.session_blocker(live)


@pytest.mark.parametrize(
    ("turn", "reason"),
    [
        ({"background_tasks": [{"type": "shell", "status": "running"}]}, "running: 1"),
        ({"background_tasks": [{"type": "subagent", "status": "running"}]}, "running: 1"),
        ({"background_tasks": [{"status": "queued"}]}, "running: 1"),
        ({"background_tasks": [{"status": "completed"}, "?"]}, "running: 1"),
        ({"background_tasks": None}, "running: None"),
        ({"session_crons": [{"id": "c1"}]}, "session crons: 1"),
        ({"session_crons": "x"}, "session crons: None"),
    ],
)
def test_session_blocker_refuses_after_a_busy_turn(sr, live, turn, reason):
    sr.record_turn({**QUIET_TURN, **turn}, SID, 4242)
    assert reason in sr.session_blocker(live)


def test_session_blocker_clears_once_tasks_end(sr, live):
    sr.record_turn({**QUIET_TURN, "background_tasks": [{"status": "running"}]}, SID, 4242)
    assert sr.session_blocker(live) is not None
    sr.record_turn({**QUIET_TURN, "background_tasks": [{"status": "killed"}]}, SID, 4242)
    assert sr.session_blocker(live) is None


def test_session_blocker_ignores_a_turn_another_process_recorded(sr, env, live):
    # The same conversation open in a second process ended a quiet turn of its own.
    write_stat(env["proc"], 4250, "claude", 1, "99")
    sr.record_turn(QUIET_TURN, SID, 4250)
    assert sr.session_blocker(live) == "last turn recorded by another process"


@pytest.mark.parametrize(
    ("running", "installed", "reason"),
    [
        (OLD, NEW, None),
        ("2.1.9", "2.1.10", None),
        (NEW, NEW, "not newer"),
        ("2.1.300", NEW, "not newer"),
        (None, NEW, "unknown"),
        (OLD, None, "unknown"),
        ("2.1", NEW, "unknown"),
    ],
)
def test_version_blocker_only_moves_forward(sr, running, installed, reason):
    got = sr.version_blocker(running, installed)
    assert got is None if reason is None else reason in got


def test_session_for_takes_only_the_hooks_parent(sr, env, monkeypatch):
    for pid in (4242, 4250):
        write_stat(env["proc"], pid, "claude", 1, str(pid))
        put_session(env, session(pid, str(pid)))
    monkeypatch.setenv("CLAUDE_PID", "4250")
    assert sr.session_for(SID)["pid"] == 4250
    assert sr.session_for("other") is None
    monkeypatch.setenv("CLAUDE_PID", "4241")  # no session file
    assert sr.session_for(SID) is None
    put_session(env, session(4241, "1"))  # a file, but no such process
    assert sr.session_for(SID) is None


def test_installed_version_reads_the_native_symlink(sr, env):
    assert sr.installed_version(str(env["bin"] / "claude")) == NEW


def test_installed_version_falls_back_to_running_it(sr, env):
    other = stub(env["tmp"] / "claude-npm", 'echo "2.1.300 (Claude Code)"')
    assert sr.installed_version(str(other)) == "2.1.300"
    assert sr.installed_version(None) is None


def test_state_ok_trusts_only_a_private_dir_we_own(sr, tmp_path):
    fresh = tmp_path / "fresh"
    assert sr.state_ok(fresh)
    assert fresh.stat().st_mode & 0o777 == 0o700
    shared = tmp_path / "shared"
    shared.mkdir()
    shared.chmod(0o777)
    assert not sr.state_ok(shared)
    link = tmp_path / "link"
    link.symlink_to(fresh)
    assert not sr.state_ok(link)
    assert not sr.state_ok(tmp_path / "missing" / "deeper")


def test_send_signals_only_the_process_that_started_then(sr, tmp_path):
    child = subprocess.Popen(["sleep", "60"])
    try:
        start = real_start(child.pid)
        sr.PROC, saved = pathlib.Path("/proc"), sr.PROC
        try:
            assert not sr.send(child.pid, "1", signal.SIGTERM)
            assert child.poll() is None
            assert sr.send(child.pid, start, signal.SIGTERM)
            assert child.wait(timeout=5) == -signal.SIGTERM
            assert not sr.send(child.pid, start, signal.SIGTERM)  # reaped: gone
        finally:
            sr.PROC = saved
    finally:
        if child.poll() is None:
            child.kill()


# --- flags ---------------------------------------------------------------------


def test_carry_flags_keeps_the_allowlist_only(sr, env):
    write_stat(env["proc"], 4242, "claude", 1, "1")
    argv = [
        "claude",
        "--model",
        "opus",
        "--resume",
        "old-id",
        "-c",
        "--plugin-dir",
        "/a b",
        "--plugin-dir=/c",
        "--add-dir",
        "/x",
        "/y",
        "--verbose",
        "--worktree",
        "wt",
        "-n",
        "name",
        "--settings=s.json",
        "--session-id",
        "abc",
        "--mcp-config",
        "m.json",
        "--allow-dangerously-skip-permissions",
        "fix the bug",
    ]
    write_cmdline(env["proc"], 4242, argv)
    assert sr.carry_flags(4242) == [
        "--model",
        "opus",
        "--plugin-dir",
        "/a b",
        "--plugin-dir=/c",
        "--add-dir",
        "/x",
        "/y",
        "--verbose",
        "--settings=s.json",
        "--mcp-config",
        "m.json",
        "--allow-dangerously-skip-permissions",
    ]


def test_carry_flags_drops_a_trailing_value_flag(sr, env):
    write_stat(env["proc"], 4242, "claude", 1, "1")
    write_cmdline(env["proc"], 4242, ["claude", "--add-dir", "--model"])
    assert sr.carry_flags(4242) == []
    assert sr.carry_flags(9999) == []


def test_last_model_takes_the_latest_real_reply(sr, tmp_path):
    t = write_transcript(
        tmp_path / "t.jsonl", ["claude-haiku-4-5", "claude-opus-5-5", "<synthetic>"]
    )
    assert sr.last_model(t) == "claude-opus-5-5"
    assert sr.last_model(str(tmp_path / "missing.jsonl")) is None
    assert sr.last_model(None) is None


@pytest.mark.parametrize(
    ("flags", "default", "live", "pinned"),
    [
        ([], "opus", "claude-opus-5-5", None),  # a plain resume lands on the same model
        ([], "opus[1m]", "claude-opus-5-5", None),  # and keeps [1m]
        ([], "opusplan", "claude-sonnet-5-5", None),  # opusplan runs sonnet too
        ([], "sonnet", "claude-opus-5-5", "claude-opus-5-5"),  # default moved elsewhere
        ([], None, "claude-opus-5-5", "claude-opus-5-5"),  # nothing to resume onto
        (["--model", "haiku"], "opus", "claude-opus-5-5", "claude-opus-5-5"),  # /model after
        (["--model", "opus"], "sonnet", "claude-opus-5-5", None),  # launch flag holds
        (["--fallback-model", "sonnet"], "opus", "claude-sonnet-5-5", None),  # a fallback reply
    ],
)
def test_resume_flags_pin_the_model_only_when_a_resume_would_change_family(
    sr, env, flags, default, live, pinned
):
    if default:
        user_settings(env, default)
    t = write_transcript(env["tmp"] / "t.jsonl", [live])
    got = sr.resume_flags(list(flags), t, {}, str(env["tmp"]))
    assert sr.flag_value(got, "--model") == (pinned or sr.flag_value(flags, "--model"))


def test_resume_flags_read_project_settings_first(sr, env):
    user_settings(env, "opus")
    (env["tmp"] / ".claude").mkdir()
    (env["tmp"] / ".claude" / "settings.local.json").write_text('{"model": "sonnet"}')
    t = write_transcript(env["tmp"] / "t.jsonl", ["claude-sonnet-5-5"])
    assert sr.resume_flags([], t, {}, str(env["tmp"])) == []


def test_resume_flags_pass_on_the_old_process_model_env(sr, env):
    # ANTHROPIC_MODEL was set for the old process only; the new tab will not have it.
    user_settings(env, "opus")
    t = write_transcript(env["tmp"] / "t.jsonl", ["claude-sonnet-5-5"])
    cwd = str(env["tmp"])
    assert sr.resume_flags([], t, {}, cwd, env_model="sonnet") == ["--model", "sonnet"]
    flags = ["--model", "haiku[1m]"]
    assert sr.resume_flags(flags, None, {}, cwd, env_model="sonnet") == flags


def test_process_env_reads_one_variable(sr, env):
    write_stat(env["proc"], 4242, "claude", 1, "1")
    (env["proc"] / "4242" / "environ").write_bytes(b"A=1\0ANTHROPIC_MODEL=opus[1m]\0B=\0")
    assert sr.process_env(4242, "ANTHROPIC_MODEL") == "opus[1m]"
    assert sr.process_env(4242, "B") is None
    assert sr.process_env(4242, "MISSING") is None
    assert sr.process_env(9999, "ANTHROPIC_MODEL") is None


def test_resume_flags_take_effort_and_mode_from_the_turn(sr, env):
    user_settings(env, "opus")
    turn = {"effort": {"level": "xhigh"}, "permission_mode": "plan"}
    flags = ["--effort=low", "--verbose", "--permission-mode", "default"]
    assert sr.resume_flags(flags, None, turn, str(env["tmp"])) == [
        "--verbose",
        "--effort",
        "xhigh",
        "--permission-mode",
        "plan",
    ]
    bad = {"effort": {"level": "ludicrous"}, "permission_mode": "x"}
    assert sr.resume_flags(["--verbose"], None, bad, str(env["tmp"])) == ["--verbose"]


@pytest.mark.parametrize(
    ("mode", "expect"),
    [
        ("default", ["--permission-mode", "default", "--allow-dangerously-skip-permissions"]),
        (
            "bypassPermissions",
            ["--dangerously-skip-permissions", "--permission-mode", "bypassPermissions"],
        ),
        (None, ["--allow-dangerously-skip-permissions"]),  # mode unknown: bypass stays off
        ("delegate", ["--allow-dangerously-skip-permissions"]),
    ],
)
def test_resume_flags_do_not_switch_bypass_back_on(sr, env, mode, expect):
    user_settings(env, "opus")
    flags = ["--dangerously-skip-permissions"]
    assert sr.resume_flags(flags, None, {"permission_mode": mode}, str(env["tmp"])) == expect


@pytest.mark.parametrize(
    "flags", [["--permission-mode", "bypassPermissions"], ["--permission-mode=bypassPermissions"]]
)
def test_resume_flags_do_not_restore_a_bypass_launch_mode_when_the_mode_is_unknown(sr, env, flags):
    user_settings(env, "opus")
    got = sr.resume_flags(flags, None, {}, str(env["tmp"]))
    assert got == ["--allow-dangerously-skip-permissions"]


# --- which shell or pane may go ------------------------------------------------


def tab(env, *, shell="bash", parent="Relay(300)", extra_child=False):
    write_stat(env["proc"], 4242, "claude", 300, "777")
    write_stat(env["proc"], 300, shell, 200, "55")
    write_stat(env["proc"], 200, parent, 1, "5")
    if extra_child:
        write_stat(env["proc"], 4300, "npm", 300, "60")


@pytest.mark.parametrize(
    ("kw", "closable"),
    [
        ({}, True),
        ({"shell": "-bash"}, True),
        ({"shell": "zsh"}, True),
        ({"parent": "bash"}, False),  # a nested shell
        ({"shell": "python3"}, False),
        ({"shell": "fish"}, False),
        ({"extra_child": True}, False),  # a job would die with the tab
    ],
)
def test_closable_shell_only_takes_a_tabs_top_shell_with_no_jobs(sr, env, kw, closable):
    tab(env, **kw)
    got = sr.closable_shell(4242)
    assert (got == {"pid": 300, "start": "55"}) if closable else got is None


@pytest.mark.parametrize(
    ("root", "setup", "expect"),
    [
        (4242, None, {"pane": "%3", "shell": None}),
        (300, None, {"pane": "%3", "shell": {"pid": 300, "start": "55"}}),
        (300, "job", None),  # npm run dev & in the same shell
        (300, "nvim", None),  # claude inside an editor's terminal
        (None, None, None),  # tmux could not say
    ],
)
def test_respawnable_pane_only_when_nothing_else_runs_there(
    sr, env, monkeypatch, root, setup, expect
):
    parent = 300
    write_stat(env["proc"], 300, "bash", 200, "55")
    if setup == "job":
        write_stat(env["proc"], 4300, "npm", 300, "60")
    if setup == "nvim":
        write_stat(env["proc"], 310, "nvim", 300, "56")
        parent = 310
    write_stat(env["proc"], 4242, "claude", parent, "777")
    monkeypatch.setattr(sr, "tmux_out", lambda *a: None if root is None else str(root))
    assert sr.respawnable_pane(session(4242, "777", tmux="w:@0.%3")) == expect


@pytest.mark.parametrize(
    ("value", "pane"),
    [("main:@0.%3", "%3"), ("a.b:@1.%12", "%12"), ("main:@0", None), (None, None), ("x.y", None)],
)
def test_tmux_pane(sr, value, pane):
    assert sr.tmux_pane({"tmux": value}) == pane


def test_resume_script_quotes_and_closes_on_marker(sr):
    plan = {"claude": "/bin/claude", "sessionId": SID, "flags": ["--plugin-dir", "/a b"]}
    script = sr.resume_script({**plan, "config": "/c d"})
    resume = f"/bin/claude --resume {SID} --plugin-dir '/a b'; "
    assert script.startswith(f"env {SAVES} 'CLAUDE_CONFIG_DIR=/c d' {resume}")
    assert sr.resume_script({**plan, "config": None}).startswith(
        f"env {SAVES} -u CLAUDE_CONFIG_DIR {resume}"
    )
    assert '"${XDG_RUNTIME_DIR:-/tmp}/phylax-restart-$(id -u)/close-$$"' in script
    assert script.endswith('exec "$0" -l')


def test_the_resumed_session_saves_whatever_the_new_window_holds(env, old_claude):
    """The window has the environment of the tmux server, not that of the stopped session."""
    put_real_session(env, old_claude)
    claude = stub(
        env["tmp"] / "claude", f'case $1 in --version) echo {NEW} ;; *) env > "$STUB_LOG" ;; esac'
    )
    plan = write_plan(env, old_claude.pid, claude=str(claude), shell="/bin/bash")
    proc = run_handoff(env, plan, **{SKIP: "1", CHILD: "1"})
    assert proc.returncode == 0, proc.stdout + proc.stderr
    names = {line.partition("=")[0] for line in calls(env)}
    assert "HOME" in names and not names & {SKIP, CHILD}


def test_resume_script_marker_matches_the_hook_state_dir(tmp_path):
    runtime = tmp_path / "rt"
    runtime.mkdir()
    out = subprocess.run(
        ["bash", "-c", 'echo "${XDG_RUNTIME_DIR:-/tmp}/phylax-restart-$(id -u)/close-$$"'],
        env={**os.environ, "XDG_RUNTIME_DIR": str(runtime)},
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert out.startswith(f"{runtime}/phylax-restart-{os.getuid()}/close-")


def test_wt_launch_argv(sr, monkeypatch, tmp_path):
    monkeypatch.setenv("WSL_DISTRO_NAME", "Ubuntu")
    plan = {"name": 'a;b"c', "sessionId": SID, "cwd": "/w d", "shell": "/bin/bash"}
    argv = sr.launch_argv("wt", plan, tmp_path / "plan.json")
    assert argv is not None
    assert argv[:6] == ["wt.exe", "-w", "0", "new-tab", "--title", "claude restart: abc"]
    assert argv[6:12] == ["wsl.exe", "-d", "Ubuntu", "--cd", "/w d", "--"]
    assert argv[12:14] == ["/bin/bash", "-lic"]
    assert argv[14].startswith("exec ") and argv[14].endswith(f"handoff {tmp_path}/plan.json")


def test_wt_launch_argv_refuses_a_semicolon_it_cannot_pass(sr, monkeypatch, tmp_path):
    monkeypatch.setenv("WSL_DISTRO_NAME", "Ubuntu")
    plan = {"name": "n", "sessionId": SID, "cwd": "/home/u/a;b", "shell": "/bin/bash"}
    assert sr.launch_argv("wt", plan, tmp_path / "plan.json") is None


def test_tmux_launch_argv_opens_a_window_in_the_same_session(sr, tmp_path):
    plan = {"tmux": "work:@2.%7", "cwd": "/w"}
    argv = sr.launch_argv("tmux", plan, tmp_path / "p.json")
    assert argv is not None
    assert argv[:8] == ["tmux", "new-window", "-t", "=work:", "-n", "claude-restart", "-c", "/w"]
    assert argv[-1].endswith(f"handoff {tmp_path}/p.json")


# --- the hook, as Claude Code runs it ------------------------------------------


def run_hook(env, event: dict, extra_env: dict | None = None) -> dict | None:
    """Every event names the prompt and the saved transcript, as Claude Code's do, unless the
    test says else."""
    event = {"transcript_path": env["transcript"], "prompt_id": PROMPT, **event}
    proc = subprocess.run(
        [HOOK_PYTHON, str(ENTRY)],
        input=json.dumps(event),
        capture_output=True,
        text=True,
        env={**env["env"], **(extra_env or {})},
        check=False,
        timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stderr == ""
    return json.loads(proc.stdout) if proc.stdout.strip() else None


@pytest.fixture
def tmux_env(env, live):
    """A stale idle session that is tmux pane %3's first process, with a logging tmux stub."""
    stub(env["bin"] / "tmux", TMUX_STUB)
    env["env"]["STUB_PANE_PID"] = "4242"
    env["env"]["CLAUDE_PID"] = "4242"
    live["tmux"] = "work:@0.%3"
    put_session(env, live)
    write_cmdline(env["proc"], 4242, ["claude", "--model", "opus", "hello"])
    user_settings(env, "opus")
    return env


def plan_of(env) -> dict:
    return json.loads((env["state"] / f"plan-{SID}.json").read_text())


def test_hook_launches_one_handoff_and_says_so(tmux_env):
    out = run_hook(tmux_env, IDLE)
    assert out is not None
    assert "a new tmux window" in out["systemMessage"]
    (call,) = calls(tmux_env)
    assert call.startswith("tmux new-window -t =work: -n claude-restart -c /work ")
    assert f"{SCRIPT} handoff " in call
    plan = plan_of(tmux_env)
    assert plan["flags"] == ["--model", "opus"]
    assert plan["respawn"] == {"pane": "%3", "shell": None}
    assert plan["closeShell"] is None and plan["launcher"] == "tmux"
    assert (plan["version"], plan["installed"]) == (OLD, NEW)
    # A second idle_prompt while the handoff is pending launches nothing.
    assert run_hook(tmux_env, IDLE) is None
    assert len(calls(tmux_env)) == 1


def test_a_session_with_a_config_folder_of_its_own_is_found_and_resumed_in_it(
    tmux_env, live, old_claude
):
    """The window of the handoff can have another folder, or none."""
    config, env = tmux_env["tmp"] / "work", tmux_env["env"]
    (config / "sessions").mkdir(parents=True)
    (config / "settings.json").write_text('{"model": "sonnet"}')
    del env["PHYLAX_RESTART_SESSIONS"]
    transcript = write_transcript(tmux_env["tmp"] / f"{SID}.jsonl", ["claude-sonnet-5-5"])
    write_cmdline(tmux_env["proc"], 4242, ["claude"])
    event = {**IDLE, "transcript_path": transcript}
    own = {"CLAUDE_CONFIG_DIR": str(config)}
    assert run_hook(tmux_env, event, own) is None
    (config / "sessions" / "4242.json").write_text(json.dumps(live))
    assert run_hook(tmux_env, event, own) is not None
    plan = plan_of(tmux_env)
    assert plan["config"] == str(config) and "--model" not in plan["flags"]

    real = session(old_claude.pid, real_start(old_claude.pid))
    (config / "sessions" / f"{old_claude.pid}.json").write_text(json.dumps(real))
    write_turn(tmux_env, old_claude.pid, tasks=0)
    write_seen(tmux_env, tmux_env["sr"], old_claude.pid, real["procStart"], transcript)
    kept = {key: plan[key] for key in ("config", "sessions")}
    env["CLAUDE_CONFIG_DIR"] = str(tmux_env["tmp"] / "another")
    proc = run_handoff(tmux_env, write_plan(tmux_env, old_claude.pid, **kept))
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert f"env {SAVES} CLAUDE_CONFIG_DIR={config} " in calls(tmux_env)[-1]


def test_hook_plan_carries_the_live_effort_and_mode(tmux_env):
    turn = {**QUIET_TURN, "effort": {"level": "high"}, "permission_mode": "bypassPermissions"}
    assert run_hook(tmux_env, turn) is None
    t = write_transcript(tmux_env["tmp"] / f"{SID}.jsonl", ["claude-opus-5-5"])
    write_seen(tmux_env, tmux_env["sr"], 4242, "777", t)
    assert run_hook(tmux_env, {**IDLE, "transcript_path": t}) is not None
    assert plan_of(tmux_env)["flags"] == [
        "--model",
        "opus",
        "--effort",
        "high",
        "--permission-mode",
        "bypassPermissions",
    ]


def test_hook_ignores_other_notifications_and_busy_sessions(tmux_env, live):
    assert run_hook(tmux_env, {**IDLE, "notification_type": "permission_prompt"}) is None
    put_session(tmux_env, {**live, "status": "busy"})
    assert run_hook(tmux_env, IDLE) is None
    assert calls(tmux_env) == []
    assert hook_log(tmux_env) == ""  # routine skips are not logged


def test_hook_never_moves_a_session_to_an_older_build(tmux_env, live):
    put_session(tmux_env, {**live, "version": "2.1.300"})
    assert run_hook(tmux_env, IDLE) is None
    assert calls(tmux_env) == []


def test_prompt_submit_clears_the_turn_so_an_interrupted_turn_blocks(tmux_env):
    assert run_hook(tmux_env, {**IDLE, "hook_event_name": "UserPromptSubmit"}) is None
    assert not (tmux_env["state"] / f"turn-{SID}.json").exists()
    assert run_hook(tmux_env, IDLE) is None  # Esc skipped Stop: nothing recorded
    with open(tmux_env["transcript"], "a") as f:
        f.write(reply_line())
    assert run_hook(tmux_env, QUIET_TURN) is None
    assert run_hook(tmux_env, IDLE) is not None


def test_session_end_removes_its_state(tmux_env):
    for stem in ("notice", "declined"):
        (tmux_env["state"] / f"{stem}-{SID}").write_text("x")
    seen_path(tmux_env, 4242, "777").with_suffix(".taken").write_text("{}")  # by a killed hook
    end = {"hook_event_name": "SessionEnd", "session_id": SID, "reason": "prompt_input_exit"}
    assert run_hook(tmux_env, end) is None
    assert sorted(p.name for p in tmux_env["state"].iterdir()) == []


def test_hook_respects_a_cancel_for_the_same_version_only(tmux_env):
    (tmux_env["state"] / f"declined-{SID}").write_text(NEW)
    assert run_hook(tmux_env, IDLE) is None
    (tmux_env["state"] / f"declined-{SID}").write_text("2.1.250")
    assert run_hook(tmux_env, IDLE) is not None


def test_hook_frees_the_slot_when_the_launcher_fails(tmux_env):
    stub(tmux_env["bin"] / "tmux", 'case "$1" in display-message) echo 4242 ;; *) exit 1 ;; esac')
    assert run_hook(tmux_env, IDLE) is None
    assert not (tmux_env["state"] / f"plan-{SID}.json").exists()
    assert "launcher tmux failed: 1" in hook_log(tmux_env)


def test_hook_reclaims_an_expired_slot(tmux_env, sr):
    plan = tmux_env["state"] / f"plan-{SID}.json"
    plan.write_text("{}")
    old = time.time() - sr.PLAN_TTL - 1
    os.utime(plan, (old, old))
    assert run_hook(tmux_env, IDLE) is not None


def test_hook_does_nothing_in_a_state_dir_it_does_not_own(tmux_env):
    tmux_env["state"].chmod(0o777)
    try:
        assert run_hook(tmux_env, IDLE) is None
        assert calls(tmux_env) == []
    finally:
        tmux_env["state"].chmod(0o700)


PARENT = {"CLAUDE_PID": "4242"}


def test_hook_notices_an_unsupported_terminal_once(env, live):
    put_session(env, live)
    first = run_hook(env, IDLE, PARENT)
    assert first is not None
    assert "supports tmux and Windows Terminal" in first["systemMessage"]
    assert run_hook(env, IDLE, PARENT) is None


def test_hook_picks_windows_terminal_under_wsl(env, live):
    stub(env["bin"] / "wt.exe", 'echo "wt $*" >> "$STUB_LOG"')
    tab(env)
    put_session(env, live)
    out = run_hook(env, IDLE, WSL)
    assert out is not None
    assert "a new tab" in out["systemMessage"]
    (call,) = calls(env)
    assert call.startswith("wt -w 0 new-tab --title claude restart: probe wsl.exe -d Ubuntu")
    assert plan_of(env)["closeShell"] == {"pid": 300, "start": "55"}


def test_hook_logs_why_a_stale_session_waits_once_per_reason(env, sr, live):
    """A restart that never comes is read in the log, not guessed at."""
    put_session(env, live)
    sr.record_turn({**QUIET_TURN, "background_tasks": [{"status": "running"}]}, SID, 4242)
    assert run_hook(env, IDLE, PARENT) is None
    assert run_hook(env, IDLE, PARENT) is None
    assert hook_log(env).count("held: background tasks or subagents running: 1") == 1
    sr.record_turn({**QUIET_TURN, "session_crons": [{}]}, SID, 4242)
    assert run_hook(env, IDLE, PARENT) is None
    assert "held: session crons: 1" in hook_log(env)
    assert calls(env) == []


def test_a_hold_that_lifts_and_returns_is_logged_again(tmux_env, sr):
    """Declining at the countdown lifts nothing, but a quiet turn does: the next hold is news."""
    busy = {**QUIET_TURN, "background_tasks": [{"status": "running"}]}
    sr.record_turn(busy, SID, 4242)
    assert run_hook(tmux_env, IDLE) is None
    sr.record_turn(QUIET_TURN, SID, 4242)
    (tmux_env["state"] / f"declined-{SID}").write_text(NEW)  # quiet, but declined: no launch
    assert run_hook(tmux_env, IDLE) is None
    sr.record_turn(busy, SID, 4242)
    assert run_hook(tmux_env, IDLE) is None
    assert hook_log(tmux_env).count("held: background tasks or subagents running: 1") == 2


def test_an_unreadable_hold_record_is_replaced(env, sr, live):
    put_session(env, live)
    (env["state"] / f"held-{SID}").write_bytes(b"\xff\xfe")
    sr.record_turn({**QUIET_TURN, "background_tasks": [{"status": "running"}]}, SID, 4242)
    assert run_hook(env, IDLE, PARENT) is None
    assert "held: background tasks" in hook_log(env)
    assert "hook error" not in hook_log(env)


def test_hook_logs_nothing_for_a_held_session_with_no_update_waiting(env, sr, live):
    put_session(env, {**live, "version": NEW})
    sr.record_turn({**QUIET_TURN, "background_tasks": [{"status": "running"}]}, SID, 4242)
    assert run_hook(env, IDLE, PARENT) is None
    assert hook_log(env) == ""


UNREAD = ("no field", "no file", "dangling link", "folder", "pipe", "locked", "bad name")
# What a file named after the session can hold and still not be its conversation.
HOLLOW = {
    "empty": "",
    "one byte": "x",
    "cut line": chained(user_line() + reply_line())[0][:-9],
    "NULs": "\0" * 4096,
    "metadata only": f'{{"type": "last-prompt", "promptId": "{PROMPT}", "lastPrompt": "user"}}\n',
    "not an object": '["assistant"]\n["user"]\n',
    "an older conversation": user_line("older") + reply_line("Older."),
    "the prompt alone": user_line(),
    "the reply alone": reply_line(),
    "tool results and the reply": user_line(content=[{"type": "tool_result"}]) + reply_line(),
}
GONE = "a turn is not in transcript "
UNSAVED = {
    **dict.fromkeys((*UNREAD, *HOLLOW), GONE),
    "another session's": "is not named after this session",
}
AS_ROOT = os.geteuid() == 0


def unsaved(env, how: str) -> str:
    """A `transcript_path` without the last turn of this session behind it."""
    path = env["tmp"] / "other" / f"{SID}.jsonl"
    path.parent.mkdir()
    if how == "no field":
        return str(None)
    if how == "bad name":
        return f"a\0b/{SID}.jsonl"
    if how == "another session's":
        path = path.with_name(f"{OTHER}.jsonl")
    if how == "dangling link":
        path.symlink_to(env["tmp"] / "gone.jsonl")
    elif how == "folder":
        path.mkdir()
    elif how == "pipe":
        os.mkfifo(path)
    elif how != "no file":
        path.write_text(HOLLOW.get(how, chained(user_line() + reply_line())[0]))
    if how == "locked":
        path.chmod(0)
    return str(path)


@pytest.mark.parametrize("how", UNSAVED)
def test_a_turn_that_is_not_in_the_transcript_holds_the_session(tmux_env, how):
    """`--resume` would not bring it back."""
    if how == "locked" and AS_ROOT:
        pytest.skip("root may read anything")
    path = unsaved(tmux_env, how)
    write_seen(tmux_env, tmux_env["sr"], 4242, "777", path)
    assert run_hook(tmux_env, {**IDLE, "transcript_path": path}) is None
    assert run_hook(tmux_env, {**IDLE, "transcript_path": path}) is None
    assert calls(tmux_env) == []
    assert not (tmux_env["state"] / f"plan-{SID}.json").exists()
    assert hook_log(tmux_env).count(f"{SID} held: ") == 1
    assert UNSAVED[how] in hook_log(tmux_env)
    assert "hook error" not in hook_log(tmux_env)


def test_a_link_to_a_saved_transcript_is_followed(tmux_env, old_claude):
    """Claude Code opens the path it names, so a link there leads it to the same file."""
    link = tmux_env["tmp"] / "links" / f"{SID}.jsonl"
    link.parent.mkdir()
    link.symlink_to(os.path.realpath(tmux_env["transcript"]))
    write_seen(tmux_env, tmux_env["sr"], 4242, "777", str(link))
    assert run_hook(tmux_env, {**IDLE, "transcript_path": str(link)}) is not None
    put_real_session(tmux_env, old_claude, transcript=str(link))
    proc = run_handoff(tmux_env, write_plan(tmux_env, old_claude.pid))
    assert proc.returncode == 0, proc.stdout
    assert old_claude.wait(timeout=5) == -signal.SIGTERM


class Talk:
    """A Claude Code process as the hook meets it: its events, and what it saves of each turn.

    Each character of a script is one step:
      s  a turn, saved                      -  a turn, not saved
      p  a turn of which only the prompt is saved     r  only the reply and tool results
      i  a turn that Esc ends, saved        x  one that Esc ends, not saved
      e  a turn that Esc or an API error ends, saved but for its last messages
      m  a turn, saved but for a message in the middle
      n  a turn started by Claude Code that runs no UserPromptSubmit hook, saved
      q  a turn with a message sent while Claude works, saved
      l  a turn whose reply is saved after its Stop hook, and L  after the next event's hook
      C  /clear     R  /resume of another conversation     B  /branch
      K  /compact
      k  one whose logical parent is not in the file, as in 57 of 295 real ones: only the last
         message it kept is
      Z  one that names no kept message, and z  one that names nothing
      W  a turn that is compacted (k) in the middle, and w  one that lost a message before that
    """

    def __init__(self, env, source: str | None = "startup", pid: int = 4242, sid: str = SID):
        self.env, self.pid, self.sid, self.n, self.late = env, pid, sid, 0, ""
        self.last: str | None = None  # the newest message, saved or not
        (env["state"] / f"turn-{sid}.json").unlink(missing_ok=True)
        for path in env["state"].glob(f"saved-{pid}-*.json"):
            path.unlink()
        self.path = env["tmp"] / "projects" / f"{sid}.jsonl"
        self.path.parent.mkdir(exist_ok=True)
        self.path.write_text("")
        self.say(OLDER)  # a conversation that is resumed
        if source:
            self.fire("SessionStart", source=source)

    def fire(self, name: str, **fields) -> dict | None:
        event = {"hook_event_name": name, "session_id": self.sid, **fields}
        event["transcript_path"] = str(self.path)
        extra = {"CLAUDE_PID": str(self.pid), "PHYLAX_RESTART_LAG": self.env.get("lag", "0")}
        out = run_hook(self.env, event, extra)
        self.write(self.late)
        self.late = ""
        return out

    def write(self, text: str) -> None:
        with self.path.open("a") as f:
            f.write(text)

    def say(self, text: str, saved: bool = True) -> str:
        text, self.last = chained(text, self.last)
        self.write(text if saved else "")
        return text

    def move(self, sid: str, source: str) -> None:
        self.fire("SessionEnd", reason={"clear": "clear"}.get(source, "resume"))
        old = json.loads((self.env["sessions"] / f"{self.pid}.json").read_text())
        put_session(self.env, {**old, "sessionId": sid})
        saved = self.path.read_text() if source == "fork" else ""
        self.sid, self.path = sid, self.path.with_name(f"{sid}.jsonl")
        self.path.write_text(saved)
        self.last = self.last if saved else None
        self.say(OLDER if source == "resume" else "")
        self.fire("SessionStart", source=source)

    def compact(self, step: str) -> None:
        self.fire("SessionStart", source="compact")
        cut = {"type": "system", "subtype": "compact_boundary", "parentUuid": None}
        if step != "z":
            cut["logicalParentUuid"] = self.last if step == "K" else "unsaved"
        if step in "Kk":
            cut["compactMetadata"] = {"preservedSegment": {"tailUuid": self.last}}
        self.say(json.dumps(cut) + "\n" + user_line(f"compact-{self.n}", "summary"))

    def play(self, script: str) -> Talk:
        for step in script:
            self.n += 1
            if step in "KkZz":
                self.compact(step)
            elif step in "CRB":
                source = {"C": "clear", "R": "resume", "B": "fork"}[step]
                self.move(f"{self.n:08d}-2222-3333-4444-555555555555", source)
            else:
                self.turn(step)
        return self

    def turn(self, step: str) -> None:
        # Every reply reads the same, as "Done." does, so an earlier one must not count.
        prompt = f"prompt-{self.n}"
        tools = user_line(prompt, [{"type": "tool_result", "content": "x"}])
        if step != "n":
            self.fire("UserPromptSubmit", prompt_id=prompt, prompt="hi")
        self.say(user_line(prompt), step in "spinqlLemwW")
        if step == "q":
            self.fire("UserPromptSubmit", prompt_id=prompt, prompt="and this")
        self.say(tools, step in "srinqlLW")
        if step in "wW":
            self.say(reply_line("Working."))
            self.compact("k")
        if step in "ixe":
            return
        reply = self.say(reply_line(), step in "srnqmwW")
        self.late = reply if step == "l" else ""
        self.fire("Stop", **{**QUIET_TURN, "session_id": self.sid, "prompt_id": prompt})
        self.late = reply if step == "L" else ""

    def idle(self) -> str:
        """What the hook does when the session goes idle."""
        out = self.fire("Notification", notification_type="idle_prompt")
        return "moves" if out and "moving this session" in out["systemMessage"] else "held"


@pytest.mark.parametrize(
    ("script", "end"),
    [
        *((script, "moves") for script in ("s", "sss", "is", "ns", "sn", "q", "sqs", "sKs")),
        *((script, "moves") for script in ("Cs", "sCs", "sRs", "sBs", "l", "ls", "Ls", "sLs")),
        *((script, "held") for script in ("L", "L-", "L-s", "LL")),
        *((script, "moves") for script in ("ks", "sks", "sK", "sk", "W", "WW", "iW", "iis")),
        *((script, "held") for script in ("w", "sw", "ws", "eW", "mk", "sz", "szs", "sZ", "sZs")),
        *((script, "held") for script in ("m", "sm", "ms", "mss", "es", "ses", "ess", "mCs")),
        *((script, "held") for script in ("-", "s-", "-s", "s-s", "s-sss", "xs", "sxs")),
        *((script, "held") for script in ("p", "ps", "r", "rs", "sps", "srs", "s-Ks")),
        *((script, "held") for script in ("-Cs", "s-Cs", "-Rs", "s-Bs", "sC", "C", "")),
    ],
)
def test_only_a_session_whose_every_turn_was_saved_moves(tmux_env, script, end):
    """Whatever kept one from being saved: a setting changed in the middle, an outer session that
    does not save, a full disk."""
    if set(script) & set("lL"):  # late, but within the time Claude Code may take
        tmux_env["lag"] = "60"
    talk = Talk(tmux_env, source="resume").play(script)
    assert talk.idle() == end
    assert (len(calls(tmux_env)), "hook error" in hook_log(tmux_env)) == (end == "moves", False)
    if set(script) & set("-xpremwZz"):
        assert re.search("held: (a turn |.* last turn, whole)", hook_log(tmux_env))


@pytest.mark.parametrize(
    ("source", "script", "end"),
    [
        ("startup", "s", "moves"),
        ("resume", "s", "moves"),
        ("clear", "s", "moves"),
        ("fork", "s", "held"),
        ("compact", "s", "held"),
        (None, "ss", "held"),
        (None, "sCs", "held"),
        (None, "Cs", "moves"),  # /clear left nothing in it but this turn
    ],
)
def test_a_process_not_followed_from_its_start_is_held(tmux_env, source, script, end):
    """The hook came in the middle, as after /reload-plugins, and turns before it may be unsaved.
    What /clear leaves is not known either once a turn was met unprepared."""
    talk = Talk(tmux_env, source=source).play(script)
    assert talk.idle() == end
    assert ("held: phylax has no full record" in hook_log(tmux_env)) == (end == "held")


def test_a_late_reply_says_nothing_about_another_transcript(tmux_env):
    """Its place in the old conversation's long file is past the end of the new one."""
    tmux_env["lag"] = "60"
    talk = Talk(tmux_env)
    talk.say(user_line("long", "x" * 9000))
    talk.turn("p")
    old = talk.path
    talk.play("C").fire("UserPromptSubmit", prompt_id="new")
    with old.open("a") as f:
        f.write(reply_line())
    talk.late = talk.say(user_line("new") + reply_line(), saved=False)
    talk.fire("Stop", **{**QUIET_TURN, "session_id": talk.sid, "prompt_id": "new"})
    assert talk.idle() == "moves"


@pytest.mark.parametrize(("lag", "lost"), [("0", True), ("60", False)])
def test_a_turn_that_never_comes_is_given_up(tmux_env, lag, lost):
    """Not while Claude Code may still write it."""
    tmux_env["lag"] = lag
    Talk(tmux_env).play("-").fire("UserPromptSubmit", prompt_id="next")
    seen = json.loads(seen_path(tmux_env, 4242, "777").read_text())
    assert ("never reached" in (seen["lost"] or "")) == lost


@pytest.mark.parametrize("separators", [(",", ":"), (", ", ": ")])
def test_a_missing_message_costs_one_read(sr, tmp_path, monkeypatch, separators):
    """The search for it goes to the start of a file that can be hundreds of MB."""
    path, reads = tmp_path / "t.jsonl", []
    lines = [
        json.loads(x) for x in chained(user_line("a") + reply_line("A."), "gone")[0].splitlines()
    ]
    path.write_text("".join(json.dumps(x, separators=separators) + "\n" for x in lines))

    class Counted(mmap.mmap):
        def rfind(self, what, start=0, end=0, /):
            reads.append(end) if b"gone" in what else None
            return super().rfind(what, start, end)

    monkeypatch.setattr(mmap, "mmap", Counted)
    size = path.stat().st_size
    assert not sr.unbroken(sr.looked(str(path), 0), size, size)
    assert len(reads) == 1


def test_a_gap_is_not_forgotten(tmux_env):
    """However much is saved after it."""
    talk = Talk(tmux_env).play("em")
    for _ in range(2):
        talk.write('{"type": "mode"}\n' * (5 << 16))
        talk.play("s")
    assert talk.idle() == "held"
    assert "held: a turn is only in part in transcript" in hook_log(tmux_env)


@pytest.mark.parametrize("how", ["removed", "emptied", "put back older"])
@pytest.mark.parametrize("script", ["", "s"])
def test_a_transcript_replaced_in_the_middle_of_a_turn_is_noticed(tmux_env, how, script):
    """It can be longer than before when the turn ends. ext4 gives a new file the old inode."""
    talk = Talk(tmux_env).play("s")
    old = talk.path.read_text()
    talk.play(script).fire("UserPromptSubmit", prompt_id="p")
    talk.say(user_line("p"))
    talk.fire("UserPromptSubmit", prompt_id="p")  # a message sent while Claude works
    if how == "removed":
        talk.path.unlink()
    else:
        talk.path.write_text(old if how == "put back older" else "")
    talk.say(reply_line("a") + reply_line("x" * 9000) + reply_line())
    talk.fire("Stop", **{**QUIET_TURN, "prompt_id": "p"})
    assert talk.idle() == "held"
    assert talk.play("s").idle() == "held"


def test_what_was_checked_or_loaded_before_is_not_read_again(tmux_env):
    """A gap that was there when this process resumed the conversation costs nothing now, and a
    look at a transcript of hundreds of MB goes back one turn."""
    talk = Talk(tmux_env, source=None)
    talk.say(user_line("lost"), saved=False)
    talk.say(reply_line())
    talk.fire("SessionStart", source="resume")
    talk.play("s")
    first = talk.path.stat().st_size
    talk.write('{"type": "mode"}\n' * 999)
    talk.play("ss")
    text = talk.path.read_text()
    talk.path.write_text(text[: first - 999].replace("uuid", "gone") + text[first - 999 :])
    assert talk.play("s").idle() == "moves"


def test_a_turn_without_an_id_is_held(tmux_env):
    """Claude Code before 2.1.196 names no prompt."""
    talk = Talk(tmux_env)
    talk.fire("UserPromptSubmit", prompt_id=None)
    talk.fire("Stop", **{**QUIET_TURN, "prompt_id": None})
    assert talk.idle() == "held"
    assert "no prompt_id" in hook_log(tmux_env)


@pytest.mark.parametrize("reply", [None, "", " \n"])
def test_a_turn_with_no_reply_text_is_held(tmux_env, reply):
    """Nothing shows that its end was saved."""
    talk = Talk(tmux_env)
    talk.fire("UserPromptSubmit", prompt_id="p")
    talk.write(user_line("p") + reply_line("") + reply_line(" "))
    talk.fire("Stop", **{**QUIET_TURN, "prompt_id": "p", "last_assistant_message": reply})
    assert talk.idle() == "held"


@pytest.mark.parametrize("folders", ["one", "two"])
def test_sessions_side_by_side_are_judged_apart(tmux_env, live, folders):
    """In one project folder, or in a config folder each."""
    write_stat(tmux_env["proc"], 4250, "claude", 4000, "99")
    second = {**tmux_env}
    if folders == "two":
        second["sessions"] = tmux_env["tmp"] / "sessions-2"
        second["sessions"].mkdir()
        second["env"] = {**tmux_env["env"], "PHYLAX_RESTART_SESSIONS": str(second["sessions"])}
    put_session(second, {**live, "pid": 4250, "procStart": "99", "sessionId": OTHER})
    one, two = Talk(tmux_env), Talk(second, pid=4250, sid=OTHER)
    one.play("s")
    two.play("-")
    one.play("s")
    assert (two.idle(), one.idle()) == ("held", "moves")


@pytest.mark.parametrize("known_by", ["its session file", "the hook"])
def test_a_conversation_open_in_two_processes_is_held(tmux_env, live, sr, monkeypatch, known_by):
    """`--continue` twice: one file, and the resume follows whichever of them wrote last. The other
    can write between the last look and the signal. With another config folder that links to the
    same transcripts, only the hook knows of it."""
    write_stat(tmux_env["proc"], 4250, "claude", 4000, "99")
    if known_by == "the hook":
        Talk(tmux_env, pid=4250)
    else:
        put_session(tmux_env, {**live, "pid": 4250, "procStart": "99", "kind": "print"})
    talk = Talk(tmux_env).play("s")
    assert talk.idle() == "held"
    assert "held: its conversation is open in process 4250 too" in hook_log(tmux_env)
    plan = {"sessions": str(tmux_env["sessions"]), "pid": 4242, "procStart": "777"}
    monkeypatch.setattr(sr, "SESSIONS", tmux_env["home"])  # the window has its own environment
    assert "4250" in sr.last_look({**plan, "sessionId": SID})
    write_stat(tmux_env["proc"], 4250, "claude", 4000, "100")  # it ended, and the pid is reused
    assert talk.idle() == "moves"


@pytest.mark.parametrize("name", ["4250.json", "saved-4250-99.json"])
@pytest.mark.parametrize(
    ("text", "why"),
    [
        ("{", "cannot tell whether process 4250 has"),
        ("{}", "cannot tell whether process 4250 has"),
        (f'{{"sessionId": "{SID}"}}', "its conversation is open in process 4250 too"),
        (
            f'{{"sessionId": "{SID}", "procStart": null}}',
            "its conversation is open in process 4250",
        ),
        ('{"sessionId": "another"}', None),
    ],
)
def test_a_process_that_may_have_the_conversation_holds_it(tmux_env, sr, live, name, text, why):
    """A file that cannot be read, or that names no start time, as 11 of 52 real ones, says
    nothing while its process runs."""
    talk = Talk(tmux_env).play("s")
    folder = tmux_env["state"] if "saved" in name else tmux_env["sessions"]
    (folder / name).write_text(text)
    assert sr.open_elsewhere(live, tmux_env["sessions"]) is None  # there is no such process
    write_stat(tmux_env["proc"], 4250, "claude", 4000, "99")
    assert why is None or why in sr.open_elsewhere(live, tmux_env["sessions"])
    assert talk.idle() == ("held" if why else "moves")


def test_a_damaged_record_of_a_reused_pid_holds_nothing(tmux_env):
    write_stat(tmux_env["proc"], 4250, "claude", 4000, "100")
    (tmux_env["state"] / "saved-4250-99.json").write_text("{")
    assert Talk(tmux_env).play("s").idle() == "moves"


def test_a_process_that_left_the_conversation_does_not_hold_it(tmux_env, live):
    write_stat(tmux_env["proc"], 4250, "claude", 4000, "99")
    put_session(tmux_env, {**live, "pid": 4250, "procStart": "99"})
    Talk(tmux_env, pid=4250).play("C")
    assert Talk(tmux_env).play("s").idle() == "moves"


COMMAND = user_line("command", "<command-name>/model</command-name>")


@pytest.mark.parametrize(
    ("line", "own", "end"),
    [
        (COMMAND, True, "moves"),
        (COMMAND, False, "held"),
        (user_line("theirs"), False, "held"),
        (reply_line("theirs"), False, "held"),
        (user_line("theirs").replace("{", '{"parentUuid": null, ', 1), False, "held"),
        (user_line("theirs").replace("{", '{"isSidechain": true, ', 1), False, "moves"),
        ('{"type": "system"}\n', False, "moves"),
    ],
)
def test_the_newest_message_must_follow_this_sessions_last_turn(tmux_env, line, own, end):
    """The resume goes up from the newest one. A second process, gone by now, left a turn that Esc
    ended, or a local command, which no hook tells of. A subagent's message does not count."""
    talk = Talk(tmux_env)
    before = talk.last
    talk.play("ss")
    talk.write(chained(line, talk.last if own else before)[0])
    assert talk.idle() == end
    assert ("does not end with this session's last turn" in hook_log(tmux_env)) == (end == "held")


def test_a_turn_from_an_older_message_is_still_the_newest(tmux_env):
    """As after a rewind, or after another process wrote to the file and went."""
    talk = Talk(tmux_env).play("s")
    before = talk.last
    talk.play("s").write('{"type": "mode"}\n' * (5 << 16))
    talk.last = before
    assert talk.play("s").idle() == "moves"


@pytest.mark.parametrize("size", [0, 1 << 20, 9 << 20])
def test_a_turn_is_found_wherever_the_file_has_grown_to(tmux_env, sr, size):
    """Its place is kept, so a transcript of hundreds of MB costs no more to look at."""
    filler = '{"type": "mode"}\n' * (size // 17 + 1)
    talk = Talk(tmux_env)
    talk.write(filler)
    talk.fire("UserPromptSubmit", prompt_id="p")
    talk.say(user_line("p") + filler + reply_line())
    talk.fire("Stop", **{**QUIET_TURN, "prompt_id": "p"})
    talk.write(filler)
    assert talk.idle() == "moves"


def test_one_look_reads_a_bounded_part(sr, tmp_path):
    path = tmp_path / "t.jsonl"
    line = '{"type": "mode"}\n'
    for before, seen in ((sr.WINDOW - 99, True), (sr.WINDOW + 99, False)):
        path.write_text(line * (before // len(line)) + user_line())
        mark = {"path": str(path), "at": 0, "prompt": PROMPT, "reply": None}
        assert bool(sr.in_transcript(mark)) == seen
    # A prompt with images is one line, and can be longer than that.
    path.write_text(user_line(content="x" * (sr.WINDOW + 99)))
    assert sr.in_transcript(mark)


def test_only_the_turn_itself_is_found(sr, tmp_path):
    """Another process can write to the same file, and a line can be cut or still growing."""
    path = tmp_path / "t.jsonl"
    path.write_text(user_line()[9:] + reply_line()[:-9] + "\n" + user_line("b") + reply_line("B."))
    for prompt, text, there in (("b", "B.", True), (PROMPT, SAID, False)):
        mark = {"path": str(path), "at": 0, "prompt": None, "reply": None}
        assert bool(sr.in_transcript({**mark, "prompt": prompt})) == there
        assert bool(sr.in_transcript({**mark, "reply": sr.digest(text)})) == there


def test_a_record_with_no_turn_holds_the_session(sr, env, live):
    seen_path(env, 4242, "777").write_text('{"lost": null, "marks": []}')
    assert sr.saved_blocker(live, env["sessions"]) == "no turn seen"


@pytest.mark.parametrize("step", ["s", "-"])
def test_a_turn_during_a_slow_look_holds_the_session(tmux_env, sr, monkeypatch, step):
    """A whole turn can run while a hung disk is read, and the session is idle again after it."""
    talk = Talk(tmux_env).play("s")
    plan = {"sessions": str(tmux_env["sessions"]), "pid": 4242, "procStart": "777"}
    assert sr.last_look({**plan, "sessionId": SID}) is None
    look = sr.unbroken
    monkeypatch.setattr(sr, "unbroken", lambda *a: [look(*a), talk.play(step)][0])
    assert sr.last_look({**plan, "sessionId": SID}) == "a turn began meanwhile"


def test_the_last_look_reads_the_session_after_the_transcript(sr, env, live, monkeypatch):
    """Reading the transcript takes longest, and the user can type meanwhile."""
    put_session(env, live)
    plan = {"sessions": str(env["sessions"]), "pid": 4242, "procStart": "777", "sessionId": SID}
    assert sr.last_look(plan) is None
    monkeypatch.setattr(
        sr, "saved_blocker", lambda *_: put_session(env, {**live, "status": "busy"})
    )
    assert sr.last_look(plan) == "status is 'busy', not idle"


def test_a_transcript_that_moves_with_the_session_is_followed(tmux_env):
    """The next event names its new place."""
    talk = Talk(tmux_env).play("s")
    moved = talk.path.parent / "elsewhere" / talk.path.name
    moved.parent.mkdir()
    talk.path = talk.path.rename(moved)
    assert talk.play("s").idle() == "moves"


def test_a_record_that_cannot_be_kept_vouches_for_nothing(sr, env, live, monkeypatch):
    path = seen_path(env, 4242, "777")
    assert path.exists() and sr.watch_blocker(live) is None
    monkeypatch.setattr(sr, "watched", lambda *_: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        sr.watch(QUIET_TURN, "Stop", 4242)
    assert not path.exists() and "no full record" in sr.watch_blocker(live)
    monkeypatch.undo()
    for cut_off in ('{"pid": 42', "{}"):
        path.write_text(cut_off)
        assert sr.watched(QUIET_TURN, "Stop", sr.read_json(path)) == {"lost": sr.UNSEEN}
        assert "no full record" in sr.saved_blocker(live, env["sessions"])


def test_a_hook_killed_at_any_point_holds_the_session(sr, env, live, monkeypatch):
    """Claude Code kills a hook at its time limit, as when the disk hangs. It runs no handler."""
    path, there = seen_path(env, 4242, "777"), []
    assert sr.saved_blocker(live, env["sessions"]) is None
    look = sr.in_transcript
    monkeypatch.setattr(sr, "in_transcript", lambda m: there.append(path.exists()) or look(m))
    sr.watch(QUIET_TURN, "Stop", 4242)
    assert there == [False] * len(there) != []
    assert path.exists()


def loaded(argv: list[str], env: dict, text: str = "") -> set[str]:
    """The modules that python3 loads for ARGV."""
    argv = [HOOK_PYTHON, "-X", "importtime", *argv]
    proc = subprocess.run(argv, input=text, capture_output=True, text=True, env=env, check=True)
    return {line.rpartition("|")[2].strip() for line in proc.stderr.splitlines()}


def test_a_prompt_loads_only_what_it_needs(tmux_env):
    """It waits for this hook. python3 compiles the script that it runs on every start, about 14
    ms for all of stale_restart.py, but keeps the bytecode of a module."""
    assert ENTRY.stat().st_size < 2000
    talk = Talk(tmux_env).play("s")
    event = {"hook_event_name": "UserPromptSubmit", "session_id": SID, "prompt_id": "next"}
    text = json.dumps({**event, "transcript_path": str(talk.path)})
    needed = loaded(["-c", "import hashlib, json, mmap, pathlib, re, signal"], tmux_env["env"])
    extra = loaded([str(ENTRY)], tmux_env["env"], text) - needed
    assert extra & {"stale_restart", "subprocess", "shutil", "shlex", "typing"} == {"stale_restart"}
    seen = json.loads(seen_path(tmux_env, 4242, "777").read_text())
    assert (seen["lost"], seen["prompt"]) == (None, "next")


def test_every_event_runs_the_entry():
    commands = re.findall(r"hooks/(\w*restart\w*\.py)", HOOKS_JSON.read_text())
    assert commands == [ENTRY.name] * 5


def test_two_hooks_at_once_never_drop_a_turn(sr, env, live, monkeypatch):
    """The one that finds no record leaves the session held, whichever ends last."""
    path, look = seen_path(env, 4242, "777"), sr.watched

    def beside(*args):
        monkeypatch.setattr(sr, "watched", look)
        sr.watch({**QUIET_TURN, "prompt_id": "other"}, "UserPromptSubmit", 4242)
        return look(*args)

    monkeypatch.setattr(sr, "watched", beside)
    sr.watch(QUIET_TURN, "Stop", 4242)
    assert path.exists() and "no full record" in sr.saved_blocker(live, env["sessions"])


def test_a_reply_is_kept_as_a_digest_only(tmux_env):
    """The user may have switched saving off on purpose."""
    Talk(tmux_env).play("s")
    kept = "".join(p.read_text() for p in tmux_env["state"].iterdir())
    assert '"reply": "' in kept and SAID not in kept


def test_a_held_session_of_unknown_version_is_logged(tmux_env, live):
    put_session(tmux_env, {**live, "version": None})
    assert Talk(tmux_env).play("-").idle() == "held"
    assert "held: a turn " in hook_log(tmux_env)


@pytest.mark.parametrize("folder", ["home", "."])
def test_a_relative_config_folder_holds_the_session_and_says_so(tmux_env, monkeypatch, folder):
    """Such a folder is another one as soon as the session changes directory, and the session
    file is then not found. The log says why from either folder."""
    env = tmux_env["env"]
    del env["PHYLAX_RESTART_SESSIONS"]
    monkeypatch.chdir(tmux_env["tmp"] / folder)
    for _ in range(2):
        assert run_hook(tmux_env, IDLE, {"CLAUDE_CONFIG_DIR": "."}) is None
    assert calls(tmux_env) == []
    assert hook_log(tmux_env).count("held: CLAUDE_CONFIG_DIR is a relative path") == 1
    assert run_hook(tmux_env, IDLE, {"CLAUDE_CONFIG_DIR": str(tmux_env["tmp"])}) is not None


def test_hook_skips_a_cwd_wt_cannot_pass(env, live):
    stub(env["bin"] / "wt.exe", 'echo "wt $*" >> "$STUB_LOG"')
    tab(env)
    put_session(env, {**live, "cwd": "/home/u/a;b"})
    assert run_hook(env, IDLE, WSL) is None
    assert calls(env) == []
    assert not (env["state"] / f"plan-{SID}.json").exists()
    assert "holds ';'" in hook_log(env)


@pytest.mark.parametrize(
    "payload",
    [
        "",
        "[]",
        "not json",
        '{"session_id": 5, "notification_type": "idle_prompt"}',
        '{"session_id": "../x", "notification_type": "idle_prompt"}',
        '{"session_id": "../x", "hook_event_name": "Stop"}',
    ],
)
def test_hook_tolerates_bad_input(env, payload):
    proc = subprocess.run(
        [HOOK_PYTHON, str(ENTRY)], input=payload, capture_output=True, text=True, env=env["env"]
    )
    assert (proc.returncode, proc.stdout, proc.stderr) == (0, "", "")
    assert sorted(p.name for p in env["state"].iterdir()) == []


# --- hooks.json and the manifest -----------------------------------------------


def test_hooks_json_wires_the_option_to_its_events():
    config = json.loads(HOOKS_JSON.read_text())
    assert config["hooks"]["Notification"][0]["matcher"] == "idle_prompt"
    for event in EVENTS:
        (handler,) = [h for h in hook_handlers("phylax", event) if ENTRY.name in h["command"]]
        assert f"$CLAUDE_PLUGIN_OPTION_{OPTION.upper()}" in handler["command"]
        assert '"${CLAUDE_PLUGIN_ROOT}/hooks/restart_hook.py"' in handler["command"]


def test_hooks_json_skips_python_when_off(tmp_path):
    empty = tmp_path / "bin"
    empty.mkdir()
    for event in EVENTS:
        (handler,) = [h for h in hook_handlers("phylax", event) if ENTRY.name in h["command"]]
        shell = hook_shell("phylax", handler, python=None)
        proc = subprocess.run(
            ["/bin/sh", "-c", shell],
            input="{}",
            capture_output=True,
            text=True,
            env={"PATH": str(empty)},
        )
        assert (proc.returncode, proc.stdout, proc.stderr) == (0, "", "")


def test_manifest_option_defaults_off():
    spec = json.loads(MANIFEST.read_text())["userConfig"][OPTION]
    assert (spec["type"], spec["default"]) == ("boolean", False)


# --- the handoff ---------------------------------------------------------------


@pytest.fixture
def old_claude(env):
    """A real process standing in for the stale claude, with its real start time."""
    child = subprocess.Popen(["sleep", "60"])
    yield child
    if child.poll() is None:
        child.kill()
        child.wait()


@pytest.fixture
def job_shell():
    """A real shell with a background job, standing in for a shell that must not close."""
    shell = subprocess.Popen(["bash", "-c", "sleep 60 & wait"])
    time.sleep(0.3)
    yield shell
    # The job first: it would outlive the shell.
    for job in pathlib.Path(f"/proc/{shell.pid}/task/{shell.pid}/children").read_text().split():
        os.kill(int(job), signal.SIGKILL)
    shell.kill()
    shell.wait()


def write_plan(env, child_pid: int, **over) -> pathlib.Path:
    shell = stub(env["tmp"] / "shell", 'echo "shell $*" >> "$STUB_LOG"')
    plan = {
        "sessionId": SID,
        "pid": child_pid,
        "procStart": real_start(child_pid),
        "cwd": str(env["tmp"]),
        "name": "probe",
        "version": OLD,
        "installed": NEW,
        "claude": str(env["bin"] / "claude"),
        "config": None,
        "sessions": str(env["sessions"]),
        "flags": ["--model", "opus"],
        "launcher": "wt",
        "tmux": None,
        "respawn": None,
        "closeShell": None,
        "shell": str(shell),
    }
    plan.update(over)
    path = env["state"] / f"plan-{SID}.json"
    path.write_text(json.dumps(plan))
    return path


def wait_for_trap(pid: int, sig: int, field: str, timeout: float = 10) -> None:
    """Poll /proc/<pid>/status until `sig` is set in `field` (SigIgn or SigCgt): the trap is in."""
    bit = 1 << (sig - 1)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for line in pathlib.Path(f"/proc/{pid}/status").read_text().splitlines():
            if line.startswith(f"{field}:") and int(line.split()[1], 16) & bit:
                return
        time.sleep(0.01)
    raise AssertionError(f"pid {pid} never set {signal.Signals(sig).name} in {field}")


def run_handoff(env, plan: pathlib.Path, **extra) -> subprocess.CompletedProcess:
    return subprocess.run(
        [HOOK_PYTHON, str(SCRIPT), "handoff", str(plan)],
        capture_output=True,
        text=True,
        env={**env["env"], "PHYLAX_RESTART_PROC": "/proc", **extra},
        stdin=subprocess.DEVNULL,
        timeout=30,
    )


def put_real_session(env, child, transcript: str | None = None, **over) -> None:
    put_session(env, session(child.pid, real_start(child.pid), **over))
    write_turn(env, child.pid, tasks=0)
    write_seen(env, env["sr"], child.pid, real_start(child.pid), transcript or env["transcript"])


def write_turn(env, pid: int, tasks: int) -> None:
    turn = {"pid": pid, "start": real_start(pid), "tasks": tasks, "crons": 0}
    (env["state"] / f"turn-{SID}.json").write_text(json.dumps(turn))


def shell_of(proc: subprocess.Popen) -> dict:
    return {"pid": proc.pid, "start": real_start(proc.pid)}


def test_handoff_stops_the_old_process_and_resumes(env, old_claude):
    put_real_session(env, old_claude)
    plan = write_plan(env, old_claude.pid)
    proc = run_handoff(env, plan)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert old_claude.wait(timeout=5) == -signal.SIGTERM
    (call,) = calls(env)
    resume = f"{env['bin']}/claude --resume {SID} --model opus; "
    assert call.startswith(f"shell -lic env {SAVES} -u CLAUDE_CONFIG_DIR {resume}")
    assert not plan.exists()


def test_handoff_uses_the_plans_state_dir_not_its_own_env(env, old_claude, tmp_path):
    put_real_session(env, old_claude)
    other = tmp_path / "elsewhere"
    other.mkdir()
    proc = run_handoff(env, write_plan(env, old_claude.pid), XDG_RUNTIME_DIR=str(other))
    assert proc.returncode == 0, proc.stdout
    assert "stopped" in hook_log(env)


@pytest.mark.parametrize(
    ("session_over", "plan_over"),
    [
        ({"status": "busy"}, {}),
        ({"status": "shell"}, {}),
        ({"sessionId": "other"}, {}),
        ({}, {"version": NEW}),
        ({}, {"procStart": "1"}),
    ],
)
def test_handoff_rechecks_before_signalling(env, old_claude, session_over, plan_over):
    put_real_session(env, old_claude, **session_over)
    proc = run_handoff(env, write_plan(env, old_claude.pid, **plan_over))
    assert proc.returncode == 1
    assert "Not restarting" in proc.stdout
    assert old_claude.poll() is None
    assert calls(env) == []
    assert not (env["state"] / f"plan-{SID}.json").exists()


def test_handoff_rechecks_the_turn(env, old_claude):
    put_real_session(env, old_claude)
    write_turn(env, old_claude.pid, tasks=1)
    proc = run_handoff(env, write_plan(env, old_claude.pid))
    assert proc.returncode == 1
    assert old_claude.poll() is None


@pytest.mark.parametrize("how", UNSAVED)
def test_handoff_rechecks_the_transcript(env, old_claude, how):
    if how == "locked" and AS_ROOT:
        pytest.skip("root may read anything")
    put_real_session(env, old_claude, transcript=unsaved(env, how))
    proc = run_handoff(env, write_plan(env, old_claude.pid))
    assert (proc.returncode, proc.stderr) == (1, "")
    assert "Not restarting: " in proc.stdout and UNSAVED[how] in proc.stdout
    assert old_claude.poll() is None
    assert calls(env) == []
    assert "handoff refused: " in hook_log(env) and UNSAVED[how] in hook_log(env)
    assert not (env["state"] / f"declined-{SID}").exists()


def test_handoff_refuses_a_process_it_has_no_record_of(env, old_claude):
    """An older phylax wrote the plan, and this file runs it after a plugin update."""
    put_real_session(env, old_claude)
    seen_path(env, old_claude.pid, real_start(old_claude.pid)).unlink()
    proc = run_handoff(env, write_plan(env, old_claude.pid))
    assert (proc.returncode, proc.stderr) == (1, "")
    assert "Not restarting: phylax has no full record" in proc.stdout
    assert old_claude.poll() is None


def slow_step(env, step: str, change: str) -> dict:
    """What the plan needs for a STEP before the stop that takes so long that CHANGE happens."""
    if step == "claude --version":
        script = stub(env["tmp"] / "claude-npm", f"{change}\necho '{NEW} (Claude Code)'")
        return {"claude": str(script)}
    stub(
        env["bin"] / "tmux", f'echo "tmux $*" >> "$STUB_LOG"\ncase "$*" in *" on") {change} ;; esac'
    )
    return {"launcher": "tmux", "tmux": "w:@0.%9", "respawn": {"pane": "%9", "shell": None}}


@pytest.mark.parametrize("step", ["claude --version", "tmux"])
@pytest.mark.parametrize("what", ["busy", "prompt", "transcript"])
def test_what_changes_during_a_slow_step_still_stops_the_restart(env, old_claude, step, what):
    """The session is looked at last, after every step that can take seconds."""
    put_real_session(env, old_claude, tmux="w:@0.%9")
    path = env["sessions"] / f"{old_claude.pid}.json"
    turn = env["state"] / f"turn-{SID}.json"
    change, reason = {
        "busy": (f"sed -i s/idle/busy/ {path}", "status is 'busy'"),
        "prompt": (f"rm {turn}", "no completed turn recorded"),
        "transcript": (f"rm {env['transcript']}", GONE),
    }[what]
    proc = run_handoff(env, write_plan(env, old_claude.pid, **slow_step(env, step, change)))
    assert (proc.returncode, proc.stderr) == (1, "")
    assert "Not restarting: " in proc.stdout and reason in proc.stdout
    assert old_claude.poll() is None
    if step == "tmux":  # the pane is as it was
        assert calls(env)[-1] == "tmux set-option -p -u -t %9 remain-on-exit"
        assert len(calls(env)) == 2


def test_a_refused_handoff_leaves_no_close_marker(env, old_claude):
    """The marker is made before the last look, and would close the shell of a live session."""
    put_real_session(env, old_claude, status="busy")
    proc = run_handoff(env, write_plan(env, old_claude.pid, closeShell={"pid": 1, "start": "1"}))
    assert proc.returncode == 1 and "status is 'busy'" in proc.stdout
    assert not (env["state"] / "close-1").exists()


@pytest.mark.serial
def test_a_transcript_that_goes_during_the_countdown_keeps_the_session(env, old_claude):
    put_real_session(env, old_claude)
    proc = subprocess.Popen(
        [HOOK_PYTHON, "-u", str(SCRIPT), "handoff", str(write_plan(env, old_claude.pid))],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        text=True,
        env={**env["env"], "PHYLAX_RESTART_PROC": "/proc", "PHYLAX_RESTART_COUNTDOWN": "3"},
    )
    assert proc.stdout is not None
    # Its first line comes after the plan is read and before the countdown.
    assert proc.stdout.readline().startswith("phylax: moving")
    os.unlink(env["transcript"])
    out, _ = proc.communicate(timeout=20)
    assert proc.returncode == 1
    assert f"Not restarting: {GONE}" in out
    assert old_claude.poll() is None
    assert calls(env) == []


def test_handoff_refuses_a_shared_state_dir(env, old_claude):
    put_real_session(env, old_claude)
    plan = write_plan(env, old_claude.pid)
    env["state"].chmod(0o777)
    try:
        proc = run_handoff(env, plan)
    finally:
        env["state"].chmod(0o700)
    assert proc.returncode == 1
    assert "not a private state directory" in proc.stdout
    assert old_claude.poll() is None


def test_handoff_never_escalates_past_sigterm(env):
    child = subprocess.Popen(["bash", "-c", "trap '' TERM; exec sleep 60"])
    try:
        wait_for_trap(child.pid, signal.SIGTERM, "SigIgn")
        put_real_session(env, child)
        proc = run_handoff(env, write_plan(env, child.pid))
        assert proc.returncode == 1
        assert "has not exited" in proc.stdout
        assert f"--resume {SID}" in proc.stdout  # the command to run once it exits
        assert child.poll() is None
        assert calls(env) == []
    finally:
        child.kill()
        child.wait()


def test_handoff_closes_the_old_shell_that_ignores_the_marker(env, old_claude):
    shell = subprocess.Popen(["sleep", "60"])
    try:
        put_real_session(env, old_claude)
        proc = run_handoff(env, write_plan(env, old_claude.pid, closeShell=shell_of(shell)))
        assert proc.returncode == 0, proc.stdout
        assert shell.wait(timeout=5) == -signal.SIGHUP
        assert not (env["state"] / f"close-{shell.pid}").exists()
    finally:
        if shell.poll() is None:
            shell.kill()


def test_handoff_leaves_an_old_shell_that_gained_a_job(env, old_claude, job_shell):
    put_real_session(env, old_claude)
    proc = run_handoff(env, write_plan(env, old_claude.pid, closeShell=shell_of(job_shell)))
    assert proc.returncode == 0, proc.stdout
    assert job_shell.poll() is None
    assert "has a new child; left open" in hook_log(env)


def test_handoff_lets_a_snippet_shell_exit_on_its_own(env, old_claude):
    # Mirrors the PROMPT_COMMAND snippet: exit 0 once the marker for this pid appears.
    shell = subprocess.Popen(
        ["bash", "-c", f'while [ ! -e "{env["state"]}/close-$$" ]; do sleep 0.05; done; exit 0']
    )
    try:
        put_real_session(env, old_claude)
        proc = run_handoff(env, write_plan(env, old_claude.pid, closeShell=shell_of(shell)))
        assert proc.returncode == 0, proc.stdout
        assert shell.wait(timeout=5) == 0
    finally:
        if shell.poll() is None:
            shell.kill()


def test_handoff_respawns_a_pane_the_session_started(env, old_claude):
    stub(env["bin"] / "tmux", 'echo "tmux $*" >> "$STUB_LOG"')
    put_real_session(env, old_claude, tmux="w:@0.%9")
    respawn = {"pane": "%9", "shell": None}
    plan = write_plan(env, old_claude.pid, launcher="tmux", tmux="w:@0.%9", respawn=respawn)
    proc = run_handoff(env, plan)
    assert proc.returncode == 0, proc.stdout
    on, respawned, off = calls(env)
    assert on == "tmux set-option -p -t %9 remain-on-exit on"
    assert respawned.startswith(f"tmux respawn-pane -k -t %9 -c {env['tmp']} ")
    assert f"--resume {SID} --model opus" in respawned
    assert off == "tmux set-option -p -u -t %9 remain-on-exit"


def test_handoff_respawns_a_shell_pane_only_while_the_shell_is_empty(env, old_claude, job_shell):
    stub(env["bin"] / "tmux", 'echo "tmux $*" >> "$STUB_LOG"')
    put_real_session(env, old_claude, tmux="w:@0.%9")
    respawn = {"pane": "%9", "shell": shell_of(job_shell)}
    plan = write_plan(env, old_claude.pid, launcher="tmux", tmux="w:@0.%9", respawn=respawn)
    proc = run_handoff(env, plan)
    assert proc.returncode == 0, proc.stdout
    assert "resuming here instead" in proc.stdout
    # No respawn: the job in the pane's shell lives, and the resume runs in this window.
    assert not any("respawn-pane" in c for c in calls(env))
    assert any(c.startswith("shell -lic ") for c in calls(env))
    assert job_shell.poll() is None


# A fixed sleep waits for the hook's countdown, so it runs alone (#542).
@pytest.mark.serial
def test_handoff_cancel_is_remembered(env, old_claude):
    put_real_session(env, old_claude)
    plan = write_plan(env, old_claude.pid)
    master, slave = pty.openpty()
    try:
        proc = subprocess.Popen(
            [HOOK_PYTHON, str(SCRIPT), "handoff", str(plan)],
            stdin=slave,
            stdout=slave,
            stderr=slave,
            env={**env["env"], "PHYLAX_RESTART_PROC": "/proc", "PHYLAX_RESTART_COUNTDOWN": "20"},
        )
        time.sleep(1)
        os.write(master, b"x")
        time.sleep(0.5)
        # The slot is already free while the tab waits for Enter.
        assert not plan.exists()
        os.write(master, b"\n")
        assert proc.wait(timeout=10) == 1
    finally:
        os.close(master)
        os.close(slave)
    assert old_claude.poll() is None
    assert (env["state"] / f"declined-{SID}").read_text() == NEW
    assert calls(env) == []


def test_handoff_keeps_waiting_for_a_late_exit_and_resumes(env):
    # Slow SessionEnd hooks: the process exits well after TERM_WAIT.
    child = subprocess.Popen(
        ["bash", "-c", "trap 'kill $!; sleep 2; exit 0' TERM; sleep 60 & wait"]
    )
    try:
        wait_for_trap(child.pid, signal.SIGTERM, "SigCgt")
        put_real_session(env, child)
        plan = write_plan(env, child.pid)
        proc = run_handoff(env, plan, PHYLAX_RESTART_TERM_WAIT="1", PHYLAX_RESTART_LATE_WAIT="10")
        assert proc.returncode == 0, proc.stdout
        assert child.wait(timeout=5) == 0
        assert any(c.startswith("shell -lic ") for c in calls(env))
    finally:
        if child.poll() is None:
            child.kill()


def test_handoff_refuses_before_signalling_when_the_directory_is_gone(env, old_claude):
    put_real_session(env, old_claude)
    proc = run_handoff(env, write_plan(env, old_claude.pid, cwd=str(env["tmp"] / "gone")))
    assert proc.returncode == 1
    assert "no longer exists" in proc.stdout
    assert old_claude.poll() is None


# A fixed sleep waits for the hook's countdown, so it runs alone (#542).
@pytest.mark.serial
@pytest.mark.parametrize("sig", [signal.SIGHUP, signal.SIGINT])
def test_handoff_closing_or_interrupting_the_countdown_cancels(env, old_claude, sig):
    put_real_session(env, old_claude)
    plan = write_plan(env, old_claude.pid)
    proc = subprocess.Popen(
        [HOOK_PYTHON, str(SCRIPT), "handoff", str(plan)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        text=True,
        env={**env["env"], "PHYLAX_RESTART_PROC": "/proc", "PHYLAX_RESTART_COUNTDOWN": "20"},
    )
    time.sleep(1)
    proc.send_signal(sig)
    assert proc.wait(timeout=10) == 1
    assert old_claude.poll() is None
    assert (env["state"] / f"declined-{SID}").read_text() == NEW
    assert not plan.exists()


def test_handoff_respawns_a_pane_whose_shell_held_only_the_session(env, old_claude):
    stub(env["bin"] / "tmux", 'echo "tmux $*" >> "$STUB_LOG"')
    shell = subprocess.Popen(["sleep", "60"])  # a shell with no other child
    try:
        put_real_session(env, old_claude, tmux="w:@0.%9")
        respawn = {"pane": "%9", "shell": shell_of(shell)}
        plan = write_plan(env, old_claude.pid, launcher="tmux", tmux="w:@0.%9", respawn=respawn)
        proc = run_handoff(env, plan)
        assert proc.returncode == 0, proc.stdout
        (respawned,) = calls(env)  # no remain-on-exit: the shell keeps the pane
        assert respawned.startswith("tmux respawn-pane -k -t %9 ")
    finally:
        shell.kill()
        shell.wait()


def test_docs_list_every_carried_flag(sr):
    docs = (ROOT / "docs" / "configuration.md").read_text()
    section = docs[docs.index("## Restart on update") : docs.index("## Per-skill configuration")]
    for flag in sr.CARRY_VALUE | sr.CARRY_VARIADIC | sr.CARRY_BOOL:
        if flag in ("--allowed-tools", "--disallowed-tools") or "system-prompt" in flag:
            continue  # aliases, and the system-prompt flags named as a group
        assert f"`{flag}`" in section, flag


# A fixed sleep waits for the hook's countdown, so it runs alone (#542).
@pytest.mark.serial
def test_handoff_ctrl_c_while_waiting_stops_the_wait_without_a_traceback(env):
    child = subprocess.Popen(["bash", "-c", "trap '' TERM; exec sleep 60"])
    try:
        wait_for_trap(child.pid, signal.SIGTERM, "SigIgn")
        put_real_session(env, child)
        proc = subprocess.Popen(
            [HOOK_PYTHON, str(SCRIPT), "handoff", str(write_plan(env, child.pid))],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env={
                **env["env"],
                "PHYLAX_RESTART_PROC": "/proc",
                "PHYLAX_RESTART_TERM_WAIT": "1",
                "PHYLAX_RESTART_LATE_WAIT": "60",
            },
        )
        time.sleep(2.5)  # past TERM_WAIT, inside the late wait
        proc.send_signal(signal.SIGINT)
        proc.send_signal(signal.SIGINT)  # a second press must not hide the resume command
        out, err = proc.communicate(timeout=10)
        assert proc.returncode == 1
        assert "has not exited" in out and f"--resume {SID}" in out
        assert err == ""
        assert child.poll() is None
    finally:
        child.kill()
        child.wait()


def test_handoff_resets_signals_python_ignores_before_exec(env, old_claude):
    put_real_session(env, old_claude)
    shell = stub(env["tmp"] / "sigshell", 'grep SigIgn /proc/$$/status >> "$STUB_LOG"')
    proc = run_handoff(env, write_plan(env, old_claude.pid, shell=str(shell)))
    assert proc.returncode == 0, proc.stdout
    (line,) = calls(env)
    ignored = int(line.split()[1], 16)
    for sig in (signal.SIGPIPE, signal.SIGXFSZ, signal.SIGINT, signal.SIGHUP):
        assert not ignored & (1 << (sig - 1)), sig


@pytest.mark.serial
@pytest.mark.skipif(not shutil.which("tmux"), reason="needs tmux")
def test_handoff_window_killed_during_countdown_records_the_cancel(env, old_claude):
    put_real_session(env, old_claude)
    plan = write_plan(env, old_claude.pid)
    cmd = shlex.join([HOOK_PYTHON, str(SCRIPT), "handoff", str(plan)])
    tenv = {**env["env"], "PHYLAX_RESTART_PROC": "/proc", "PHYLAX_RESTART_COUNTDOWN": "30"}
    # Its own socket file, so the server never shares the user's tmux socket folder.
    run = ["tmux", "-S", str(env["state"].parent / "tmux.sock"), "-f", "/dev/null"]
    subprocess.run([*run, "new-session", "-d", "-x", "80", "-y", "10", cmd], env=tenv, check=True)
    try:
        time.sleep(1.5)  # inside the countdown, with the terminal in cbreak mode
        subprocess.run([*run, "kill-server"], check=True)
        deadline = time.monotonic() + 10
        declined = env["state"] / f"declined-{SID}"
        while not declined.exists() and time.monotonic() < deadline:
            time.sleep(0.1)
        assert declined.read_text() == NEW
        assert old_claude.poll() is None
    finally:
        subprocess.run([*run, "kill-server"], capture_output=True)
