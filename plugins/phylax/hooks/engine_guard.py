"""The adapters: Antigravity's and Copilot CLI's tool calls to guard_core's form, and its verdict
back in theirs. Nothing here decides anything.

    engine_guard.py ENGINE [HOOKS_FILE...]    the engine's hook input on stdin

hooks.json starts this through engine_guard.sh for both engines. Each HOOKS_FILE is another
settings file whose PreToolUse hooks judge the call as well.

An engine is its two functions in ENGINES. `calls` yields the call in Claude Code's form, or
nothing for a tool no guard reads. A tool without a Claude Code name here keeps the engine's own,
so a hook for every tool (`*`) is asked about it too; Antigravity's tools that read or search files
are among those, so a HOOKS_FILE's hook on `Read` is not. Text sent to a running shell is two calls:
the engine's own, and the command the text makes there, unless it only answers a prompt. A call it
cannot read raises, which refuses it.
`say` writes the verdict; both engines take it on stdout with exit 0.

Runs on the system python3, so it stays compatible with 3.9 (macOS's).
"""

# research(2026-12): Antigravity 1.6.5's payloads were recorded live (tests/fixtures/engines), and
# differ from https://antigravity.google/docs/hooks: a subagent call holds one agent's fields, not
# a `Subagents` list, so both are read. Its `Model` is the calling model's to fill in: refused
# without one, a live session named `flash_lite` and went through. Copilot's come from its reference
# (https://docs.github.com/en/copilot/reference/hooks-reference), and its tools' argument names
# from the schemas in its own 1.0.129 package, since no page has them: not yet seen live. The tools
# that send text to a running shell are from Antigravity's page and its 1.6.6 schema, and from
# Copilot's packages alone: 1.0.25 offers `write_bash` and says which key names it takes; 1.0.129
# still reads its fields, though the changelog drops typed input at 1.0.62. Not recorded either.

from __future__ import annotations

import json
import os
import re
import sys
from collections.abc import Callable, Iterator, Mapping
from typing import NamedTuple

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import guard_core as core

Covers = Callable[[str], bool]


def text(args: Mapping, *names: str, default: str | None = None) -> str:
    """ARGS' field under any of NAMES, or DEFAULT. Raises Broken unless it is text, and when two of
    the names hold different values: the engine reads one, and a guard could read the other."""
    given = [args[name] for name in names if name in args]
    if not given and default is not None:
        return default
    if not given:
        raise core.Broken(f"the call has no {names[0]}")
    if not all(isinstance(value, str) for value in given):
        raise core.Broken(f"the call's {names[0]} is not text")
    if len(set(given)) > 1:
        raise core.Broken(f"the call gives {' and '.join(names)} different values")
    return given[0]


def decoded(value: object) -> object:
    """VALUE, which an engine may hand over as JSON text."""
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            pass
    return value


def fields(value: object, what: str) -> Mapping:
    """VALUE as an object."""
    value = decoded(value)
    if isinstance(value, Mapping):
        return value
    raise core.Broken(f"the hook input's {what} is not an object")


# A line that answers a prompt, and so is no command: yes, no, quit, a number, or Enter alone.
ANSWER = re.compile(r"y|n|yes|no|q|[0-9]*", re.I)


def typed(base: Mapping, sent: str) -> Iterator[dict]:
    """SENT, text for a shell that already runs, as the command it makes there, if any. No engine
    says which folder that shell is in, so the call names none; its project stays the session's.
    `typed` keeps the text out of phylax's log: a password goes to a prompt the same way."""
    sent = sent.replace("\r", "\n")  # the Enter key
    if all(map(ANSWER.fullmatch, re.split(r"[\n\x03\x04]", sent))):  # with Ctrl-C and Ctrl-D
        return
    if re.search(r"[\000-\011\013-\037\177-\237]", sent):  # C0 without the newline, DEL, C1
        raise core.Broken(
            "the text for the shell holds a control key (such as Tab or an arrow) that changes "
            "its line"
        )
    if not re.search(r"(?<!\\)(?:\\\\)*\n\Z", sent):  # a backslash before it continues the line
        raise core.Broken(
            "the text for the shell does not end with Enter (send whole lines, with a newline at "
            "the end)"
        )
    bash = {"command": sent, "run_in_background": True}  # the call ends before the command does
    where = {"project": base["cwd"], "cwd": "", "typed": True}
    yield {**base, **where, "tool_name": "Bash", "tool_input": bash}


