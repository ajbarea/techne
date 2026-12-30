"""One entry point for every agent engine: a tool call in, allow, deny or warn with the reason out.

The call is in phylax's own form, which is Claude Code's PreToolUse hook input (tool_name,
tool_input, cwd, session_id), since every guard already reads that. Claude Code runs the hooks in
guards.json itself. For any other engine `decide` does what Claude Code does: it runs each hook
there whose matcher takes the call, with the user's saved options, and reads the answer. So
guards.json is the one list of guards, and a guard added or fixed there holds in every engine.

Only a hook there that sets onFailure "block" is a guard. The others (budget.py) advise Claude
Code and are not run here. A guard that crashes, cannot start, answers in a form this file does not
know or runs out of time refuses the call and names the error, whatever the engine does with a
failed hook.

Another settings file's hooks are all guards here, whatever their onFailure says: one that fails, or
that asks for what only Claude Code can do (put the call to the user, change it, run a prompt or
HTTP hook, filter by `if`), refuses the call. Claude Code would let some of those calls run.

The options come from Claude Code's own settings file, where /config saves them, so there is no
second copy to fall behind: https://code.claude.com/docs/en/settings-reference#pluginconfigs

Runs on the system python3, so it stays compatible with 3.9 (macOS's).
"""

# research(2026-12): hook results, matchers and onFailure as https://code.claude.com/docs/en/hooks
# describes them. The decision apart from its enforcement:
# https://www.openpolicyagent.org/docs/philosophy

from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import threading
import time
from collections.abc import Iterable, Mapping
from typing import NamedTuple

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GUARDS = os.path.join(ROOT, "hooks", "guards.json")
MANIFEST = os.path.join(ROOT, ".claude-plugin", "plugin.json")
# Seconds a whole decision may take: over the longest timeout in guards.json (75 s), and under the
# timeout of the engines' entries in hooks.json (90 s), at which they would let the call through.
DEADLINE = 80.0
# What a session of Claude Code that started this engine leaves in its environment: options and
# model settings that are not this engine's.
DROP = (
    "CLAUDE_PLUGIN_",
    "CLAUDE_CODE_SUBAGENT_MODEL",
    "CLAUDE_CODE_COORDINATOR",
    "PHYLAX_GUARD_CHECKED",
)
ALLOW, DENY, WARN = "allow", "deny", "warn"


class Verdict(NamedTuple):
    kind: str
    reason: str = ""


class Broken(Exception):
    """A guard gave no verdict; the text says why, and PATH which file of hooks to mend."""

    def __init__(self, why: str, path: str = "") -> None:
        super().__init__(why)
        self.path = path


# --- the options -------------------------------------------------------------------------


def settings_files() -> list[str]:
    """Claude Code's user settings: in CLAUDE_CONFIG_DIR when that is set, and in ~/.claude."""
    folders = [os.environ.get("CLAUDE_CONFIG_DIR"), os.path.expanduser("~/.claude")]
    found = [os.path.join(f, "settings.json") for f in folders if f and os.path.isabs(f)]
    return list(dict.fromkeys(found))


def read_json(path: str) -> dict:
    """The JSON in PATH, as UTF-8 with or without a byte-order mark, whatever the locale."""
    with open(path, "rb") as f:
        return json.load(f)


def exported(value: object) -> str:
    """An option's VALUE as Claude Code exports it."""
    if isinstance(value, bool):
        return "true" if value else "false"
    return "" if value is None else str(value)


def saved_options() -> dict[str, str]:
    """Each option of the manifest with the value the user saved, else its default.

    A switch is on when either settings file has it on: an engine started from a session with
    another config folder must not lose its guards. A file that is there and cannot be read
    raises, since nothing then says which guards are off."""
    manifest = read_json(MANIFEST)
    declared, saved = manifest["userConfig"], {}
    for path in settings_files():
        try:
            settings = read_json(path)
            enabled = settings.get("enabledPlugins") or {}
            for plugin, config in (settings.get("pluginConfigs") or {}).items():
                if plugin.split("@")[0] != manifest["name"] or enabled.get(plugin) is False:
                    continue
                for key, value in (config.get("options") or {}).items():
                    if key in declared and saved.get(key, "") in ("", "false"):
                        saved[key] = exported(value)
        except FileNotFoundError:
            continue
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            raise Broken(f"the options in {path} could not be read ({exc})") from exc
    return {key: saved.get(key, exported(f.get("default"))) for key, f in declared.items()}


