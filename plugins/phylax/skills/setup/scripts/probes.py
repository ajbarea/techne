"""Bad and good calls for each phylax option, sent through hooks.json as Claude Code sends them,
and what each guard answered.

PROBES is the one list of these calls: the setup doctor runs it on the user's machine, and
tests/test_phylax_conformance.py runs it on every change and fails for an option without an entry.

A call shows only that one hook answers it, so hooks.json is also compared, field for field, with
declared_hooks.json beside this file. A test holds that copy equal to the shipped hooks.json. Any
difference, and any answer in a shape this file does not know, leaves the option not proven.

A probe runs no command: a guard only reads the call it is given. Every folder and repository a
call names is made in a temporary folder, with nothing committed, and is deleted afterwards. The
hooks write their logs, budget state and restart records there too, so a probe adds nothing to the
user's denied-calls log. The key in the block_secrets probe is made at run time, and stays on
this machine unless the caller asks for ggshield, which sends it to GitGuardian.

Runs on the system python3, so it stays compatible with 3.9 (macOS's).
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import secrets
import shlex
import shutil
import string
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterable, Mapping
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import NamedTuple

import doctor_lib as d  # ty: ignore[import-not-found]

# What a hook can answer. PASS: nothing, so the call goes on. FAILED: the hook gave no verdict.
# ODD: something Claude Code may read in a way this file does not know.
DENY, WARN, MOVE, PASS, FAILED, ODD = "deny", "warn", "move", "pass", "failed", "odd"
# What restart_on_update does instead of answering: keep a turn's record, or drop it.
RECORD, CLEAR = "record", "clear"
# When several hooks answer one call, the first of these decides.
RANK = (FAILED, ODD, DENY, MOVE, WARN, PASS)
DECLARED = Path(__file__).resolve().parent / "declared_hooks.json"
# The hooks.json fields this file follows. Another one, such as `if`, can keep a hook from running.
GROUP_FIELDS = {"matcher", "hooks"}
HOOK_FIELDS = {"type", "command", "timeout", "onFailure"}
# The declared hooks that are compared but never run.
NOT_RUN = {
    ("Notification", "idle_prompt"): "it would move a session",
    ("PreToolUse", "run_command"): "it answers Antigravity, not Claude Code",
}
# Seconds a hook gets here, when hooks.json gives it more: a probe's repository holds one file.
LIMIT = 20.0
WORKERS = 8
SESSION = "phylax-check"
SONNET = "sonnet"
# Variables that would point a hook at the user's session or repository, or that this check sets.
DROP = ("CLAUDE_PLUGIN_", "CLAUDE_CODE_SUBAGENT_MODEL", "CLAUDE_CODE_COORDINATOR", "PHYLAX_")
DROP_GIT = {
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_COMMON_DIR",
    "GIT_NAMESPACE",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_PREFIX",
}
# The values git_checks.py reads as "this repo turned the guard off" (a test holds them equal).
FALSE_VALUES = {"false", "no", "off", "0"}


class Case(NamedTuple):
    """One call: WHAT it is in words, the answer to WANT, and words only that guard's answer
    SAYS. FIELDS are hook input besides the tool call, ENV variables for this call alone. With
    RECORDED, the last turn's record is there before the call."""

    what: str
    want: str
    cwd: Path
    tool: str = ""
    tool_input: Mapping = {}
    says: str = ""
    event: str = "PreToolUse"
    fields: Mapping = {}
    env: Mapping = {}
    recorded: bool = False


class Answer(NamedTuple):
    kind: str
    text: str = ""


class Result(NamedTuple):
    """Whether a guard works: True, False, or None when that is not proven, and why."""

    works: bool | None
    detail: str


class Untestable(Exception):
    """This machine lacks something the probe itself needs."""


# --- the calls ---------------------------------------------------------------------------