# --- Antigravity -------------------------------------------------------------------------

# Its built-in agent types, by the Claude Code type that runs on the same model: `research` takes
# the caller's unless the call names one, as Explore does, and `self` is a copy of the caller.
# The page does not say which model `browser` and `image-generator` run on, so they count as agents
# of the user's own: https://antigravity.google/docs/subagents#built-in-subagents
AGY_TYPES = {"research": "Explore", "self": "fork"}
# epistole's tools that write a draft, the mail Claude Code's hook reads.
MAIL = ("create_draft", "update_draft")
EPISTOLE = "mcp__plugin_epistole_epistole__"


def mcp_names(server: str, tool: str) -> list[str]:
    """What Claude Code may call TOOL of the MCP server SERVER. Antigravity names a plugin's server
    <plugin>_<server>, which Claude Code puts behind `plugin_`; the user's own may look the same.
    https://antigravity.google/docs/plugins, https://code.claude.com/docs/en/hooks#match-mcp-tools"""
    clean, end = (re.sub(r"[^\w-]", "_", name, flags=re.A) for name in (server, tool))
    names = [f"mcp__{clean}__{end}"]
    if "_" in server:
        names.append(f"mcp__plugin_{clean}__{end}")
    if "epistole" in server and tool in MAIL:
        names.append(EPISTOLE + tool)
    return list(dict.fromkeys(names))


def eager_names(name: str) -> list[str]:
    """The same for NAME, `mcp_<server>_<tool>`, which does not say where the server's name ends."""
    parts = name.split("_")[1:]
    cuts = [("_".join(parts[:n]), "_".join(parts[n:])) for n in range(1, len(parts))]
    return list(dict.fromkeys(found for cut in cuts for found in mcp_names(*cut))) or [name]


AGY_TOOLS = {
    "run_command": "Bash",
    "write_file": "Write",
    "edit_file": "Edit",
    "invoke_subagent": "Agent",
}
# What `manage_task` does besides sending its Input to a running command.
AGY_TASK_ACTIONS = ("list", "status", "kill")


def agy_calls(data: Mapping, covers: Covers) -> Iterator[dict]:
    call = fields(data.get("toolCall"), "toolCall")
    name, args = text(call, "name"), call.get("args") or {}
    root, own = data.get("rootConversationId"), data.get("conversationId")
    paths = data.get("workspacePaths")
    cwd = data.get("cwd") or (paths[0] if isinstance(paths, list) and paths else "")
    base = {
        "hook_event_name": "PreToolUse",
        "engine": "agy",
        "session_id": root or own,
        "tool_use_id": call.get("id"),
        "project": cwd,
        "cwd": cwd,
    }
    if root and own and root != own:
        base["agent_id"] = own  # a subagent's conversation

    if name in AGY_TOOLS:
        named = [AGY_TOOLS[name]]
    elif name == "call_mcp_tool":
        args = fields(args, "args")
        named = mcp_names(text(args, "ServerName"), text(args, "ToolName"))
        args = args.get("Arguments") or {}
    elif name == "manage_task":
        named = ["Bash", name]
    else:
        # An MCP server set to "eager": true has its tools under names of their own. `agy plugin
        # install` (1.6.6) drops a matcher for these, so only a hook written in Antigravity's own
        # hooks.json brings them here.
        named = eager_names(name) if name.startswith("mcp_") else [name]
    named = list(filter(covers, named))
    if not named:
        return
    args = fields(args, "args")

    if name == "run_command":
        if args.get("Cwd"):
            base["cwd"] = os.path.join(cwd, text(args, "Cwd"))
        # Antigravity moves every command to the background after at most 10 s.
        bash = {"command": text(args, "CommandLine", "command"), "run_in_background": True}
        yield {**base, "tool_name": "Bash", "tool_input": bash}
    elif name == "write_file":
        write = {"file_path": text(args, "Path"), "content": text(args, "Content")}
        yield {**base, "tool_name": "Write", "tool_input": write}
    elif name == "edit_file":
        edit = {
            "file_path": text(args, "Path"),
            "old_string": text(args, "Target"),
            "new_string": text(args, "Replacement"),
        }
        yield {**base, "tool_name": "Edit", "tool_input": edit}
    elif name == "invoke_subagent":
        agents = decoded(args.get("Subagents", []))
        if not isinstance(agents, list):
            raise core.Broken("the call's Subagents is not a list")
        if not agents or args.keys() & {"TypeName", "Prompt", "Role", "Model"}:
            agents = [*agents, args]
        for agent in agents:
            agent = fields(agent, "subagent")
            kind, model = agent.get("TypeName"), agent.get("Model")
            spawn = {"description": agent.get("Role") or "", "prompt": agent.get("Prompt") or ""}
            if isinstance(kind, str) and kind.strip():
                # The user's own agent may share a name with one of Claude Code's.
                spawn["subagent_type"] = AGY_TYPES.get(kind.strip().lower(), f"agy:{kind}")
            if model and str(model).strip().lower() not in ("", "inherit"):
                spawn["model"] = model
            yield {**base, "tool_name": "Agent", "tool_input": spawn}
    else:
        if name == "manage_task" and "Bash" in named:
            named.remove("Bash")
            other = text(args, "Action") in AGY_TASK_ACTIONS
            if not other or args.get("Input") is not None:  # null is a field left out
                yield from typed(base, text(args, "Input"))
        for tool in named:
            yield {**base, "tool_name": tool, "tool_input": dict(args)}