def environment(options: Mapping[str, str], project: str) -> dict[str, str]:
    """A guard's environment, with OPTIONS as Claude Code exports them. PROJECT is the folder the
    session started in, which a call that runs elsewhere does not move."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(DROP)}
    env.update({f"CLAUDE_PLUGIN_OPTION_{key.upper()}": v for key, v in options.items()})
    env["CLAUDE_PLUGIN_ROOT"] = ROOT
    env.pop("CLAUDE_PROJECT_DIR", None)
    if project:
        env["CLAUDE_PROJECT_DIR"] = project
    return env


# --- the guards --------------------------------------------------------------------------


def matches(matcher: str | None, tool: str) -> bool:
    """Whether Claude Code runs a group with MATCHER for TOOL: a list of names, or a regular
    expression when it holds any other character. Raises for one that cannot be read. `Task`, the
    older name of Agent, counts as it: the page does not say, and to ask the hook is the safe side.
    https://code.claude.com/docs/en/hooks#matcher-patterns"""
    if not matcher or matcher == "*":
        return True
    names = ("Agent", "Task") if tool == "Agent" else (tool,)
    if re.fullmatch(r"[A-Za-z0-9_\-,| ]+", matcher):
        return not {name.strip() for name in re.split(r"[|,]", matcher)}.isdisjoint(names)
    return any(re.search(matcher, name) for name in names)


def load_guards(files: Iterable[str]) -> list[tuple[str | None, dict, str]]:
    """(matcher, hook, file) for each PreToolUse hook in FILES. Of phylax's own, only those whose
    failure refuses the call: the others advise Claude Code."""
    found = []
    for path in files:
        try:
            groups = read_json(path)["hooks"]["PreToolUse"]
            for group in groups:
                matches(group.get("matcher"), path)  # raises now, whatever tool is called
            found += [
                (group.get("matcher"), hook, path)
                for group in groups
                for hook in group["hooks"]
                if (path != GUARDS or hook.get("onFailure") == "block") and not background(hook)
            ]
        except (OSError, ValueError, LookupError, TypeError, AttributeError, re.error) as exc:
            raise Broken(f"the guards in {path} could not be read ({exc!r})", path) from exc
    return found


def background(hook: Mapping) -> bool:
    """Whether HOOK runs in the background, where it can refuse nothing.
    https://code.claude.com/docs/en/hooks#run-hooks-in-the-background"""
    return hook.get("async") is True or hook.get("asyncRewake") is True


def switched_on(hook: Mapping, options: Mapping[str, str]) -> bool:
    """Whether an option that HOOK's own command tests is on. One that tests none is always on."""
    keys = re.findall(r"CLAUDE_PLUGIN_OPTION_([A-Z_]+)", str(hook.get("command")))
    return not keys or any(options.get(key.lower()) == "true" for key in keys)


def argv_of(hook: Mapping, project: str) -> list[str]:
    """How Claude Code starts HOOK: its command in sh, or the program itself when it has args.
    https://code.claude.com/docs/en/hooks#exec-form-and-shell-form"""
    if hook.get("type") != "command" or not isinstance(hook.get("command"), str):
        raise Broken("a guard is not a command, which only Claude Code can run")
    if hook.get("if"):
        raise Broken(f"a guard is for {hook['if']!r} alone, an `if` that only Claude Code reads")
    if hook.get("shell") not in (None, "bash"):
        raise Broken(f"a guard is written for {hook['shell']}, which only Claude Code starts")
    words = [hook["command"], *(hook.get("args") or [])]
    words = [str(word).replace("${CLAUDE_PLUGIN_ROOT}", ROOT) for word in words]
    if "args" not in hook:
        return ["/bin/sh", "-c", words[0]]  # sh fills in the project folder, from the environment
    return [word.replace("${CLAUDE_PROJECT_DIR}", project) for word in words]