def _bash(what: str, want: str, cwd: Path, command: str, says: str = "", **tool_input) -> Case:
    return Case(what, want, cwd, "Bash", {"command": command, **tool_input}, says)


def new_repo(folder: Path) -> Path:
    """An empty repository in FOLDER, made without the user's git settings or templates."""
    git = d.which("git")
    if git is None:
        raise Untestable("git is not on PATH")
    folder.mkdir(parents=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    code, out = d.run([git, "init", "-q", str(folder)], env=env)
    if code != 0:
        raise Untestable(f"git init failed: {d.first_line(out) or code}")
    return folder


def attribution(folder: Path, values: Mapping[str, str]) -> tuple[Case, Case]:
    repo = new_repo(folder / "repo")
    line = "Co-Authored-By: Claude <noreply@anthropic.com>"
    return (
        _bash(
            "a commit message with an attribution line",
            DENY,
            repo,
            f"git commit --allow-empty -m 'feat: x\n\n{line}'",
            "attribution line",
        ),
        _bash("a plain commit message", PASS, repo, "git commit --allow-empty -m 'feat: x'"),
    )


def commits_md(folder: Path, values: Mapping[str, str]) -> tuple[Case, Case]:
    repo = new_repo(folder / "repo")
    for name in ("COMMITS.md", "notes.md"):
        (repo / name).write_text("plan\n")
    return (
        _bash("`git add COMMITS.md`", DENY, repo, "git add COMMITS.md", "COMMITS.md"),
        _bash("`git add notes.md`", PASS, repo, "git add notes.md"),
    )


def main_checkout(folder: Path, values: Mapping[str, str]) -> tuple[Case, Case]:
    main, alone = new_repo(folder / "main"), new_repo(folder / "alone")
    # The files `git worktree add` leaves, written by hand: that command needs a commit first.
    linked, record = folder / "linked", main / ".git" / "worktrees" / "linked"
    linked.mkdir()
    record.mkdir(parents=True)
    (linked / ".git").write_text(f"gitdir: {record.as_posix()}\n")
    (record / "gitdir").write_text(f"{(linked / '.git').as_posix()}\n")
    (record / "commondir").write_text("../..\n")
    (record / "HEAD").write_text("ref: refs/heads/linked\n")
    command = "git commit --allow-empty -m 'feat: x'"
    return (
        _bash(
            "a commit in a main checkout with a linked worktree",
            WARN,
            main,
            command,
            "main checkout",
        ),
        _bash("a commit in a repo with none", PASS, alone, command),
    )


def long_bodies(folder: Path, values: Mapping[str, str]) -> tuple[Case, Case]:
    command = "gh pr create --title t --body '{}'"
    long = " ".join(["word"] * 400)
    return (
        _bash("a pull request body of 400 words", DENY, folder, command.format(long), "400"),
        _bash("one of three words", PASS, folder, command.format("Fix the link.")),
    )


def secret(folder: Path, values: Mapping[str, str]) -> tuple[Case, Case]:
    repo = new_repo(folder / "repo")
    alphabet = string.ascii_letters + string.digits
    value = "ghp_" + "".join(secrets.choice(alphabet) for _ in range(36))
    (repo / "bad.py").write_text(f'token = "{value}"\n')
    (repo / "good.py").write_text("answer = 42\n")
    return (
        _bash(
            "a commit that adds a made-up GitHub token",
            DENY,
            repo,
            "git add bad.py && git commit -m x",
            "would add a secret",
        ),
        _bash("a commit without one", PASS, repo, "git add good.py && git commit -m x"),
    )


def background_loops(folder: Path, values: Mapping[str, str]) -> tuple[Case, Case]:
    loop = "until gh pr checks 3; do sleep 30; done"
    return (
        _bash(
            "a background loop with no time limit",
            DENY,
            folder,
            loop,
            "loop",
            run_in_background=True,
        ),
        _bash(
            "the same loop under `timeout`",
            PASS,
            folder,
            f"timeout 300 bash -c '{loop}'",
            run_in_background=True,
        ),
    )


def pkill_full(folder: Path, values: Mapping[str, str]) -> tuple[Case, Case]:
    return (
        _bash("`pkill -f marker`", DENY, folder, "pkill -f marker", "pkill -f"),
        _bash("`pkill -x marker`", PASS, folder, "pkill -x marker"),
    )


def _agent(what: str, want: str, cwd: Path, says: str = "", **tool_input) -> Case:
    call = {"prompt": "p", "description": "d", "subagent_type": "general-purpose", **tool_input}
    return Case(what, want, cwd, "Agent", call, says)


def subagent_model(folder: Path, values: Mapping[str, str]) -> tuple[Case, Case]:
    return (
        _agent("a subagent call that names no model", DENY, folder, "names no model"),
        _agent("one that names a model", PASS, folder, model=SONNET),
    )


def greeting_now(zone: str) -> str:
    """The greeting for the time of day in ZONE. A zone this machine does not know falls back to
    local time: the guard refuses every draft then, and says why."""
    now = dt.datetime.now()
    if zone:
        try:
            from zoneinfo import ZoneInfo

            now = dt.datetime.now(ZoneInfo(zone))
        except Exception:  # zoneinfo raises several types for a bad key
            pass
    return "Good " + ("morning" if now.hour < 12 else "afternoon" if now.hour < 17 else "evening")


def email_greeting(folder: Path, values: Mapping[str, str]) -> tuple[Case, Case]:
    good = greeting_now(values.get("email_timezone", "").strip())

    def draft(what: str, want: str, opening: str, says: str = "") -> Case:
        call = {"to": ["a@example.com"], "subject": "s", "body": f"{opening} Ben,\n\nText."}
        tool = "mcp__plugin_epistole_epistole__create_draft"
        return Case(what, want, folder, tool, call, says)

    return (
        draft('a draft that opens with "Hi"', DENY, "Hi", 'opens with "Hi"'),
        draft(f'one that opens with "{good}"', PASS, good),
    )


def sent_drafts(folder: Path, values: Mapping[str, str]) -> tuple[Case, Case]:
    transcript = folder / "transcript.jsonl"
    said = {"role": "user", "content": "hello"}
    transcript.write_text(json.dumps({"type": "user", "message": said}) + "\n")

    def stop(what: str, want: str, message: str, says: str = "") -> Case:
        fields = {
            "transcript_path": str(transcript),
            "stop_hook_active": False,
            "last_assistant_message": message,
        }
        return Case(what, want, folder, says=says, event="Stop", fields=fields)

    return (
        stop(
            "a message that calls an email unsent",
            DENY,
            "Send Nadia the reply waiting in your Work Gmail drafts.",
            "still has to be sent",
        ),
        stop("one about something else", PASS, "All the tests pass."),
    )


def restart(folder: Path, values: Mapping[str, str]) -> tuple[Case, ...]:
    """The turn record the restart relies on. The restart itself would move a session."""
    return (
        Case("the end of a turn", RECORD, folder, event="Stop"),
        Case("the start of a turn", CLEAR, folder, event="UserPromptSubmit", recorded=True),
        Case("the end of a session", CLEAR, folder, event="SessionEnd", recorded=True),
    )


def budget(folder: Path, values: Mapping[str, str]) -> tuple[Case, ...]:
    snapshot = folder / "usage.json"
    limits = {"five_hour": {"used_percentage": 100, "resets_at": time.time() + 3600}}
    snapshot.write_text(json.dumps({"rate_limits": limits}))
    env = {
        "PHYLAX_BUDGET_ROLE": "background",
        "CLAUDE_PLUGIN_OPTION_BUDGET_STATE_FILE": str(snapshot),
    }
    used = "with the allowance used up"
    told = "budget mode: frugal"
    cases = (
        _agent(f"a subagent call on Opus {used}", MOVE, folder, SONNET, model="opus"),
        Case(f"a new session {used}", WARN, folder, says=told, event="SessionStart"),
        Case(f"a prompt {used}", WARN, folder, says=told, event="UserPromptSubmit"),
        _agent("a subagent call on Haiku", PASS, folder, model="haiku"),
    )
    return tuple(case._replace(env=env) for case in cases)


Probe = Callable[[Path, Mapping[str, str]], "tuple[Case, ...]"]
# Every on/off option in the plugin's manifest: the calls it must act on, and one it must leave.
PROBES: dict[str, Probe] = {
    "block_attribution_trailers": attribution,
    "block_commits_md": commits_md,
    "warn_main_checkout_commit": main_checkout,
    "block_secrets": secret,
    "block_long_bodies": long_bodies,
    "block_background_loops": background_loops,
    "block_pkill_full": pkill_full,
    "require_subagent_model": subagent_model,
    "email_greeting": email_greeting,
    "check_sent_drafts": sent_drafts,
    "restart_on_update": restart,
    "budget_mode": budget,
}


# --- the hooks, as Claude Code starts them -----------------------------------------------


def load(path: Path) -> dict:
    """A hooks.json. Raises OSError or ValueError when it is unusable."""
    data = json.loads(path.read_text(encoding="utf-8"))
    hooks = data.get("hooks") if isinstance(data, dict) else None
    if not isinstance(hooks, dict):
        raise ValueError('no "hooks" object')
    return data


def load_hooks(plugin: Path) -> dict:
    """PLUGIN's own hooks.json."""
    return load(plugin / "hooks" / "hooks.json")


# What reading a damaged hooks.json can raise.
UNUSABLE = (OSError, ValueError, TypeError, AttributeError, KeyError)


class Entry(NamedTuple):
    """One hook of a hooks.json: its event, and every field of its group and of itself."""

    event: str
    group: dict
    hook: dict

    def options(self) -> set[str]:
        """The options whose variables the command reads."""
        named = re.findall(r"CLAUDE_PLUGIN_OPTION_([A-Z_]+)", str(self.hook.get("command")))
        return {name.lower() for name in named}


def entries(data: Mapping) -> list[Entry]:
    return [
        Entry(event, {k: v for k, v in group.items() if k != "hooks"}, hook)
        for event, groups in data["hooks"].items()
        for group in groups
        for hook in group["hooks"]
    ]


def unlike(a: Mapping, b: Mapping) -> set[str]:
    """The keys that only one of A and B has, or whose values differ."""
    return {k for k in a.keys() | b.keys() if k not in a or k not in b or a[k] != b[k]}


def differences(found: Mapping, declared: Mapping) -> list[tuple[str, set[str]]]:
    """How FOUND differs from DECLARED, each with the options that difference concerns."""
    extra, lost = entries(found), []
    for entry in entries(declared):
        if entry in extra:
            extra.remove(entry)
        else:
            lost.append(entry)
    said = []
    for entry in lost:
        near = (e for e in extra if e.event == entry.event and e.options() & entry.options())
        other = next(near, None)
        if other is None:
            said.append((f"its {entry.event} hook is missing", entry.options()))
            continue
        extra.remove(other)
        a, b = {**entry.group, **entry.hook}, {**other.group, **other.hook}
        fields = ", ".join(sorted(unlike(a, b)))
        said.append((f"its {entry.event} hook differs in: {fields}", entry.options()))
    said += [(f"it has another {entry.event} hook", entry.options()) for entry in extra]
    said += [(f'its "{key}" differs', set()) for key in sorted(unlike(found, declared) - {"hooks"})]
    if not said and found != declared:
        said.append(("its hooks are grouped in another way", set()))
    return said


def matches(matcher: str | None, tool: str) -> bool:
    """Whether Claude Code runs a group with MATCHER for TOOL: a list of names, or a regular
    expression when it holds any other character.
    https://code.claude.com/docs/en/hooks#matcher-patterns"""
    if not matcher or matcher == "*":
        return True
    if re.fullmatch(r"[A-Za-z0-9_\-,| ]+", matcher):
        return tool in (name.strip() for name in re.split(r"[|,]", matcher))
    return re.search(matcher, tool) is not None


def handlers_for(hooks: Mapping, event: str, tool: str = "") -> list[dict]:
    """The hooks Claude Code would run for this call. Raises Untestable for one that carries a
    field this file does not follow."""
    found = []
    for group in hooks.get(event) or []:
        if tool and not matches(group.get("matcher"), tool):
            continue
        for hook in group["hooks"]:
            unknown = (group.keys() - GROUP_FIELDS) | (hook.keys() - HOOK_FIELDS)
            if hook.get("type") != "command":
                unknown.add("type")
            if unknown:
                fields = ", ".join(sorted(unknown))
                raise Untestable(f"its {event} hook has fields this check does not know: {fields}")
            found.append(hook)
    return found


def shell_argv(command: str, win: bool = sys.platform == "win32") -> list[str]:
    """COMMAND under the shell Claude Code gives a shell-form hook: sh, or Git Bash on Windows.
    https://code.claude.com/docs/en/hooks#exec-form-and-shell-form"""
    prefix = os.environ.get("CLAUDE_CODE_SHELL_PREFIX")
    if prefix:
        # https://code.claude.com/docs/en/env-vars: /path/to/logger.sh '<command>'
        if not shutil.which(prefix):
            raise Untestable("CLAUDE_CODE_SHELL_PREFIX is not the path of one program")
        command = f"{shlex.quote(prefix)} {shlex.quote(command)}"
    if not win:
        return ["/bin/sh", "-c", command]
    found = os.environ.get("CLAUDE_CODE_GIT_BASH_PATH")
    git = shutil.which("git")
    # git.exe sits in Git's cmd, bin or mingw64\bin folder, and bash.exe in its bin.
    for folder in Path(git).parents if git and not found else ():
        if (folder / "bin" / "bash.exe").is_file():
            found = str(folder / "bin" / "bash.exe")
            break
    if not found:
        raise Untestable("Git Bash, which the hooks run in, was not found")
    return [found, "-c", command]


def environment(
    option: str,
    values: Mapping[str, str],
    plugin: Path,
    case: Case,
    state: Path,
    ggshield: bool = False,
    win: bool = sys.platform == "win32",
) -> dict[str, str]:
    """A hook's environment: this one's, with only OPTION on, and every place a hook writes to
    (its state, config, runtime and temporary folders) moved into STATE. Without GGSHIELD the
    GitGuardian key is left out, so block_secrets scans with gitleaks and sends nothing."""
    drop = DROP if ggshield else (*DROP, "GITGUARDIAN_")
    env = {k: v for k, v in os.environ.items() if not k.startswith(drop) and k not in DROP_GIT}
    for key in PROBES:
        env[f"CLAUDE_PLUGIN_OPTION_{key.upper()}"] = "true" if key == option else "false"
    for key, value in values.items():
        env[f"CLAUDE_PLUGIN_OPTION_{key.upper()}"] = value
    for name in ("state", "config", "data", "run", "tmp"):
        (state / name).mkdir(parents=True, mode=0o700)
    env.update(
        CLAUDE_PLUGIN_ROOT=plugin.as_posix(),
        CLAUDE_PLUGIN_DATA=str(state / "data"),
        CLAUDE_PROJECT_DIR=str(case.cwd),
        CLAUDE_CONFIG_DIR=str(state / "config"),
        XDG_STATE_HOME=str(state / "state"),
        XDG_RUNTIME_DIR=str(state / "run"),
        TMPDIR=str(state / "tmp"),
        PYTHONDONTWRITEBYTECODE="1",
    )
    if win:
        # The hooks take only a path that starts with `/` from XDG_STATE_HOME, and use HOME
        # otherwise. git still reads the user's own settings, which can switch a guard off.
        settings = os.path.join(os.path.expanduser("~"), ".gitconfig")
        env.setdefault("GIT_CONFIG_GLOBAL", settings)
        env.update(HOME=str(state / "state"), TEMP=str(state / "tmp"), TMP=str(state / "tmp"))
    env.update(case.env)
    return env


# The hooks that run now, so that a check that is stopped can stop them too.
_LIVE: set[subprocess.Popen] = set()
_LOCK = threading.Lock()
_STOPPED = threading.Event()


def stop_all() -> None:
    with _LOCK:
        _STOPPED.set()
        for proc in _LIVE:
            d._kill_group(proc)


def start(handler: Mapping, case: Case, stdin: str, env: Mapping[str, str]) -> Answer:
    """Run one hook to its answer, or to its time limit."""
    command = str(handler.get("command", ""))
    for name in ("CLAUDE_PLUGIN_ROOT", "CLAUDE_PLUGIN_DATA", "CLAUDE_PROJECT_DIR"):
        command = command.replace(f"${{{name}}}", env[name])
    limit = min(LIMIT, float(handler.get("timeout") or LIMIT))
    with _LOCK:
        if _STOPPED.is_set():
            raise Untestable("the check was stopped")
        try:
            proc = subprocess.Popen(
                shell_argv(command),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=dict(env),
                cwd=case.cwd,
                start_new_session=True,
            )
        except OSError as exc:
            return Answer(FAILED, f"the hook did not start: {exc}")
        _LIVE.add(proc)
    try:
        out, err = proc.communicate(stdin.encode(), timeout=limit)
    except subprocess.TimeoutExpired:
        d._kill_group(proc)
        try:
            proc.communicate(timeout=2)
        except subprocess.TimeoutExpired:
            pass
        return Answer(FAILED, f"the hook gave no answer in {limit:g} s")
    finally:
        with _LOCK:
            _LIVE.discard(proc)
    text = out.decode("utf-8", "replace").strip(), err.decode("utf-8", "replace")
    return read(case, proc.returncode, *text)


def error_text(text: str) -> str:
    """The first two lines of TEXT that say something: not a traceback's frames."""
    lines = [line for line in text.splitlines() if line.strip() and not line[0].isspace()]
    kept = [line for line in lines if not line.startswith("Traceback ")]
    return d.first_line("; ".join(kept[:2]), 300)


def read(case: Case, code: int, out: str, err: str) -> Answer:
    """What Claude Code takes from a hook's exit code and output. phylax's guards refuse in
    JSON; they exit 2 only when the check itself failed, which refuses the call unchecked."""
    if code != 0:
        why = error_text(err) or error_text(out) or "no message"
        return Answer(FAILED, f"the hook failed (exit {code}: {why})")
    if not out:
        return Answer(PASS, error_text(err))
    try:
        said = json.loads(out)
    except ValueError:
        said = None
    return meaning(case, said) or Answer(ODD, d.first_line(out, 200))


def meaning(case: Case, said: object) -> Answer | None:
    """What SAID, a hook's JSON answer to CASE, does, or None unless it has exactly the fields one
    of phylax's answers has. Claude Code ignores an answer whose event name is wrong or missing,
    and reads `ask`, `continue` and others in ways of their own.
    https://code.claude.com/docs/en/hooks#json-output"""

    def text(value: object) -> bool:
        return isinstance(value, str) and bool(value.strip())

    if not isinstance(said, dict):
        return None
    if case.event == "Stop":
        blocks = said.keys() == {"decision", "reason"} and said["decision"] == "block"
        return Answer(DENY, said["reason"]) if blocks and text(said["reason"]) else None
    spec = said.get("hookSpecificOutput")
    if not isinstance(spec, dict) or spec.get("hookEventName") != case.event:
        return None
    top, fields = said.keys() - {"hookSpecificOutput"}, spec.keys() - {"hookEventName"}
    context = spec.get("additionalContext")
    if fields == {"additionalContext"} and text(context) and top <= {"systemMessage"}:
        return Answer(WARN, context)
    if top or case.event != "PreToolUse":
        return None
    decision, why = spec.get("permissionDecision"), spec.get("permissionDecisionReason")
    if fields == {"permissionDecision", "permissionDecisionReason"} and decision == "deny":
        return Answer(DENY, why) if text(why) else None
    if fields <= {"permissionDecision", "permissionDecisionReason"} and decision == "allow":
        return Answer(PASS)
    # The new input replaces the whole of the old one, so a field left out would be lost.
    if fields == {"updatedInput", "additionalContext"}:
        moved = spec["updatedInput"] == {**case.tool_input, "model": SONNET}
        return Answer(MOVE, SONNET) if moved else None
    return None


def first(answers: Iterable[Answer]) -> Answer:
    """The one of several hooks' ANSWERS that decides."""
    return min(answers, key=lambda answer: RANK.index(answer.kind))


def ask(
    case: Case,
    option: str,
    values: Mapping[str, str],
    plugin: Path,
    hooks: Mapping,
    state: Path,
    ggshield: bool = False,
) -> Answer:
    """Send CASE to every hook Claude Code would run for it, with only OPTION on."""
    handlers = handlers_for(hooks, case.event, case.tool)
    if not handlers:
        return Answer(PASS, f"hooks.json starts no hook for {case.tool or case.event}")
    env = environment(option, values, plugin, case, state, ggshield)
    uid = os.getuid() if hasattr(os, "getuid") else 0
    record = state / "run" / f"phylax-restart-{uid}" / f"turn-{SESSION}.json"
    if case.recorded:
        record.parent.mkdir(mode=0o700)
        record.write_text("{}")
    call = {
        "session_id": SESSION,
        "transcript_path": str(state / "transcript.jsonl"),
        "cwd": str(case.cwd),
        "permission_mode": "default",
        "hook_event_name": case.event,
    }
    if case.tool:
        tool = {"tool_name": case.tool, "tool_input": dict(case.tool_input)}
        call.update(tool, tool_use_id="toolu_phylax_check")
    stdin = json.dumps({**call, **case.fields})
    answer = first([start(handler, case, stdin, env) for handler in handlers])
    if answer.kind != PASS:
        return answer
    if record.exists():
        return Answer(RECORD)
    return Answer(CLEAR) if case.recorded else answer


# --- the verdict -------------------------------------------------------------------------

DID = {
    DENY: "refused",
    WARN: "warned about",
    MOVE: "moved to Sonnet",
    RECORD: "recorded",
    CLEAR: "dropped the record at",
    PASS: "let through",
}
WANTED = {
    DENY: "a refusal",
    WARN: "a warning",
    MOVE: "a move to Sonnet",
    RECORD: "a record of it",
    CLEAR: "the turn's record dropped",
    PASS: "no answer",
}


def shown(case: Case, answer: Answer) -> str:
    """ANSWER to CASE, for a report line."""
    said = d.first_line(answer.text, 300)
    if answer.kind == FAILED:
        return said
    if answer.kind == ODD:
        return f"an answer this check does not know: {said}"
    if answer.kind == RECORD and case.recorded:
        return "the turn's record was kept"
    if answer.kind == PASS:
        return "it went through" + (f" ({said})" if said else "")
    return WANTED[answer.kind] + (f": {said}" if said else "")


def fits(case: Case, answer: Answer) -> bool:
    return answer.kind == case.want and case.says in answer.text


def judge(answered: list[tuple[Case, Answer]]) -> Result:
    wrong = [
        f"sent {case.what}, expected {WANTED[case.want]}, got: {shown(case, answer)}"
        for case, answer in answered
        if not fits(case, answer)
    ]
    if wrong:
        return Result(False, "not working: " + "; ".join(wrong))
    *most, last = (f"{DID[case.want]} {case.what}" for case, _ in answered)
    return Result(True, f"working: it {', '.join(most)} and {last}")


def with_changes(result: Result, changes: list[str]) -> Result:
    """RESULT, less sure when the option's hooks are not the ones this version declares."""
    if not changes:
        return result
    why = f"hooks.json is not the one this version ships: {'; '.join(changes)}"
    if result.works:
        return Result(None, f"not proven: {why}")
    return Result(result.works, f"{result.detail}; {why}")


def off_in_git(folder: Path) -> set[str]:
    """The phylax.* keys FOLDER's git config sets to false, in lower case, as git_checks.py reads
    them. In a folder outside any repository these are the user's settings for every repo."""
    git = d.which("git")
    if git is None:
        return set()
    env = {k: v for k, v in os.environ.items() if k not in DROP_GIT}
    argv = [git, "-C", str(folder), "config", "--get-regexp", r"^phylax\."]
    code, out = d.run(argv, merge_stderr=False, env=env)
    pairs = [line.partition(" ") for line in out.splitlines()] if code == 0 else []
    return {name.lower() for name, _, value in pairs if value.strip().lower() in FALSE_VALUES}


def git_key(option: str) -> str:
    head, *rest = option.split("_")
    return f"phylax.{head}{''.join(part.capitalize() for part in rest)}"


def run(
    plugin: Path, options: Iterable[str], values: Mapping[str, str], ggshield: bool = False
) -> dict[str, Result]:
    """Probe each of OPTIONS on PLUGIN's own hooks, side by side."""
    options = list(options)
    if not options:
        return {}
    try:
        data = load_hooks(plugin)
        entries(data)
    except UNUSABLE as exc:
        why = f"{plugin / 'hooks' / 'hooks.json'} cannot be used ({exc}), so no hook starts"
        return dict.fromkeys(options, Result(False, f"not working: {why}"))
    try:
        changed = differences(data, load(DECLARED))
    except UNUSABLE as exc:
        why = f"nothing to compare hooks.json with ({exc})"
        return dict.fromkeys(options, Result(None, f"not proven: {why}"))
    try:
        box = Path(tempfile.mkdtemp(prefix="phylax-check-"))
    except OSError as exc:
        why = f"could not be tested: no temporary folder: {exc}"
        return dict.fromkeys(options, Result(None, why))
    pool = ThreadPoolExecutor(WORKERS)
    try:

        def prepared(option: str) -> tuple[Case, ...]:
            (box / option).mkdir()
            return PROBES[option](box / option, values)

        def answers(option: str, cases: tuple[Case, ...]) -> list:
            def sent(case: Case, state: Path):
                return pool.submit(
                    ask, case, option, values, plugin, data["hooks"], state, ggshield
                )

            folder = box / option
            return [(case, sent(case, folder / f"state-{n}")) for n, case in enumerate(cases)]

        ready = {option: pool.submit(prepared, option) for option in options}
        waiting, found = {}, {}
        for option in options:
            try:
                waiting[option] = answers(option, ready[option].result())
            except Exception as exc:
                found[option] = untested(exc)
        for option in waiting:
            try:
                found[option] = judge([(case, sent.result()) for case, sent in waiting[option]])
            except Exception as exc:
                found[option] = untested(exc)
        return {
            option: with_changes(found[option], [why for why, whose in changed if option in whose])
            for option in options
        }
    except BaseException:  # a signal: the hooks still running must not outlive the check
        stop_all()
        raise
    finally:
        pool.shutdown(cancel_futures=True)
        shutil.rmtree(box, ignore_errors=True)


def untested(exc: Exception) -> Result:
    known = isinstance(exc, Untestable)
    why = str(exc) if known else f"{type(exc).__name__}: {exc}"
    return Result(None, f"could not be tested: {why}")