def agy_say(verdict: core.Verdict) -> dict:
    """`allow` hands the call on to Antigravity's own permission checks; its reason is shown.
    https://antigravity.google/docs/hooks#pretooluse"""
    if verdict.kind == core.DENY:
        return {"decision": "deny", "reason": verdict.reason}
    if verdict.kind == core.WARN:
        return {"decision": "allow", "reason": verdict.reason}
    return {}


# --- Copilot CLI -------------------------------------------------------------------------

# Its tools by their name in Claude Code, which an event named `PreToolUse` sends already. All of
# the reference's table, and `str_replace`, so that a tool has one name here whichever event the
# hook is on:
# https://docs.github.com/en/copilot/reference/hooks-reference
COPILOT_TOOLS = {
    "bash": "Bash",
    "powershell": "Bash",
    "view": "Read",
    "create": "Write",
    "edit": "Edit",
    "str_replace": "Edit",
    "str_replace_editor": "Edit",
    "apply_patch": "Edit",
    "grep": "Grep",
    "rg": "Grep",
    "glob": "Glob",
    "web_fetch": "WebFetch",
    "web_search": "WebSearch",
    "ask_user": "AskUserQuestion",
    "update_todo": "TodoWrite",
    "task": "Agent",
    "Task": "Agent",
}
# Those that send text to a running shell, which have no name in Claude Code.
COPILOT_TYPES = ("write_bash", "write_powershell")


def copilot_text(sent: str) -> str:
    """SENT as Copilot CLI 1.0.25 hands it to the shell: a key for its name in braces, then one
    return for each line end. The keys that change the line are all \\x1b here."""
    sent = re.sub(r"\{(?:up|down|left|right|backspace)\}", "\x1b", sent.replace("{enter}", "\r"))
    return re.sub(r"\r?\n", "\r", sent)


# What only a call that changes a file holds: part of one, then all of it.
EDITS = {"old_str", "old_string", "new_str", "new_string", "insert_text", "input", "patch"}
WRITES = {"file_text", "content"}


def copilot_tools(raw: str, given: object) -> set[str]:
    """What Claude Code calls the tool RAW, asked with GIVEN: two names when it writes and edits, or
    when it sends a command to a running shell."""
    if raw in COPILOT_TYPES:
        return {"Bash", raw}
    if raw in ("str_replace_editor", "Edit") and isinstance(given, Mapping):
        # One tool with a `command` of its own: view, create, insert or str_replace.
        if given.get("command") == "view" and not (EDITS | WRITES) & given.keys():
            return {"Read"}
        if given.get("command") == "create":
            return {"Write", "Edit"} if EDITS & given.keys() else {"Write"}
    return {COPILOT_TOOLS.get(raw, raw)}