def first_lines(text: str) -> str:
    """The lines of an error that say something: not a traceback's frames."""
    lines = [line for line in text.splitlines() if line.strip() and not line[0].isspace()]
    return " ".join(line for line in lines if not line.startswith("Traceback "))[:600]


def stop(proc: subprocess.Popen) -> None:
    """End PROC and all it started: a guard's own git or scanner would hold its pipes open."""
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (OSError, AttributeError):  # Windows has no process groups
        proc.kill()


def ask(hook: Mapping, call: bytes, env: Mapping[str, str], cwd: str, until: float) -> Verdict:
    """HOOK's answer to CALL, asked in the folder CWD, or Broken when it gives none by UNTIL or by
    its own timeout."""
    limit = max(until - time.monotonic(), 0.0)
    if isinstance(hook.get("timeout"), (int, float)):
        limit = min(limit, hook["timeout"])
    proc = subprocess.Popen(
        argv_of(hook, env.get("CLAUDE_PROJECT_DIR", "")),
        cwd=cwd if os.path.isdir(cwd) else None,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=dict(env),
        start_new_session=True,
    )
    try:
        out, err = proc.communicate(call, timeout=limit)
    except subprocess.TimeoutExpired:
        ended = proc.poll() is not None
        stop(proc)
        if ended:
            raise Broken("a guard ended and left a process running that holds its output") from None
        raise Broken(f"a guard gave no answer in {limit:.1f} s") from None
    except BaseException:
        stop(proc)
        raise
    return read(proc.returncode, out.decode(errors="replace"), err.decode(errors="replace"))


def read(code: int, out: str, err: str) -> Verdict:
    """What Claude Code takes from the exit code and output of a hook whose failure blocks.
    https://code.claude.com/docs/en/hooks#exit-code-output"""
    out, silent = out.strip(), "a guard refused this call and gave no reason"
    said = Verdict(ALLOW)
    if out.startswith("{") and out.endswith("}"):  # anything else is plain text, which says nothing
        try:
            said = answer(json.loads(out))
        except (Broken, ValueError, TypeError, AttributeError) as exc:
            if code == 0:  # any other code decides by itself
                if isinstance(exc, Broken):
                    raise
                raise Broken(f"a guard's answer could not be read ({exc!r})") from exc
    refused = said.kind == DENY
    if refused or code == 2:
        return Verdict(DENY, (said.reason if refused else "") or err.strip() or silent)
    if code != 0:
        why = first_lines(err) or first_lines(out) or "no message"
        raise Broken(f"a guard failed (exit {code}: {why})")
    return said


def answer(said: dict) -> Verdict:
    """The verdict in a hook's JSON. Raises Broken for one that only Claude Code can carry out."""
    older = said.get("decision")  # the older form, which Claude Code still takes
    if older not in (None, "approve", "block"):
        raise ValueError(f"unknown decision {older!r}")
    spec, go_on = said.get("hookSpecificOutput"), said.get("continue")
    if not isinstance(spec, (dict, type(None))) or not isinstance(go_on, (bool, type(None))):
        raise TypeError("hookSpecificOutput is not an object, or continue is not true or false")
    if spec and spec.get("hookEventName") != "PreToolUse":  # the page requires it
        raise ValueError("hookSpecificOutput does not name PreToolUse")
    spec = spec or {}
    decision, why = spec.get("permissionDecision"), spec.get("permissionDecisionReason")
    if decision not in (None, "allow", "deny", "ask", "defer"):
        raise ValueError(f"unknown decision {decision!r}")
    context = spec.get("additionalContext") or said.get("systemMessage")
    for words in (why, context, said.get("reason"), said.get("stopReason")):
        if not isinstance(words, (str, type(None))):
            raise TypeError(f"{words!r} is not text")
    if decision == "deny":
        return Verdict(DENY, why or "")
    # A stop of the whole turn, which no other engine can do, ends this call at least.
    if older == "block" or go_on is False:
        return Verdict(DENY, said.get("reason") or said.get("stopReason") or "")
    if decision in ("ask", "defer"):
        raise Broken(f"a guard answered {decision!r}, which only Claude Code can act on")
    if spec.get("updatedInput") is not None:
        raise Broken("a guard answered with another call, which only Claude Code can run")
    return Verdict(WARN, context) if context else Verdict(ALLOW)