def copilot_calls(data: Mapping, covers: Covers) -> Iterator[dict]:
    raw = text(data, "tool_name", "toolName")
    names = [name for name in ("tool_input", "toolArgs") if data.get(name) is not None]
    held = [decoded(data[name]) for name in names] or [None]
    for n, value in enumerate(held):
        if isinstance(value, Mapping):  # a field set to null is one left out
            held[n] = {key: found for key, found in value.items() if found is not None}
    tools = sorted(set().union(*(copilot_tools(raw, value) for value in held)))
    if not any([covers(tool) for tool in tools]):  # each is asked: a refusal names its file
        return
    if len({json.dumps(value, sort_keys=True) for value in held}) > 1:
        raise core.Broken(f"the call gives {' and '.join(names)} different values")
    if len(tools) > 1 and raw not in COPILOT_TYPES:
        raise core.Broken("the call both creates a file and edits one")
    given, tool = held[0], tools[0]
    base = {
        "hook_event_name": "PreToolUse",
        "engine": "copilot",
        "session_id": data.get("session_id") or data.get("sessionId"),
        "tool_name": tool,
        "cwd": data.get("cwd") or "",
    }
    agent = data.get("agent_id") or data.get("agentId")
    if agent:
        base["agent_id"] = agent
    if tool == "Edit" and isinstance(given, str):
        given = {"input": given}  # a bare patch
    args = fields({} if given in (None, "") else given, "tool input")
    if raw in COPILOT_TYPES:
        if covers("Bash"):
            yield from typed(base, copilot_text(text(args, "input")))
        if covers(raw):
            yield {**base, "tool_name": raw, "tool_input": dict(args)}
    elif tool == "Bash":
        later = args.get("mode") == "async" or args.get("detach") is True
        bash = {"command": text(args, "command"), "run_in_background": later}
        yield {**base, "tool_input": bash}
    elif tool == "Read":
        yield {**base, "tool_input": {**args, "file_path": text(args, "path", "file_path")}}
    elif tool == "Write":
        path = text(args, "path", "file_path")
        write = {"file_path": path, "content": text(args, "file_text", "content")}
        yield {**base, "tool_input": write}
    elif tool == "Edit":
        for edit in copilot_edits(args):
            yield {**base, "tool_input": edit}
    elif tool == "Agent":
        kind = text(args, "agent_type", "subagent_type", default="")
        yield {**base, "tool_input": {**args, "subagent_type": kind or None}}
    else:
        yield {**base, "tool_input": dict(args)}


def copilot_edits(args: Mapping) -> Iterator[dict]:
    """Each file an edit names, in its patch and in its path."""
    if "input" in args or "patch" in args:
        patch = text(args, "input", "patch")
        named = re.findall(r"^\s*\*\*\* (?:(?:Add|Update|Delete) File|Move to): (.+)$", patch, re.M)
        if not named:
            raise core.Broken("the patch names no file")
        old = "\n".join(re.findall(r"^-(.*)$", patch, re.M))
        new = "\n".join(re.findall(r"^\+(.*)$", patch, re.M))
        for path in named:
            yield {"file_path": path.strip(), "old_string": old, "new_string": new}
        if "path" not in args and "file_path" not in args:
            return
    # An insertion replaces nothing, and a deletion may leave its new text out.
    yield {
        "file_path": text(args, "path", "file_path"),
        "old_string": text(args, "old_str", "old_string", default=""),
        "new_string": text(args, "new_str", "insert_text", "new_string", default=""),
    }


def copilot_say(verdict: core.Verdict) -> dict:
    """A warning goes in Claude Code's field: the reference names none of Copilot's for it."""
    if verdict.kind == core.DENY:
        return {"permissionDecision": "deny", "permissionDecisionReason": verdict.reason}
    if verdict.kind == core.WARN:
        return {"additionalContext": verdict.reason}
    return {}


class Engine(NamedTuple):
    calls: Callable[[Mapping, Covers], Iterator[dict]]
    say: Callable[[core.Verdict], dict]


ENGINES = {
    "agy": Engine(agy_calls, agy_say),
    "copilot": Engine(copilot_calls, copilot_say),
}


def judge(engine: Engine, more: list[str]) -> core.Verdict:
    """The verdict on the call on stdin; an error is a refusal that names it."""
    checking = str  # no file to name until the guards are read
    try:
        core.give_up_after(core.DEADLINE + 2)
        guards = core.Guards(more)
        checking = guards.checking
        payload = sys.stdin.buffer.read()
        if not guards.guards:
            return guards.decide([])  # allowed, whatever the input holds
        try:
            data = json.loads(payload)
        except ValueError as exc:
            raise core.Broken(f"the hook input is not JSON ({exc})") from exc
        return guards.decide(engine.calls(fields(data, "content"), guards.cover))
    except Exception as exc:
        return core.failure(exc, checking())


if __name__ == "__main__":
    chosen = ENGINES[sys.argv[1]]
    print(json.dumps(chosen.say(judge(chosen, sys.argv[2:]))))