def combine(verdicts: Iterable[Verdict]) -> Verdict:
    """Any refusal refuses, with every reason; else every warning; else allow."""
    said = list(verdicts)
    for kind in (DENY, WARN):
        reasons = [v.reason for v in said if v.kind == kind]
        if reasons:
            return Verdict(kind, "\n".join(dict.fromkeys(reasons)))
    return Verdict(ALLOW)


def failure(error: BaseException, path: str = "") -> Verdict:
    """The refusal for a call the guards in PATH, or in the file ERROR names, could not check."""
    path = path or (error.path if isinstance(error, Broken) else "") or GUARDS
    why = str(error) if isinstance(error, Broken) else f"{type(error).__name__}: {error}"
    way = f"That check is set up in {path}."
    if path == GUARDS:
        way = "To switch a guard off, turn its phylax option off in Claude Code's /config, or run "
        way += "/phylax:setup there."
    return Verdict(DENY, f"phylax: {why}, so this call could not be checked; it was not run. {way}")


class Job(NamedTuple):
    """One hook to ask about one call."""

    hook: Mapping
    path: str  # the file that holds it
    call: bytes
    env: Mapping[str, str]
    cwd: str


def run_all(jobs: list[Job], until: float) -> list[Verdict]:
    """Each job's verdict, all asked at once as Claude Code does. A job without one is an error."""
    said: dict[int, Verdict] = {}

    def one(n: int) -> None:
        job = jobs[n]
        try:
            said[n] = ask(job.hook, job.call, job.env, job.cwd, until)
        except Exception as exc:
            said[n] = failure(exc, job.path)

    others = [threading.Thread(target=one, args=(n,), daemon=True) for n in range(1, len(jobs))]
    for thread in others:
        thread.start()
    if jobs:
        one(0)
    for thread in others:
        thread.join()
    return [said[n] for n in range(len(jobs))]


class Guards:
    """The guards that hold here now, read once for each hook call."""

    def __init__(self, more: Iterable[str] = (), deadline: float = DEADLINE) -> None:
        """MORE: other settings files whose PreToolUse hooks judge the call too."""
        self.until = time.monotonic() + deadline
        self.options = saved_options()
        extra = list(more)
        # A user who switched nothing on pays for no process.
        on = "true" in self.options.values()
        self.guards = [
            guard
            for guard in load_guards(([GUARDS] if on else []) + extra)
            if guard[2] != GUARDS or switched_on(guard[1], self.options)
        ]
        self.asked: set[str] = set()  # the files with a hook for this call

    def cover(self, tool: str) -> bool:
        """Whether any guard reads calls to TOOL, by its name in Claude Code."""
        found = {path for matcher, _, path in self.guards if matches(matcher, tool)}
        self.asked |= found
        return bool(found)

    def checking(self) -> str:
        """The files to name when the call cannot be read: those with a hook for it, or all of them
        while its tool is not known. Phylax's own alone when it is one of them."""
        files = self.asked or {path for *_, path in self.guards}
        return GUARDS if GUARDS in files else ", ".join(sorted(files))

    def decide(self, calls: Iterable[Mapping]) -> Verdict:
        """The verdict on CALLS, the parts of one tool call in Claude Code's form. A call's
        `project`, when it has one, is the folder its session started in."""
        jobs = []
        for call in calls:
            cwd = str(call.get("cwd") or "")
            env = environment(self.options, str(call.get("project") or cwd))
            text = json.dumps(call).encode()
            jobs += [
                Job(hook, path, text, env, cwd)
                for matcher, hook, path in self.guards
                if matches(matcher, call["tool_name"])
            ]
        return combine(run_all(jobs, self.until))


def give_up_after(seconds: float) -> None:
    """Raise Broken in this process after SECONDS, for a wait `ask` does not bound (an engine
    that never closes the hook's input)."""

    def late(signum: int, frame: object) -> None:
        raise Broken(f"the check ran past {seconds:g} s")

    if hasattr(signal, "SIGALRM"):  # not on Windows
        signal.signal(signal.SIGALRM, late)
        signal.setitimer(signal.ITIMER_REAL, seconds)
