"""One set of guards for every engine: the calls the doctor probes each phylax guard with, sent
through Claude Code's hooks and through each other engine's hook entry, must get one verdict with
one reason. The options come from the settings file Claude Code saves.

Antigravity's payloads follow the ones recorded in fixtures/engines from agy 1.6.5. Copilot CLI's
follow its hooks reference only: https://docs.github.com/en/copilot/reference/hooks-reference
"""

from __future__ import annotations

import itertools
import json
import os
import pathlib
import re
import shutil
import signal
import subprocess
import time
import unicodedata
from collections.abc import Iterable

import pytest
from conftest import HOOK_PYTHON, _load, hook_events, load_phylax_hooks, stub_dir

ROOT = pathlib.Path(__file__).resolve().parent.parent
PHYLAX = ROOT / "plugins" / "phylax"
FIXTURES = pathlib.Path(__file__).resolve().parent / "fixtures" / "engines"
ENTRY = {"agy": "run_command", "copilot": "bash"}  # a tool name in each engine's own matcher
SKIP, SKIP_WHY = "block_skipped_hooks", "git hooks"
BAD, GOOD = "git commit --no-verify -m x", "git commit -m 'no --no-verify'"


@pytest.fixture
def probes(monkeypatch, python_path):
    """The setup doctor's calls and its way of asking Claude Code's hooks."""
    monkeypatch.setenv("PATH", python_path)
    return _load("phylax_setup_doctor", PHYLAX / "skills/setup/scripts/doctor.py").probes


@pytest.fixture
def no_settings(monkeypatch, tmp_path):
    """A home with no settings: the core reads the user's, and a guard switched on there is not
    this suite's."""
    monkeypatch.setenv("HOME", str(tmp_path / "nobody"))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)


@pytest.fixture
def core(monkeypatch, no_settings):
    return load_phylax_hooks(monkeypatch, "guard_core")[0]


@pytest.fixture
def engine(monkeypatch, no_settings):
    return load_phylax_hooks(monkeypatch, "engine_guard")[0]


# --- a call as each engine sends it ------------------------------------------------------


EVENT = {"hookEventName": "PreToolUse"}  # what a hook's own output has to name
NO_ARGS = "the hook input's args is not an object"
ASKS = json.dumps({"hookSpecificOutput": {**EVENT, "permissionDecision": "ask"}})


def recorded(name: str) -> dict:
    return json.loads((FIXTURES / f"agy-{name}.json").read_text())


# The tools that send text to a running shell. Antigravity's does other things too.
TYPES = {"agy": ["manage_task"], "copilot": ["write_bash", "write_powershell"]}


def typed(name: str, text: object, cwd: pathlib.Path, tool: str = "") -> dict:
    """TEXT sent to a running shell, as engine NAME hands it to a hook."""
    tool = tool or TYPES[name][0]
    if name == "agy":
        data = recorded(tool)
        data["toolCall"]["args"]["Input"] = text
        return data | {"cwd": str(cwd), "workspacePaths": [str(cwd)]}
    data = json.loads((FIXTURES / "copilot-write_bash.json").read_text())
    args = data["toolArgs"] | {"input": text}
    return data | {"toolName": tool, "toolArgs": json.dumps(args), "cwd": str(cwd)}


def agy(tool: str, given: dict, cwd: pathlib.Path) -> dict:
    """A Claude Code call to TOOL as Antigravity sends it."""
    if tool == "Bash":
        data, args = recorded("run_command"), {"CommandLine": given["command"]}
    elif tool == "Agent":
        data = recorded("invoke_subagent")
        args = {"Prompt": given["prompt"], "Role": given["description"]}
        # Antigravity's built-in agent that runs on the caller's model.
        kind = {"general-purpose": "research"}.get(given["subagent_type"], given["subagent_type"])
        args |= {"TypeName": kind, "Model": given.get("model", "inherit")}
    else:
        data, args = recorded("run_command"), {"ServerName": "epistole", "Arguments": given}
        args["ToolName"] = tool.rsplit("__", 1)[1]
        data["toolCall"]["name"] = "call_mcp_tool"
    data["toolCall"]["args"] = args
    data |= {"cwd": str(cwd), "workspacePaths": [str(cwd)]}
    return data


def copilot(tool: str, given: dict, cwd: pathlib.Path) -> dict:
    names = {"Bash": "bash", "Agent": "task"}
    args = dict(given)
    if args.pop("run_in_background", False):
        args["mode"] = "async"
    if "subagent_type" in args:
        args["agent_type"] = args.pop("subagent_type")
    data = {"sessionId": "s", "timestamp": 1767000000000, "cwd": str(cwd)}
    return data | {"toolName": names.get(tool, tool), "toolArgs": json.dumps(args)}


SEND = {"agy": agy, "copilot": copilot}


def refused(said: tuple[str, str], says: str) -> None:
    """A refusal for the reason meant: a check that breaks refuses too, and must not pass as one."""
    assert said[0] == "deny" and says in said[1], said


def settings(
    home: pathlib.Path, *on: str, off: Iterable[str] = (), folder: str = ".claude"
) -> pathlib.Path:
    path = home / folder / "settings.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    options = {**dict.fromkeys(off, False), **dict.fromkeys(on, True)}
    path.write_text(json.dumps({"pluginConfigs": {"phylax@techne": {"options": options}}}))
    return path


def command_of(name: str, plugin: pathlib.Path = PHYLAX) -> str:
    """The command hooks.json registers for engine NAME, with its plugin folder filled in."""
    (hook,) = [
        hook
        for group in hook_events("phylax")["PreToolUse"]
        if ENTRY[name] in group["matcher"].split("|")
        for hook in group["hooks"]
    ]
    return hook["command"].replace("${CLAUDE_PLUGIN_ROOT}", str(plugin))


@pytest.fixture
def python_path(tmp_path):
    """A PATH whose python3 is the one the hooks are tested on."""
    folder = tmp_path / "python-bin"
    folder.mkdir()
    (folder / "python3").write_text(f'#!/bin/sh\nexec "{HOOK_PYTHON}" "$@"\n')
    (folder / "python3").chmod(0o755)
    return f"{folder}:{os.environ['PATH']}"


@pytest.fixture
def world(tmp_path, python_path):
    """Runs an engine's own hook command on a payload, with a home of its own."""

    class World:
        def __init__(self) -> None:
            self.home, self.repo = tmp_path / "home", tmp_path / "repo"
            self.home.mkdir()
            subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
            drop = ("CLAUDE_", "PHYLAX_")
            self.env = {k: v for k, v in os.environ.items() if not k.startswith(drop)}
            self.env.update(HOME=str(self.home), PATH=python_path)
            self.env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")

        def hook(self, name, payload, command=None, cwd=None, **env):
            text = payload if isinstance(payload, str) else json.dumps(payload)
            done = subprocess.run(
                ["sh", "-c", command or command_of(name)],
                input=text,
                capture_output=True,
                text=True,
                env={**self.env, **env},
                cwd=cwd,
                timeout=60,
            )
            assert done.returncode == 0, done.stderr
            return said(name, json.loads(done.stdout))

        def bash(self, name, command, **env):
            return self.hook(name, SEND[name]("Bash", {"command": command}, self.repo), **env)

    return World()


def said(name: str, out: dict) -> tuple[str, str]:
    """An engine's reading of OUT, which must hold exactly the fields of one of its answers."""
    if out == {}:
        return "allow", ""
    if name == "agy":
        assert out.keys() == {"decision", "reason"} and out["decision"] in ("allow", "deny")
        return ("warn" if out["decision"] == "allow" else "deny"), out["reason"]
    if "additionalContext" in out:
        assert out.keys() == {"additionalContext"}
        return "warn", out["additionalContext"]
    assert out.keys() == {"permissionDecision", "permissionDecisionReason"}
    assert out["permissionDecision"] == "deny"
    return "deny", out["permissionDecisionReason"]


# --- the case table ----------------------------------------------------------------------


def guard_options() -> list[str]:
    """Each option that a refusing PreToolUse hook reads, from guards.json itself: a new guard
    without a case in the doctor's PROBES fails the test below."""
    manifest = json.loads((PHYLAX / ".claude-plugin" / "plugin.json").read_text())
    groups = json.loads((PHYLAX / "hooks" / "guards.json").read_text())["hooks"]["PreToolUse"]
    text = " ".join(h["command"] for g in groups for h in g["hooks"] if "onFailure" in h)
    return [key for key in manifest["userConfig"] if f"PLUGIN_OPTION_{key.upper()}" in text]


@pytest.mark.parametrize("name", ENTRY)
@pytest.mark.parametrize("option", guard_options())
def test_every_engine_gets_claude_codes_verdict_and_reason(tmp_path, world, probes, option, name):
    settings(world.home, option)
    kinds = {probes.PASS: "allow", probes.DENY: "deny", probes.WARN: "warn"}
    cases = [c for c in probes.PROBES[option](tmp_path / "calls", {}) if c.event == "PreToolUse"]
    assert {c.want for c in cases} in ({"pass", "deny"}, {"pass", "warn"}), "a case each way"
    for n, case in enumerate(cases):
        claude = probes.ask(case, option, {}, PHYLAX, probes.load_hooks(PHYLAX), tmp_path / str(n))
        assert claude.kind == case.want, claude
        got = world.hook(name, SEND[name](case.tool, dict(case.tool_input), case.cwd))
        if got[1] != claude.text:  # a reason may name the time, and the minute may have passed
            claude = probes.ask(
                case, option, {}, PHYLAX, probes.load_hooks(PHYLAX), tmp_path / f"{n}-again"
            )
        assert got == (kinds[claude.kind], claude.text), case.what
        assert case.says in got[1]


@pytest.fixture(autouse=True)
def _calls_folder(tmp_path):
    (tmp_path / "calls").mkdir()


@pytest.mark.parametrize("name", ENTRY)
def test_with_every_option_off_nothing_is_said(world, name):
    assert world.bash(name, BAD) == ("allow", "")  # no settings file at all
    settings(world.home, off=guard_options())
    assert world.bash(name, BAD) == ("allow", "")


def test_two_refusals_are_both_said_and_beat_a_warning(core):
    verdict = core.Verdict
    said = [verdict("warn", "w"), verdict("deny", "a"), verdict("deny", "b"), verdict("deny", "a")]
    assert core.combine(said) == ("deny", "a\nb")
    assert core.combine([*said[:1], verdict("allow")]) == ("warn", "w")
    assert core.combine([]) == ("allow", "")


# --- the options -------------------------------------------------------------------------


def test_an_inherited_environment_neither_turns_a_guard_on_nor_off(world):
    settings(world.home, SKIP)
    off = {"CLAUDE_PLUGIN_OPTION_BLOCK_SKIPPED_HOOKS": "false", "PHYLAX_GUARD_CHECKED": "call_1"}
    kind, why = world.bash("agy", BAD, **off)
    assert kind == "deny" and SKIP_WHY in why
    on = {"CLAUDE_PLUGIN_OPTION_BLOCK_COMMITS_MD": "true"}
    assert world.bash("agy", "git add COMMITS.md", **on) == ("allow", "")


def test_an_option_on_in_either_settings_file_is_on(world):
    other = {"CLAUDE_CONFIG_DIR": str(world.home / "other")}
    settings(world.home, SKIP)
    settings(world.home, off=[SKIP], folder="other")
    refused(world.bash("agy", BAD, **other), SKIP_WHY)
    settings(world.home, off=[SKIP])
    settings(world.home, SKIP, folder="other")
    refused(world.bash("agy", BAD, **other), SKIP_WHY)
    assert world.bash("agy", BAD) == ("allow", "")


@pytest.mark.parametrize(
    ("config", "want"),
    [
        ({"pluginConfigs": {"phylax@fork": {"options": {SKIP: True}}}}, "true"),
        ({"pluginConfigs": {"phylax@techne": {"options": {SKIP: "true"}}}}, "true"),
        ({"pluginConfigs": {"phylax2@techne": {"options": {SKIP: True}}}}, "false"),
        ({"pluginConfigs": {"phylax@techne": {}}}, "false"),
        ({"pluginConfigs": None}, "false"),
        ({}, "false"),
        (
            {
                "pluginConfigs": {"phylax@techne": {"options": {SKIP: True}}},
                "enabledPlugins": {"phylax@techne": False},
            },
            "false",
        ),
    ],
)
def test_saved_options_read_claude_codes_settings(core, monkeypatch, tmp_path, config, want):
    path = tmp_path / ".claude" / "settings.json"
    path.parent.mkdir()
    path.write_text(json.dumps(config))
    monkeypatch.setenv("HOME", str(tmp_path))
    options = core.saved_options()
    assert options[SKIP] == want
    manifest = json.loads((PHYLAX / ".claude-plugin" / "plugin.json").read_text())
    assert options.keys() == manifest["userConfig"].keys()
    # an option nobody saved has the manifest's default, as Claude Code gives it
    assert options["budget_mode"] == core.exported(manifest["userConfig"]["budget_mode"]["default"])


@pytest.mark.parametrize(
    "text", ["{", "[]", '{"pluginConfigs": [1]}', '{"pluginConfigs": {"phylax@x": 1}}']
)
@pytest.mark.parametrize("name", ENTRY)
def test_settings_that_cannot_be_read_refuse_and_name_the_file(world, text, name):
    path = settings(world.home)
    path.write_text(text)
    kind, why = world.bash(name, GOOD)
    assert kind == "deny" and str(path) in why and "it was not run" in why


# --- what an engine sends ----------------------------------------------------------------


def calls(engine, name: str, data: dict) -> list[dict]:
    return list(engine.ENGINES[name].calls(data, lambda tool: True))


def test_the_recorded_antigravity_calls_in_phylaxs_form(engine):
    base = {
        "hook_event_name": "PreToolUse",
        "engine": "agy",
        "session_id": "00000000-0000-4000-8000-000000000001",
        "tool_use_id": "call_1",
        "project": "/work/repo",
        "cwd": "/work/repo",
    }
    want = {
        "run_command": (
            "Bash",
            {"command": "cd /work/repo && echo one", "run_in_background": True},
        ),
        "write_file": ("Write", {"file_path": "/work/repo/new.txt", "content": "hi"}),
        "edit_file": (
            "Edit",
            {"file_path": "/work/repo/new.txt", "old_string": "hi", "new_string": "ho"},
        ),
        "invoke_subagent": (
            "Agent",
            {"description": "Greeter", "prompt": "say hi", "subagent_type": "Explore"},
        ),
    }
    marked = {p.name for p in FIXTURES.glob("*") if "source" in json.loads(p.read_text())}
    assert marked == {"agy-manage_task.json", "copilot-write_bash.json"}  # nobody recorded these
    assert {p.name for p in FIXTURES.glob("*")} - marked == {f"agy-{tool}.json" for tool in want}
    for name, (tool, given) in want.items():
        (call,) = calls(engine, "agy", recorded(name))
        assert call == {**base, "tool_name": tool, "tool_input": given}


def test_antigravitys_folder_subagent_and_list_of_agents(engine):
    data = recorded("run_command")
    data["toolCall"]["args"]["Cwd"] = "sub"
    data["conversationId"] = "child"
    (call,) = calls(engine, "agy", data)
    assert call["cwd"] == "/work/repo/sub" and call["agent_id"] == "child"
    data["toolCall"]["args"]["Cwd"] = "/other"
    assert calls(engine, "agy", data)[0]["cwd"] == "/other"
    del data["cwd"], data["toolCall"]["args"]["Cwd"]
    data["workspacePaths"] = ["/first", "/second"]
    assert calls(engine, "agy", data)[0]["cwd"] == "/first"
    data = recorded("invoke_subagent")
    one = data["toolCall"]["args"]
    data["toolCall"]["args"] = {
        "Subagents": [{**one, "Model": "flash"}, {**one, "TypeName": "self"}]
    }
    first, second = (call["tool_input"] for call in calls(engine, "agy", data))
    assert first["model"] == "flash" and "model" not in second
    assert second["subagent_type"] == "fork"


def test_one_agent_of_several_without_a_model_refuses_the_call(world):
    settings(world.home, "require_subagent_model")
    data = recorded("invoke_subagent")
    one = {**data["toolCall"]["args"], "Model": "flash"}
    data["toolCall"]["args"] = {"Subagents": [one, one]}
    assert world.hook("agy", data) == ("allow", "")
    for no_model in ("inherit", " Inherit ", " "):
        data["toolCall"]["args"]["Subagents"][1] = {**one, "Model": no_model}
        refused(world.hook("agy", data), "names no model")


def test_any_field_of_an_agent_beside_a_list_is_one_more_agent(engine):
    data = recorded("invoke_subagent")
    one = {"Model": "flash", "Prompt": "p", "Role": "r"}
    for field in ("TypeName", "Prompt", "Role", "Model"):
        data["toolCall"]["args"] = {"Subagents": [one], field: "x"}
        assert len(calls(engine, "agy", data)) == 2, field
    data["toolCall"]["args"] = {"Subagents": [one], "toolSummary": "x"}
    (call,) = calls(engine, "agy", data)
    assert call["tool_input"] == {"description": "r", "prompt": "p", "model": "flash"}
    for model in ("", " ", "Inherit"):
        data["toolCall"]["args"] = {"Model": model}
        assert calls(engine, "agy", data)[0]["tool_input"] == {"description": "", "prompt": ""}


def test_the_first_of_several_agents_is_checked_too(world):
    settings(world.home, "require_subagent_model")
    data = recorded("invoke_subagent")
    data["toolCall"]["args"] = {"Subagents": [{"Prompt": "p"}, {"Prompt": "p", "Model": "flash"}]}
    refused(world.hook("agy", data), "names no model")


@pytest.mark.parametrize(
    ("name", "args", "says"),
    [
        ("run_command", 3, NO_ARGS),
        ("call_mcp_tool", 3, NO_ARGS),
        ("call_mcp_tool", {"ServerName": "s", "ToolName": "t", "Arguments": 3}, NO_ARGS),
        ("other", [1], NO_ARGS),
        ("run_command", {"CommandLine": 3}, "the call's CommandLine is not text"),
        ("invoke_subagent", {"Subagents": 3}, "the call's Subagents is not a list"),
        ("invoke_subagent", {"Subagents": [3]}, "the hook input's subagent is not an object"),
        (
            "run_command",
            {"CommandLine": "a", "command": "b"},
            "the call gives CommandLine and command different values",
        ),
    ],
)
def test_an_antigravity_call_that_cannot_be_read_says_what(engine, name, args, says):
    with pytest.raises(engine.core.Broken) as broken:
        named(engine, name, args)
    assert str(broken.value) == says


def test_an_antigravity_call_keeps_its_folder_and_session(engine):
    data = recorded("run_command")
    data["toolCall"]["args"] = {"command": "ls"}  # the name Claude Code uses
    data |= {"cwd": "/one", "workspacePaths": ["/two"]}
    del data["rootConversationId"]
    (call,) = calls(engine, "agy", data)
    assert call["tool_input"]["command"] == "ls" and "agent_id" not in call
    assert (call["cwd"], call["session_id"]) == ("/one", data["conversationId"])
    del data["cwd"]
    assert calls(engine, "agy", data)[0]["cwd"] == "/two"
    assert named(engine, "a_tool_of_tomorrow", {"x": 1}) == [("a_tool_of_tomorrow", {"x": 1})]


def test_a_copilot_write_by_claude_codes_names_reads_the_same(engine):
    args = {"file_path": "a", "content": "t"}
    (call,) = calls(engine, "copilot", {"tool_name": "Write", "tool_input": args})
    assert call["tool_input"] == args
    with pytest.raises(engine.core.Broken, match=r"^the hook input's tool input is not an object$"):
        calls(engine, "copilot", {"tool_name": "Write", "tool_input": 3})


def test_a_built_in_agent_is_known_however_it_is_written(engine):
    data = recorded("invoke_subagent")
    for name, want in (
        ("Research", "Explore"),
        (" SELF ", "fork"),
        ("Mine", "agy:Mine"),
        (" ", None),
    ):
        data["toolCall"]["args"] = {"TypeName": name, "Prompt": "p"}
        (call,) = calls(engine, "agy", data)
        assert call["tool_input"].get("subagent_type") == want


def test_only_an_engines_own_agents_decide_a_subagents_model(world):
    """Claude Code's agent files name models; no other engine runs those agents."""
    settings(world.home, "require_subagent_model")
    folder = world.home / ".claude" / "agents"
    folder.mkdir(parents=True)
    (folder / "e.md").write_text("---\nname: Explore\ndescription: d\nmodel: haiku\n---\n")
    data = recorded("invoke_subagent")
    refused(world.hook("agy", data), "names no model")
    for kind in ("Plan", "mine"):  # the user's own agent, whose file names its model
        data["toolCall"]["args"]["TypeName"] = kind
        assert world.hook("agy", data) == ("allow", "")


PATCH = "*** Begin Patch\n*** Update File: a.py\n*** Move to: b.py\n@@\n-old\n+new\n*** End Patch"


@pytest.mark.parametrize(
    ("tool", "args", "want"),
    [
        ("bash", {"command": "ls"}, {"command": "ls", "run_in_background": False}),
        ("powershell", {"command": "ls"}, {"command": "ls", "run_in_background": False}),
        ("bash", {"command": "ls", "mode": "async"}, {"command": "ls", "run_in_background": True}),
        ("bash", {"command": "ls", "detach": True}, {"command": "ls", "run_in_background": True}),
        ("create", {"path": "a", "file_text": "t"}, {"file_path": "a", "content": "t"}),
        (
            "edit",
            {"path": "a", "old_str": "x", "new_str": "y"},
            {"file_path": "a", "old_string": "x", "new_string": "y"},
        ),
        (
            "edit",
            {"path": "a", "old_str": "*** Begin Patch"},
            {"file_path": "a", "old_string": "*** Begin Patch", "new_string": ""},
        ),
        (
            "str_replace_editor",
            {"command": "insert", "path": "a", "insert_line": 1, "new_str": "y"},
            {"file_path": "a", "old_string": "", "new_string": "y"},
        ),
        ("task", {"agent_type": "a"}, {"agent_type": "a", "subagent_type": "a"}),
    ],
)
def test_copilots_two_payload_forms_read_the_same(engine, tool, args, want):
    camel = {"sessionId": "s", "cwd": "/w", "agentId": "a", "toolName": tool}
    pascal = {"session_id": "s", "cwd": "/w", "agent_id": "a", "tool_name": tool}
    forms = [
        {**camel, "toolArgs": json.dumps(args)},
        {**camel, "toolArgs": args},
        {**pascal, "tool_input": args},
        {**pascal, "tool_name": engine.COPILOT_TOOLS[tool], "tool_input": args},
    ]
    for data in forms:
        (call,) = calls(engine, "copilot", data)
        assert call["tool_input"] == want
        assert (call["session_id"], call["agent_id"], call["cwd"]) == ("s", "a", "/w")
        assert call["tool_name"] == engine.COPILOT_TOOLS[tool] and call["engine"] == "copilot"


def test_copilots_editor_tool_goes_by_its_command(engine):
    def sent(**args):
        return calls(engine, "copilot", {"toolName": "str_replace_editor", "toolArgs": args})

    (made,) = sent(command="create", path="a", file_text="t")
    assert (made["tool_name"], made["tool_input"]) == ("Write", {"file_path": "a", "content": "t"})
    (edit,) = sent(command="str_replace", path="a", old_str="x", new_str="y")
    assert edit["tool_name"] == "Edit" and edit["tool_input"]["old_string"] == "x"
    (seen,) = sent(command="view", path="a")
    assert (seen["tool_name"], seen["tool_input"]["file_path"]) == ("Read", "a")


@pytest.mark.parametrize(
    "given",
    [PATCH, json.dumps(PATCH), {"input": PATCH}, {"patch": PATCH}, json.dumps({"input": PATCH})],
)
def test_a_copilot_patch_is_an_edit_of_each_file_it_names(engine, given):
    data = {"toolName": "apply_patch", "toolArgs": given, "cwd": "/w"}
    found = [call["tool_input"] for call in calls(engine, "copilot", data)]
    assert [edit["file_path"] for edit in found] == ["a.py", "b.py"]
    assert {(edit["old_string"], edit["new_string"]) for edit in found} == {("old", "new")}


NAMED = {"Bash": "command", "Agent": "subagent_type", "Write": "file_path", "Edit": "file_path"}
GIVEN = {
    "bash": {"command": "guarded"},
    "task": {"agent_type": "guarded"},
    "create": {"path": "guarded", "file_text": "t"},
    "edit": {"path": "guarded", "old_str": "x", "new_str": "y"},
    "str_replace_editor": {"command": "str_replace", "path": "guarded", "old_str": "x"},
    "apply_patch": {"input": PATCH.replace("a.py", "guarded")},
}
OTHER = {"file_path": "/free", "path": "/free", "content": "t", "old_string": "", "patch": PATCH}
OTHER |= {"input": " *** Update File: /free", "subagent_type": "free", "agent_type": "free"}


@pytest.mark.parametrize(
    ("tool", "extra"),
    [
        (tool, extra)
        for tool in GIVEN
        for extra in [*OTHER, "view", "create"]
        # Bash's command is the call itself, so it can hold no second one.
        if not (tool == "bash" and extra in ("view", "create"))
    ],
)
def test_no_second_field_hides_what_a_copilot_call_names(engine, tool, extra):
    """The guards see the thing the engine acts on, or the call cannot be read."""
    more = {"command": extra} if extra in ("view", "create") else {extra: OTHER[extra]}
    for name in (tool, engine.COPILOT_TOOLS[tool]):
        try:
            found = calls(engine, "copilot", {"toolName": name, "toolArgs": more | GIVEN[tool]})
        except engine.core.Broken:
            continue
        assert "guarded" in [c["tool_input"].get(NAMED[c["tool_name"]]) for c in found], name


@pytest.mark.parametrize(
    "more", [{"Subagents": []}, {"Subagents": "[]"}, {"Subagents": [{"Model": "flash"}]}]
)
def test_no_second_field_hides_an_antigravity_subagent(world, more):
    settings(world.home, "require_subagent_model")
    data = recorded("invoke_subagent")
    data["toolCall"]["args"] |= more
    refused(world.hook("agy", data), "names no model")
    data["toolCall"]["args"] = {"Subagents": []}
    refused(world.hook("agy", data), "names no model")
    data["toolCall"]["args"] |= {"Model": "flash", "Subagents": json.dumps([{"Model": "flash"}])}
    assert world.hook("agy", data) == ("allow", "")


def test_an_antigravity_mail_tool_called_by_its_own_name(world, probes):
    """A server set to `"eager": true` gives the model each tool by itself:
    https://antigravity.google/docs/hooks"""
    settings(world.home, "email_greeting")
    data = recorded("run_command")
    for tool, body, want in (
        ("mcp_epistole_epistole_create_draft", "Hi Sam", "deny"),
        ("mcp_epistole_epistole_update_draft", "Hi Sam", "deny"),
        ("mcp_epistole_epistole_create_draft", f"{probes.greeting_now('')} Sam,", "allow"),
    ):
        data["toolCall"] |= {"name": tool, "args": {"body": body}}
        assert world.hook("agy", data)[0] == want


def named(engine, name, args):
    data = recorded("run_command")
    data["toolCall"] = {"name": name, "args": args}
    return [(call["tool_name"], call["tool_input"]) for call in calls(engine, "agy", data)]


def test_an_mcp_tool_goes_by_its_name_in_claude_code(engine):
    mail = "mcp__plugin_epistole_epistole__create_draft"
    body = {"body": "Hi"}
    for server, tool, want in (
        ("other", "create_draft", ["mcp__other__create_draft"]),
        ("my server.x", "a-b", ["mcp__my_server_x__a-b"]),
        ("n\u00e9", "t", ["mcp__n___t"]),
        ("epistole", "search", ["mcp__epistole__search"]),
        ("epistole", "create_draft", ["mcp__epistole__create_draft", mail]),
        ("epistole_epistole", "create_draft", ["mcp__epistole_epistole__create_draft", mail]),
        ("git-hub_db", "q", ["mcp__git-hub_db__q", "mcp__plugin_git-hub_db__q"]),
    ):
        args = {"ServerName": server, "ToolName": tool, "Arguments": body}
        assert named(engine, "call_mcp_tool", args) == [(name, body) for name in want]
    eager = ["mcp__my__db_query", "mcp__my_db__query", "mcp__plugin_my_db__query"]
    assert named(engine, "mcp_my_db_query", body) == [(name, body) for name in eager]
    found = [name for name, _ in named(engine, "mcp_epistole_epistole_create_draft", body)]
    assert found.count(mail) == 1 and "mcp__epistole_epistole__create_draft" in found
    assert mail not in [name for name, _ in named(engine, "mcp_other_create_draft", body)]


@pytest.mark.parametrize(
    ("name", "args"),
    [
        ("run_command", {"CommandLine": "ls"}),
        ("write_file", {"Path": "a", "Content": "b"}),
        ("edit_file", {"Path": "a", "Target": "b", "Replacement": "c"}),
        ("invoke_subagent", {"TypeName": "research", "Prompt": "p"}),
        ("call_mcp_tool", {"ServerName": "github", "ToolName": "merge", "Arguments": {}}),
        ("mcp_github_merge", {}),
        ("mcp_x", {}),
        ("read_file", {"Path": "a"}),
        ("manage_task", {"Action": "list"}),
        ("manage_task", {"Action": "send_input", "TaskId": "t", "Input": "ls\n"}),
        ("define_subagent", {}),
        ("a_tool_of_tomorrow", {"x": 1}),
    ],
)
def test_a_hook_for_every_tool_is_asked_about_every_antigravity_tool(world, tmp_path, name, args):
    data = recorded("run_command")
    data["toolCall"] = {"name": name, "args": args}
    asked = "echo asked >&2; exit 2"
    for matcher in (None, "", "*"):
        command = hooks_file(tmp_path, matcher, command=asked)
        assert world.hook("agy", data, command) == ("deny", "asked")
        command = hooks_file(tmp_path, matcher, command="exit 0")
        assert world.hook("agy", data, command) == ("allow", "")
    if "github" in str(data["toolCall"]):
        command = hooks_file(tmp_path, "mcp__github__merge", command=asked)
        assert world.hook("agy", data, command) == ("deny", "asked")
    command = hooks_file(tmp_path, "SomethingElse", command=asked)
    assert world.hook("agy", data, command) == ("allow", "")


@pytest.mark.parametrize(
    ("tool", "args"),
    [
        ("view", {"path": "a"}),
        ("str_replace_editor", {"command": "view", "path": "a"}),
        ("ask_user", None),
        ("ask_user", ""),
        ("write_bash", {"shellId": "s", "input": "ls\n"}),
        ("read_bash", {"shellId": "s", "delay": 5}),
        ("github-merge", {}),
    ],
)
def test_a_hook_for_every_tool_is_asked_about_copilots_others(world, tmp_path, tool, args):
    data = {"toolName": tool, "toolArgs": args, "cwd": str(world.repo)}
    for code, want in ((2, ("deny", "asked")), (0, ("allow", ""))):
        command = hooks_file(tmp_path, "*", command=f"echo asked >&2; exit {code}")
        assert world.hook("copilot", data, command.replace(" agy ", " copilot ")) == want


# The whole table of https://docs.github.com/en/copilot/reference/hooks-reference, by runtime name.
COPILOTS = {
    "bash powershell": ("Bash", {"command": "ls"}),
    "view": ("Read", {"path": "a"}),
    "create": ("Write", {"path": "a", "file_text": "t"}),
    "edit str_replace_editor apply_patch": ("Edit", {"path": "a", "old_str": "x"}),
    "grep rg": ("Grep", {"pattern": "p"}),
    "glob": ("Glob", {"pattern": "p"}),
    "web_fetch": ("WebFetch", {"url": "u"}),
    "web_search": ("WebSearch", {"query": "q"}),
    "ask_user": ("AskUserQuestion", {"question": "q"}),
    "update_todo": ("TodoWrite", {"todos": "t"}),
    "task": ("Agent", {"agent_type": "t"}),
}


@pytest.mark.parametrize(
    ("runtime", "claude", "args"),
    [(tool, name, args) for tools, (name, args) in COPILOTS.items() for tool in tools.split()],
)
def test_a_copilot_tool_has_one_name_in_both_event_forms(engine, core, runtime, claude, args):
    camel = {"toolName": runtime, "toolArgs": json.dumps(args), "cwd": "/w"}
    pascal = {"tool_name": claude, "tool_input": args, "cwd": "/w"}
    ((one,), (two,)) = (calls(engine, "copilot", data) for data in (camel, pascal))
    assert one == two and one["tool_name"] == claude
    if claude == "Read":
        assert one["tool_input"]["file_path"] == "a"
    for matcher, asked in ((claude, True), (runtime, False), ("*", True)):
        found = engine.ENGINES["copilot"].calls(camel, lambda t, m=matcher: core.matches(m, t))
        assert bool(list(found)) == asked


def test_a_hook_of_another_file_is_asked_whatever_options_it_mentions(world, tmp_path):
    command = 'echo "${CLAUDE_PLUGIN_OPTION_OF_MINE:-off}" >&2; exit 2'
    data = agy("Bash", {"command": "ls"}, world.repo)
    said = world.hook("agy", data, hooks_file(tmp_path, command=command))
    assert said == ("deny", "off")


@pytest.mark.parametrize(("name", "tool"), [("agy", "invoke_subagent"), ("copilot", "task")])
def test_a_hook_on_task_is_asked_about_a_subagent(world, tmp_path, name, tool):
    data = {"agy": recorded("invoke_subagent"), "copilot": {"toolName": tool, "toolArgs": {}}}
    command = hooks_file(tmp_path, "Task", command="echo asked >&2; exit 2")
    command = command.replace(" agy ", f" {name} ")
    assert world.hook(name, data[name], command) == ("deny", "asked")


@pytest.mark.parametrize(
    ("tool", "args", "want", "given"),
    [
        ("bash", {"command": "view"}, "Bash", {"command": "view", "run_in_background": False}),
        ("Task", {"subagent_type": "a"}, "Agent", {"subagent_type": "a"}),
        ("task", {}, "Agent", {"subagent_type": None}),
        ("task", {"agent_type": None}, "Agent", {"subagent_type": None}),
        (
            "str_replace",
            {"file_path": "a", "old_string": "x", "new_string": "y"},
            "Edit",
            {"file_path": "a", "old_string": "x", "new_string": "y"},
        ),
        (
            "edit",
            {"path": "a", "old_str": "x", "new_str": None},
            "Edit",
            {"file_path": "a", "old_string": "x", "new_string": ""},
        ),
        (
            "edit",
            {"path": "a", "insert_text": "y"},
            "Edit",
            {"file_path": "a", "old_string": "", "new_string": "y"},
        ),
        (
            "str_replace_editor",
            {"command": "create", "path": "a", "file_text": "t", "old_str": None, "new_str": None},
            "Write",
            {"file_path": "a", "content": "t"},
        ),
        (
            "create",
            {"path": "a", "file_text": ""},
            "Write",
            {"file_path": "a", "content": ""},
        ),
        (
            "str_replace_editor",
            {"command": "view", "path": "a", "file_text": "t"},
            "Edit",
            {"file_path": "a", "old_string": "", "new_string": ""},
        ),
    ],
)
def test_a_copilot_call_in_claude_codes_form(engine, tool, args, want, given):
    (call,) = calls(engine, "copilot", {"toolName": tool, "toolArgs": args, "cwd": "/w"})
    assert call == {
        "hook_event_name": "PreToolUse",
        "engine": "copilot",
        "session_id": None,
        "tool_name": want,
        "cwd": "/w",
        "tool_input": given,
    }


def test_a_copilot_call_without_a_folder_has_none(engine):
    (call,) = calls(engine, "copilot", {"toolName": "bash", "toolArgs": {"command": "ls"}})
    assert call["cwd"] == ""


def test_a_copilot_patch_gives_its_lines_and_the_file_beside_it(engine):
    patch = "*** Begin Patch\n*** Update File: a\n-one\n-two\n+three\n+four"
    for beside in ("path", "file_path"):
        args = {"input": patch, beside: "b", "old_str": "x"}
        found = calls(engine, "copilot", {"toolName": "edit", "toolArgs": args})
        assert [call["tool_input"] for call in found] == [
            {"file_path": "a", "old_string": "one\ntwo", "new_string": "three\nfour"},
            {"file_path": "b", "old_string": "x", "new_string": ""},
        ]


@pytest.mark.parametrize(
    ("payload", "says"),
    [
        ("{", "phylax: the hook input is not JSON (Expecting property name"),
        ("[]", "phylax: the hook input's content is not an object, so this call"),
    ],
)
def test_input_that_is_no_call_is_refused_in_these_words(world, payload, says):
    settings(world.home, SKIP)
    kind, why = world.hook("agy", payload)
    assert kind == "deny" and why.startswith(says)


def test_a_copilot_read_gives_its_path_once(engine):
    def read(**args):
        return calls(engine, "copilot", {"tool_name": "Read", "tool_input": args})

    (one,) = read(file_path="a", limit=3)
    assert one["tool_input"] == {"file_path": "a", "limit": 3}
    assert read(path="a", file_path="a")[0]["tool_input"]["file_path"] == "a"
    with pytest.raises(engine.core.Broken, match="path and file_path different values"):
        read(path="a", file_path="b")


@pytest.mark.parametrize("extra", ["old_str", "new_string", "insert_text", "input", "patch"])
def test_a_copilot_call_that_creates_and_edits_cannot_be_read(engine, extra):
    args = {"command": "create", "path": "a", "file_text": "t"}
    for data in (
        {"toolName": "str_replace_editor", "toolArgs": args | {extra: "x"}},
        {"tool_name": "Edit", "tool_input": args | {extra: ""}},
    ):
        with pytest.raises(
            engine.core.Broken, match=r"^the call both creates a file and edits one$"
        ):
            list(engine.ENGINES["copilot"].calls(data, lambda tool: tool == "Edit"))


def test_a_copilot_call_that_creates_and_edits_passes_unless_a_guard_reads_either(world, tmp_path):
    """Its refusal names the file whose hook reads writes or edits, not phylax's options."""
    args = {"command": "create", "path": "a", "file_text": "t", "old_str": ""}
    data = {"toolName": "str_replace_editor", "toolArgs": args}
    settings(world.home, SKIP)
    assert world.hook("copilot", data) == ("allow", "")
    for matcher in ("Write", "Edit"):
        command = hooks_file(tmp_path, matcher, command="exit 0").replace(" agy ", " copilot ")
        refused(world.hook("copilot", data, command), f"set up in {tmp_path / 'more.json'}.")
    files = []
    for name in ("Edit", "Write"):
        (tmp_path / name).mkdir()
        hooks_file(tmp_path / name, name, command="exit 0")
        files.append(str(tmp_path / name / "more.json"))
    command = f'sh "{PHYLAX}/hooks/engine_guard.sh" copilot "{files[0]}" "{files[1]}"'
    settings(world.home)
    refused(world.hook("copilot", data, command), f"set up in {files[0]}, {files[1]}.")


def test_copilots_two_fields_for_the_arguments_hide_nothing_from_a_guard(engine):
    bash, other = {"command": "ls", "detach": 1}, {"command": "ls", "detach": True}

    def read(data):
        call = {"toolName": "bash", **data}
        return list(engine.ENGINES["copilot"].calls(call, lambda tool: tool == "Bash"))

    with pytest.raises(
        engine.core.Broken, match=r"^the call gives tool_input and toolArgs different values$"
    ):
        read({"tool_input": bash, "toolArgs": other})
    alone = read({"toolArgs": bash})
    assert alone[0]["tool_input"]["command"] == "ls"
    for given in (
        {"tool_input": None, "toolArgs": bash},
        {"tool_input": bash, "toolArgs": None},
        {"tool_input": bash, "toolArgs": json.dumps(bash)},  # one of them as JSON text
    ):
        assert read(given) == alone
    # Whether a guard reads the call is asked of what either field makes it.
    view, create = {"command": "view", "path": "a"}, {"command": "create", "path": "a"}
    for first, second in ((view, create), (create, view)):
        data = {"toolName": "str_replace_editor", "tool_input": first, "toolArgs": second}
        calls = engine.ENGINES["copilot"].calls
        assert list(calls(data, lambda tool: tool == "Edit")) == []
        with pytest.raises(engine.core.Broken, match="different values"):
            list(calls(data, lambda tool: tool == "Write"))


def test_a_refusal_names_every_file_that_checks_the_call(core, world, tmp_path):
    files = []
    for name, matcher in (("b", "Write"), ("a", "Write|Bash"), ("c", "Edit")):
        (tmp_path / name).mkdir()
        hooks_file(tmp_path / name, matcher, command="exit 0")
        files.append(str(tmp_path / name / "more.json"))
    command = f'sh "{PHYLAX}/hooks/engine_guard.sh" agy ' + " ".join(f'"{f}"' for f in files)
    data = recorded("write_file")
    del data["toolCall"]["args"]["Content"]
    refused(world.hook("agy", data, command), f"That check is set up in {files[1]}, {files[0]}.")
    guards = core.Guards(files)
    assert guards.cover("Bash") and guards.checking() == files[1]
    assert guards.cover("Edit") and guards.checking() == f"{files[1]}, {files[2]}"


@pytest.mark.parametrize("option", ["budget_mode", "restart_on_update", "require_subagent_model"])
def test_a_call_no_switched_on_option_guards_is_left_alone(world, option):
    """Even one that cannot be read: its refusal would name no option to turn off."""
    settings(world.home, option)
    data = recorded("run_command")
    data["toolCall"]["args"] = {}
    assert world.hook("agy", data) == ("allow", "")
    data = {"toolName": "bash", "toolArgs": {}}
    assert world.hook("copilot", data) == ("allow", "")


def test_a_guard_whose_command_tests_no_option_is_always_on(core):
    on = {"block_secrets": "true", "budget_mode": "false"}
    for command, want in (
        ("python3 x.py", True),
        ('case "$CLAUDE_PLUGIN_OPTION_BLOCK_SECRETS" in true) x ;; esac', True),
        ('case "$CLAUDE_PLUGIN_OPTION_BUDGET_MODE" in true) x ;; esac', False),
        ('"$CLAUDE_PLUGIN_OPTION_BUDGET_MODE" "$CLAUDE_PLUGIN_OPTION_BLOCK_SECRETS"', True),
        ('case "$CLAUDE_PLUGIN_OPTION_UNKNOWN" in true) x ;; esac', False),
    ):
        assert core.switched_on({"command": command}, on) == want
    assert core.switched_on({"type": "prompt"}, on)


def test_a_refusal_names_the_file_whose_hook_checks_the_call(world, tmp_path):
    """An option that is on for other tools did not ask for this check."""
    settings(world.home, SKIP)
    command = hooks_file(tmp_path, "Write|Bash", command="exit 0")
    data = recorded("write_file")
    del data["toolCall"]["args"]["Content"]
    kind, why = world.hook("agy", data, command)
    assert kind == "deny" and "no Content" in why
    assert "more.json" in why and "/config" not in why
    data["toolCall"] = {"name": "run_command", "args": {}}
    kind, why = world.hook("agy", data, command)
    assert kind == "deny" and "no CommandLine" in why and "/config" in why
    data["toolCall"] = {"name": "edit_file", "args": {}}  # no hook reads edits, so nothing refuses
    assert world.hook("agy", data, command) == ("allow", "")


MATCHERS = [
    # matcher, a tool it matches, one it does not: the examples of
    # https://code.claude.com/docs/en/hooks#matcher-patterns
    (None, "Bash", None),
    ("", "Bash", None),
    ("*", "Bash", None),
    ("Bash", "Bash", "BashOutput"),
    ("Edit|Write", "Write", "NotebookEdit"),
    ("Edit, Write", "Write", "NotebookEdit"),
    ("code-reviewer", "code-reviewer", "code-reviewer-2"),
    ("^Notebook", "NotebookEdit", "Edit"),
    ("Edit.*", "NotebookEdit", "Write"),
    ("^Edit$", "Edit", "NotebookEdit"),
    ("mcp__memory", "mcp__memory", "mcp__memory__read"),
    ("Task", "Agent", "TaskCreate"),
    ("Task|Bash", "Agent", "Write"),
    ("^Task$", "Agent", "TaskCreate"),
    ("^Agent$", "Agent", "Task"),
    ("mcp__memory__.*", "mcp__memory__read", "mcp__other__read"),
]


@pytest.mark.parametrize(("matcher", "tool", "other"), MATCHERS)
def test_a_matcher_reads_as_in_claude_codes_docs(core, probes, tmp_path, matcher, tool, other):
    for matches in (core.matches, probes.matches):
        assert matches(matcher, tool) and (other is None or not matches(matcher, other))
    hooks_file(tmp_path, matcher, command="exit 0")
    assert len(core.load_guards([str(tmp_path / "more.json")])) == 1


def test_a_call_only_another_file_checks_does_not_blame_an_option(world, tmp_path):
    command = hooks_file(tmp_path, command="exit 0")
    kind, why = world.hook("agy", {"toolCall": 3}, command)
    assert kind == "deny" and "toolCall is not an object" in why
    assert "more.json" in why and "/config" not in why
    settings(world.home, SKIP)
    kind, why = world.hook("agy", {"toolCall": 3}, command)
    assert kind == "deny" and "/config" in why


@pytest.mark.parametrize(
    "text",
    [
        None,
        "{",
        "{}",
        '{"hooks": {"PreToolUse": [{"matcher": "(", "hooks": []}]}}',
        '{"hooks": {"PreToolUse": [{"matcher": 3, "hooks": []}]}}',
    ],
)
def test_a_hooks_file_that_cannot_be_read_is_the_one_to_mend(world, tmp_path, text):
    command = hooks_file(tmp_path, command="exit 0")
    more = tmp_path / "more.json"
    data = agy("Bash", {"command": "ls"}, world.repo)
    more.write_text("\ufeff" + more.read_text(), encoding="utf-8")
    assert world.hook("agy", data, command) == ("allow", "")
    more.unlink() if text is None else more.write_text(text)
    kind, why = world.hook("agy", data, command)
    assert kind == "deny" and f"set up in {more}." in why and "/config" not in why


@pytest.mark.parametrize(
    ("args", "says"),
    [
        ({"path": "a", "file_path": "b", "old_str": "x"}, "different values"),
        ({"path": 3, "old_str": "x"}, "path is not text"),
    ],
)
def test_a_copilot_field_that_says_two_things_or_no_text_cannot_be_read(engine, args, says):
    with pytest.raises(engine.core.Broken, match=says):
        calls(engine, "copilot", {"toolName": "edit", "toolArgs": args})


def test_a_copilot_patch_header_counts_behind_spaces(engine):
    patch = "*** Begin Patch\n*** Update File: a\n+x\n  *** Add File: b\n+y"
    found = calls(engine, "copilot", {"toolName": "apply_patch", "toolArgs": patch})
    assert [call["tool_input"]["file_path"] for call in found] == ["a", "b"]


def test_a_copilot_patch_that_names_no_file_cannot_be_read(engine):
    with pytest.raises(engine.core.Broken, match=r"^the patch names no file$"):
        calls(engine, "copilot", {"toolName": "apply_patch", "toolArgs": "*** Begin Patch\n+x"})


@pytest.mark.parametrize("name", ENTRY)
def test_a_tool_no_guard_reads_passes_whatever_it_holds(engine, name):
    data = {"agy": {"toolCall": {"name": "read_file"}}, "copilot": {"toolName": "view"}}[name]
    assert list(engine.ENGINES[name].calls(data, lambda tool: False)) == []


# --- text sent to a running shell ---------------------------------------------------------


SENDERS = [(name, tool) for name, tools in TYPES.items() for tool in tools]


def test_text_sent_to_a_running_shell_is_a_command_in_no_known_folder(engine):
    """The shell's folder is not in the call. The session's is, for what a guard finds there."""
    for name, tool in SENDERS:
        command, own = sorted(
            calls(engine, name, typed(name, "echo one\n", pathlib.Path("/work/repo"), tool)),
            key=lambda call: call["tool_name"] != "Bash",
        )
        assert command["tool_input"] == {"command": "echo one\n", "run_in_background": True}
        assert (command["cwd"], command["project"]) == ("", "/work/repo")
        assert (command["tool_name"], command["engine"]) == ("Bash", name)
        assert command["session_id"] == own["session_id"] == "00000000-0000-4000-8000-000000000001"
        # A hook on the engine's own tool still gets the call as the engine made it.
        assert (own["tool_name"], own["cwd"]) == (tool, "/work/repo")
        assert own["tool_input"][{"agy": "Input", "copilot": "input"}[name]] == "echo one\n"


@pytest.mark.parametrize(("name", "tool"), SENDERS)
@pytest.mark.parametrize("option", guard_options())
def test_what_a_guard_refuses_as_a_command_it_refuses_as_typed_text(
    tmp_path, world, probes, option, name, tool
):
    settings(world.home, option)
    cases = [c for c in probes.PROBES[option](tmp_path / "calls", {}) if c.tool == "Bash"]
    for case in cases:
        command = str(case.tool_input["command"])
        given = {"command": command, "run_in_background": True}
        alone = world.hook(name, SEND[name]("Bash", given, case.cwd))
        got = world.hook(name, typed(name, command + "\r", case.cwd, tool))
        if got != alone:  # git and gh are not checked without a folder: refused, or warned about
            assert got[0] == ("warn" if option.startswith("warn_") else "deny"), case.what
            assert "names no folder" in got[1] and "a call of its own" in got[1]
    if option in ("block_background_loops", "block_pkill_full"):
        assert alone == got  # these read the text alone, so they say the same


ANSWERED = (
    "y",
    "Y\n",
    "n\r",
    "yes\n",
    "No",
    "q",
    "12\r",
    "",
    "\n",
    "y\ny\n",
    "\x03",
    "\x04\n",
    "\x03y\n",
)
NOT_ANSWERS = (  # each sent with Enter
    "yy",
    "nq",
    "y;ls",
    "y ls",
    "1a",
    "-1",
    "yes please",
    "y\nls\n",
    " ",
    "\u0661",
    "quit",
)


@pytest.mark.parametrize(("name", "tool"), SENDERS)
def test_an_answer_to_a_prompt_is_no_command(engine, world, tmp_path, name, tool):
    """A guard on commands that knows no folder could refuse every program it does not know."""

    def commands(text):
        found = calls(engine, name, typed(name, text, world.repo, tool))
        assert len(found) in (1, 2) and found[-1]["tool_name"] == tool
        return [call["tool_input"]["command"] for call in found[:-1]]

    assert [text for text in ANSWERED if commands(text)] == []
    assert [text for text in NOT_ANSWERS if commands(text + "\n") != [text + "\n"]] == []
    command = hooks_file(tmp_path, "Bash", command="echo asked >&2; exit 2")
    command = command.replace(" agy ", f" {name} ")
    assert world.hook(name, typed(name, "y\n", world.repo, tool), command) == ("allow", "")
    assert world.hook(name, typed(name, "ls\n", world.repo, tool), command) == ("deny", "asked")


@pytest.mark.parametrize(("name", "tool"), SENDERS)
def test_harmless_text_passes_every_guard_of_phylaxs(world, name, tool):
    settings(world.home, *guard_options())
    for text in ("y\n", "echo one\necho two\n", "don't\n", "caf\u00e9 \U0001f600\r"):
        assert world.hook(name, typed(name, text, world.repo, tool)) == ("allow", ""), repr(text)


@pytest.mark.parametrize("action", ["list", "status", "kill"])
@pytest.mark.parametrize("more", [{}, {"Input": None}])
def test_antigravitys_other_task_actions_pass(world, engine, action, more):
    settings(world.home, *guard_options())
    data = typed("agy", "", world.repo)
    data["toolCall"]["args"] = {"Action": action, "TaskId": "git commit --no-verify"} | more
    assert world.hook("agy", data) == ("allow", "")
    (call,) = calls(engine, "agy", data)
    assert call["tool_name"] == "manage_task"


@pytest.mark.parametrize("action", ["list", "send_input", "SEND_INPUT", "paste"])
def test_text_beside_any_task_action_is_read(world, action):
    settings(world.home, "block_pkill_full")
    data = typed("agy", "pkill -f x\n", world.repo)
    data["toolCall"]["args"]["Action"] = action
    refused(world.hook("agy", data), "pkill -f")


KEYS = "the text for the shell holds a control key (such as Tab or an arrow) that changes its line"


def test_the_control_keys_are_unicodes_control_characters(engine, world):
    for char in map(chr, [*range(0x250), 0x2028, 0xD800, 0xFFFF, 0x10FFFF]):
        refuses = unicodedata.category(char) == "Cc" and char not in "\r\n"
        try:
            list(engine.typed({"cwd": str(world.repo)}, f"{char}ls\n"))
            assert not refuses, repr(char)
        except engine.core.Broken as broken:
            assert refuses and str(broken) == KEYS, repr(char)


@pytest.mark.parametrize("name", TYPES)
@pytest.mark.parametrize(
    "text",
    [
        "pkill -g\x7ff x\n",
        "pki\tll",
        "\x1b[A\n",
        "\x03ls\n",
        "ls\x04",
        "ls\x00",
        "\x9bA",
        "\x10\n",
        "\t",
    ],
)
def test_text_with_a_key_that_edits_the_line_cannot_be_read(engine, world, name, text):
    with pytest.raises(engine.core.Broken) as broken:
        calls(engine, name, typed(name, text, world.repo))
    assert str(broken.value) == KEYS
    settings(world.home, "block_pkill_full")
    refused(world.hook(name, typed(name, text, world.repo)), KEYS)
    settings(world.home, "require_subagent_model")  # no guard reads commands
    assert world.hook(name, typed(name, text, world.repo)) == ("allow", "")


@pytest.mark.parametrize(
    ("name", "args", "says"),
    [
        ("agy", {}, "the call has no Action"),
        ("agy", {"Action": None}, "the call's Action is not text"),
        ("agy", {"Action": ["list"]}, "the call's Action is not text"),
        ("agy", {"Action": "send_input"}, "the call has no Input"),
        ("agy", {"Action": "send_input", "Input": None}, "the call's Input is not text"),
        ("agy", {"Action": "paste"}, "the call has no Input"),
        ("agy", {"Action": "send_input", "Input": 3}, "the call's Input is not text"),
        ("agy", {"Action": "list", "Input": 3}, "the call's Input is not text"),
        ("copilot", {}, "the call has no input"),
        ("copilot", {"input": 3}, "the call's input is not text"),
        ("copilot", 3, "the hook input's tool input is not an object"),
    ],
)
def test_typed_text_that_cannot_be_read_says_what(engine, world, name, args, says):
    data = typed(name, "", world.repo)
    if name == "agy":
        data["toolCall"]["args"] = args
    else:
        data["toolArgs"] = args
    with pytest.raises(engine.core.Broken) as broken:
        calls(engine, name, data)
    assert str(broken.value) == says
    # It is refused only when a guard on commands is on.
    settings(world.home, SKIP)
    refused(world.hook(name, data), says)
    settings(world.home, "require_subagent_model")
    assert world.hook(name, data) == ("allow", "")


UNFINISHED = (
    "the text for the shell does not end with Enter (send whole lines, with a newline at the end)"
)


@pytest.mark.parametrize("name", TYPES)
def test_text_without_enter_at_its_end_cannot_be_read(engine, world, name):
    """The next text would go on in the same line."""
    for text in ("ls", "ls\nls", "ls \\\n", "ls \\\\\\\r"):
        with pytest.raises(engine.core.Broken) as broken:
            calls(engine, name, typed(name, text, world.repo))
        assert str(broken.value) == UNFINISHED, repr(text)
    for text in ("ls\n", "ls\r", "ls \\\\\n", "ls \\\nls\n", "ls\n\n"):
        assert calls(engine, name, typed(name, text, world.repo))[0]["tool_name"] == "Bash"
    settings(world.home, "block_pkill_full")
    refused(world.hook(name, typed(name, "pkill ", world.repo)), UNFINISHED)


def test_the_keys_copilots_text_names_are_the_keys(engine, world):
    """Copilot CLI 1.0.25 puts the key in for its name. Antigravity names none: there it is text."""

    def commands(name, text):
        found = calls(engine, name, typed(name, text, world.repo))
        return [call["tool_input"]["command"] for call in found if call["tool_name"] == "Bash"]

    assert commands("copilot", "y{enter}") == commands("copilot", "{enter}") == []
    assert commands("copilot", "ls{enter}pwd{enter}") == ["ls\npwd\n"]
    assert commands("copilot", "echo {tab} {Enter} {up\n") == ["echo {tab} {Enter} {up\n"]
    for key in ("up", "down", "left", "right", "backspace"):
        with pytest.raises(engine.core.Broken) as broken:
            commands("copilot", f"lsx{{{key}}}{{enter}}")
        assert str(broken.value) == KEYS
        assert commands("agy", f"ls {{{key}}}\n") == [f"ls {{{key}}}\n"]
    settings(world.home, "block_pkill_full")
    for tool in TYPES["copilot"]:
        data = typed("copilot", "echo a{enter}pkill -f x{enter}", world.repo, tool)
        refused(world.hook("copilot", data), "`pkill -f`")


def test_copilots_text_is_read_as_copilot_sends_it(engine):
    """Against the replacements in Copilot CLI 1.0.25's app.js, written out one by one."""
    keys = {"{up}": "\x1b[A", "{down}": "\x1b[B", "{left}": "\x1b[D", "{right}": "\x1b[C"}
    keys |= {"{enter}": "\r", "{backspace}": "\b"}
    parts = ("ls", " \\", "\r", "\n", "{", "enter}", *keys)
    texts = ["".join(some) for n in range(1, 5) for some in itertools.product(parts, repeat=n)]
    for text in texts:
        want = text
        for name, key in keys.items():
            want = want.replace(name, key)
        want = want.replace("\r\n", "\r").replace("\n", "\r")
        got = engine.copilot_text(text)
        assert got == re.sub(r"\x1b\[[ABCD]|\x08", "\x1b", want), repr(text)


def test_a_line_that_goes_on_after_a_copilot_line_end_is_one_command(engine, world):
    settings(world.home, "block_pkill_full")
    for end in ("\n", "\r", "\r\n", "{enter}", "{enter}\n"):
        sent = f"pkill \\{end}-f x{end}"
        refused(world.hook("copilot", typed("copilot", sent, world.repo)), "`pkill -f`")
        with pytest.raises(engine.core.Broken) as broken:
            calls(engine, "copilot", typed("copilot", f"ls \\{end}", world.repo))
        assert str(broken.value) == UNFINISHED, repr(end)


@pytest.mark.parametrize(("name", "tool"), SENDERS)
def test_typed_text_stays_out_of_the_log(world, name, tool):
    """Refused, or the next call after a refusal: a password for a prompt has no shape."""
    settings(world.home, "block_pkill_full")
    env = {"XDG_STATE_HOME": str(world.home / "state")}
    log = world.home / "state" / "phylax" / "denied-calls.jsonl"
    word = "correct-horse-battery"
    refused(
        world.hook(name, typed(name, f"pkill -f {word}\n", world.repo, tool), **env), "pkill -f"
    )
    assert world.hook(name, typed(name, f"{word}\n", world.repo, tool), **env) == ("allow", "")
    rows = [json.loads(line) for line in log.read_text().splitlines()]
    assert [row["event"] for row in rows] == ["deny", "next_call"]
    assert {row["command"] for row in rows} == {"[text sent to a running shell]"}
    assert word not in log.read_text() and not list(log.parent.glob("pending-denials/*"))


def test_a_hook_on_commands_alone_gets_typed_text_as_one(world, tmp_path):
    """The fleet's own guard reads commands so: the text, and an empty folder for none."""
    script = "import json,sys; d=json.load(sys.stdin); sys.exit(repr((d['tool_name'],d['cwd'])))"
    hook = {"command": HOOK_PYTHON, "args": ["-c", script]}
    for name, tool in SENDERS:
        for matcher, asked in (("Bash", "('Bash', '')"), (tool, repr((tool, str(world.repo))))):
            command = hooks_file(tmp_path, matcher, **hook).replace(" agy ", f" {name} ")
            refused(world.hook(name, typed(name, "ls\n", world.repo, tool), command), asked)


def test_each_engines_own_matcher_takes_the_tools_that_type():
    groups = json.loads((PHYLAX / "hooks" / "hooks.json").read_text())["hooks"]["PreToolUse"]
    for name, tools in TYPES.items():
        (matcher,) = [g["matcher"] for g in groups if f'.sh" {name} ' in g["hooks"][0]["command"]]
        assert {ENTRY[name], *tools} <= set(matcher.split("|"))


# --- a check that gives no answer --------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "payload"),
    [
        ("agy", ""),
        ("agy", "{"),
        ("agy", "[]"),
        ("agy", "{}"),
        ("agy", '{"toolCall": "x"}'),
        ("agy", '{"toolCall": {"name": 3}}'),
        ("agy", '{"toolCall": {"name": "run_command", "args": {}}}'),
        ("agy", '{"toolCall": {"name": "run_command", "args": {"CommandLine": ["ls"]}}}'),
        ("copilot", "{}"),
        ("copilot", '{"toolName": "bash"}'),
        ("copilot", '{"toolName": "bash", "toolArgs": "not json"}'),
        ("copilot", '{"toolName": "bash", "toolArgs": {"cmd": "ls"}}'),
    ],
)
def test_a_call_that_cannot_be_read_is_refused_only_while_a_guard_is_on(world, name, payload):
    assert world.hook(name, payload) == ("allow", "")
    settings(world.home, SKIP)
    kind, why = world.hook(name, payload)
    assert kind == "deny" and "could not be checked" in why


def edited(tmp_path, change) -> pathlib.Path:
    """A copy of the plugin whose one guard hook CHANGE edits."""
    plugin = tmp_path / "plugin"
    shutil.copytree(PHYLAX, plugin, ignore=shutil.ignore_patterns("__pycache__", "tests"))
    path = plugin / "hooks" / "guards.json"
    data = json.loads(path.read_text())
    group = data["hooks"]["PreToolUse"][0]
    data["hooks"]["PreToolUse"] = [group]
    change(group["hooks"][0])
    path.write_text(json.dumps(data))
    return plugin


@pytest.mark.parametrize(
    ("hook", "says"),
    [
        ({"command": "echo broken >&2; exit 1"}, "exit 1: broken"),
        ({"command": "exit 7"}, "exit 7: no message"),
        ({"command": "echo no >&2; exit 2"}, "no"),
        ({"command": "exit 2"}, "gave no reason"),
        ({"command": "echo '{not json}'"}, "could not be read"),
        ({"command": 'echo \'{"decision": "deny"}\''}, "could not be read"),
        ({"command": "sleep 30", "timeout": 0.3}, "no answer"),
        ({"command": "sleep 30 & wait", "timeout": 0.3}, "no answer"),
        ({"command": "/no/such/program", "args": []}, "FileNotFoundError"),
        ({"type": "prompt"}, "not a command"),
        (
            {"command": f"echo '{ASKS}'"},
            "'ask'",
        ),
    ],
)
def test_a_guard_that_gives_no_verdict_refuses_and_says_why(tmp_path, world, hook, says):
    plugin = edited(tmp_path, lambda h: h.update(hook))
    settings(world.home, SKIP)
    start = time.monotonic()
    kind, why = world.hook(
        "agy", agy("Bash", {"command": "ls"}, world.repo), command_of("agy", plugin)
    )
    assert kind == "deny" and says in why
    assert time.monotonic() - start < 10


@pytest.mark.parametrize(
    ("out", "want"),
    [
        ("{}", ("allow", "")),
        ('{"continue": true, "suppressOutput": true}', ("allow", "")),
        ('{"decision": "approve"}', ("allow", "")),
        ('{"systemMessage": "note"}', ("warn", "note")),
        ('{"decision": "block", "reason": "older"}', ("deny", "older")),
        ('{"continue": false, "stopReason": "stop"}', ("deny", "stop")),
        (
            '{"hookSpecificOutput": {"hookEventName": "PreToolUse", "updatedInput": null}}',
            ("allow", ""),
        ),
    ],
)
def test_an_answer_without_a_verdict_of_the_newer_form_means_what_it_does_in_claude_code(
    core, out, want
):
    assert tuple(core.read(0, out, "")) == want


def test_a_guard_that_changes_the_call_cannot_be_followed(core):
    out = json.dumps({"hookSpecificOutput": {**EVENT, "updatedInput": {"command": "ls"}}})
    with pytest.raises(core.Broken, match="another call"):
        core.read(0, out, "")


def test_a_guard_starts_with_the_calls_folder_and_the_plugins(core, monkeypatch):
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", "/another/session")
    assert "CLAUDE_PROJECT_DIR" not in core.environment({}, "")
    env = core.environment({"block_secrets": "true"}, "/w")
    assert (env["CLAUDE_PROJECT_DIR"], env["CLAUDE_PLUGIN_ROOT"]) == ("/w", core.ROOT)
    assert env["CLAUDE_PLUGIN_OPTION_BLOCK_SECRETS"] == "true"


def test_a_relative_settings_folder_is_not_read(core, monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", "here")
    assert core.settings_files() == [str(tmp_path / ".claude" / "settings.json")]


def test_a_guard_that_runs_a_program_directly_gets_its_arguments(tmp_path, world):
    script = "import json, sys; d = json.load(sys.stdin); sys.exit(sys.argv[1] + d['tool_name'])"
    hook = {"command": HOOK_PYTHON, "args": ["-c", script, "got "]}
    plugin = edited(tmp_path, lambda h: h.update(hook))
    settings(world.home, SKIP)
    payload = agy("Bash", {"command": "ls"}, world.repo)
    assert "got Bash" in world.hook("agy", payload, command_of("agy", plugin))[1]


def test_the_plugins_folder_is_filled_in_for_a_program_started_directly(core):
    hook = {"type": "command", "command": "${CLAUDE_PLUGIN_ROOT}/x", "args": []}
    assert core.argv_of(hook, "") == [f"{core.ROOT}/x"]


def test_a_guard_that_runs_out_of_time_takes_its_children_with_it(core, tmp_path):
    late = tmp_path / "late"
    hook = {"type": "command", "command": f"(sleep 1; touch '{late}') & wait", "timeout": 0.2}
    with pytest.raises(core.Broken, match=r"^a guard gave no answer in 0\.2 s$"):
        core.ask(hook, b"", os.environ, "", time.monotonic() + 9)
    time.sleep(1.2)
    assert not late.exists()


def spec(**fields) -> dict:
    return {"hookSpecificOutput": EVENT | fields}


def unread(error: Exception) -> str:
    return f"a guard's answer could not be read ({error!r})"


SHAPE = "hookSpecificOutput is not an object, or continue is not true or false"
NO_EVENT = "hookSpecificOutput does not name PreToolUse"
ONLY = "a guard answered {}, which only Claude Code can {}"
TRACEBACK = "Traceback (most recent call last):\n  File x\n\nKeyError: 1\nend"


@pytest.mark.parametrize(
    ("code", "out", "err", "says"),
    [
        (0, {"decision": "no"}, "", unread(ValueError("unknown decision 'no'"))),
        (0, {"continue": "x"}, "", unread(TypeError(SHAPE))),
        (0, spec(hookEventName="Stop"), "", unread(ValueError(NO_EVENT))),
        (0, spec(permissionDecision="no"), "", unread(ValueError("unknown decision 'no'"))),
        (0, {"reason": 3}, "", unread(TypeError("3 is not text"))),
        (0, spec(permissionDecision="ask"), "", ONLY.format("'ask'", "act on")),
        (0, spec(permissionDecision="defer"), "", ONLY.format("'defer'", "act on")),
        (0, spec(updatedInput={}), "", ONLY.format("with another call", "run")),
        (3, "", "", "a guard failed (exit 3: no message)"),
        (3, "said", "", "a guard failed (exit 3: said)"),
        (3, "said", "x", "a guard failed (exit 3: x)"),
        (3, "said", TRACEBACK, "a guard failed (exit 3: KeyError: 1 end)"),
        (3, "", "x" * 700, f"a guard failed (exit 3: {'x' * 600})"),
    ],
)
def test_what_went_wrong_is_said_in_these_words(core, code, out, err, says):
    with pytest.raises(core.Broken) as broken:
        core.read(code, out if isinstance(out, str) else json.dumps(out), err)
    assert str(broken.value) == says


def test_the_refusal_for_an_error_reads_so(core):
    start, end = "phylax: ", ", so this call could not be checked; it was not run. "
    off = "To switch a guard off, turn its phylax option off in Claude Code's /config, "
    off += "or run /phylax:setup there."
    for error, path, want in (
        (core.Broken("why"), None, f"{start}why{end}{off}"),
        (KeyError("k"), None, f"{start}KeyError: 'k'{end}{off}"),
        (core.Broken("why", "/f"), None, f"{start}why{end}That check is set up in /f."),
        (core.Broken("why"), "/g", f"{start}why{end}That check is set up in /g."),
    ):
        assert core.failure(error, *([path] if path else [])) == ("deny", want)
    assert core.read(2, "", "") == ("deny", "a guard refused this call and gave no reason")


def test_a_hook_that_is_no_command_says_so(core):
    with pytest.raises(
        core.Broken, match=r"^a guard is not a command, which only Claude Code can run$"
    ):
        core.argv_of({"type": "prompt"}, "")


def test_a_leftover_process_is_said_so(core):
    hook = {"type": "command", "command": "sleep 5 & exit 0", "timeout": 0.5}
    says = "^a guard ended and left a process running that holds its output$"
    with pytest.raises(core.Broken, match=says):
        core.ask(hook, b"", os.environ, "", time.monotonic() + 9)


def test_an_answer_after_the_hooks_own_timeout_is_too_late(core):
    hook = {"type": "command", "command": "sleep 0.6", "timeout": 0.1}
    with pytest.raises(core.Broken, match=r"no answer in 0\.1 s"):
        core.ask(hook, b"", os.environ, "", time.monotonic() + 9)
    with pytest.raises(core.Broken, match=r"no answer in 0\.0 s"):
        core.ask(hook, b"", os.environ, "", time.monotonic() - 9)


def test_the_overall_limit_ends_a_guard_and_its_children(core, tmp_path):
    late = tmp_path / "late"
    hook = {"type": "command", "command": f"(sleep 1; touch '{late}') & wait"}
    core.give_up_after(0.3)
    try:
        with pytest.raises(core.Broken, match=r"^the check ran past 0\.3 s$"):
            core.ask(hook, b"", os.environ, "", time.monotonic() + 9)
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
    time.sleep(1.2)
    assert not late.exists()


def test_the_overall_limit_does_not_wait_for_a_slow_guard(core, tmp_path):
    more = tmp_path / "more.json"
    hooks = [{"type": "command", "command": c} for c in ("exit 0", "sleep 6")]
    more.write_text(json.dumps({"hooks": {"PreToolUse": [{"hooks": hooks}]}}))
    script = (
        f"import sys; sys.path.insert(0, {str(PHYLAX / 'hooks')!r})\n"
        "import guard_core as core\n"
        "core.give_up_after(0.7)\n"
        "core.Guards([sys.argv[1]]).decide([{'tool_name': 'Bash'}])\n"
    )
    start = time.monotonic()
    done = subprocess.run(
        [HOOK_PYTHON, "-c", script, str(more)], capture_output=True, text=True, timeout=30
    )
    assert "ran past 0.7 s" in done.stderr and time.monotonic() - start < 4


def test_each_hook_is_asked_once_and_only_about_its_own_tools(world, tmp_path):
    log = tmp_path / "log"
    more = tmp_path / "more.json"
    groups = [
        {"matcher": m, "hooks": [{"type": "command", "command": f"echo {n} >>'{log}'; exit {c}"}]}
        for n, m, c in (("one", "Bash", 0), ("two", "*", 0), ("three", "Write", 2))
    ]
    more.write_text(json.dumps({"hooks": {"PreToolUse": groups}}))
    command = f'sh "{PHYLAX}/hooks/engine_guard.sh" agy "{more}"'
    data = agy("Bash", {"command": "ls"}, world.repo)
    assert world.hook("agy", data, command) == ("allow", "")
    assert sorted(log.read_text().split()) == ["one", "two"]


def test_a_call_without_a_folder_names_none(world, tmp_path):
    """The placeholder is empty then, and the hook runs where the engine started it."""
    args = ["-c", 'echo "[${CLAUDE_PROJECT_DIR}] $(pwd -P)" >&2; exit 2']
    command = hooks_file(tmp_path, command="sh", args=args)
    for paths in (None, [], "abc", {"0": "x"}):
        data = recorded("run_command")
        del data["cwd"]
        data["workspacePaths"] = paths
        said = world.hook("agy", data, command, cwd=tmp_path)
        assert said == ("deny", f"[] {os.path.realpath(tmp_path)}"), paths


@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def test_a_job_without_a_verdict_is_an_error(core, monkeypatch):
    def ask(hook, *_):
        if hook:
            raise SystemExit  # ends its thread without a word
        return core.Verdict("allow")

    monkeypatch.setattr(core, "ask", ask)
    fine, dies = (core.Job(hook, "", b"", {}, "") for hook in ({}, {"dies": 1}))
    assert core.run_all([fine, fine], 0.0) == [("allow", "")] * 2
    with pytest.raises(KeyError):
        core.run_all([fine, dies], 0.0)


def test_options_are_found_past_other_plugins_and_a_missing_file(world):
    path = settings(world.home, SKIP)
    ours = json.loads(path.read_text())["pluginConfigs"]
    off = {"options": {SKIP: False}}
    configs = {"other@techne": off, "phylax@off": off, **ours}
    path.write_text(json.dumps({"enabledPlugins": {"phylax@off": False}, "pluginConfigs": configs}))
    for env in ({}, {"CLAUDE_CONFIG_DIR": str(world.home / "no such folder")}):
        refused(world.bash("agy", BAD, **env), SKIP_WHY)


def test_an_option_as_claude_code_exports_it(core):
    values = {True: "true", False: "false", None: "", 0.5: "0.5", "x": "x"}
    assert {value: core.exported(value) for value in values} == values


def test_a_broken_list_of_guards_stops_nobody_who_switched_none_on(world, tmp_path):
    plugin = edited(tmp_path, lambda h: None)
    (plugin / "hooks" / "guards.json").write_text("{")
    assert world.bash("agy", BAD) == ("allow", "")
    data = agy("Bash", {"command": BAD}, world.repo)
    assert world.hook("agy", data, command_of("agy", plugin)) == ("allow", "")
    settings(world.home, SKIP)
    refused(world.hook("agy", data, command_of("agy", plugin)), "guards.json could not be read")


def test_a_reason_that_is_not_utf_8_still_refuses(core):
    hook = {"type": "command", "command": "printf 'no\\377' >&2; printf '\\377'; exit 2"}
    assert core.ask(hook, b"", os.environ, "", time.monotonic() + 9) == ("deny", "no\ufffd")


def test_of_phylaxs_own_hooks_only_the_guards_run(core):
    hooks = [
        h
        for g in json.loads(pathlib.Path(core.GUARDS).read_text())["hooks"]["PreToolUse"]
        for h in g["hooks"]
    ]
    guards = [h for h in hooks if h.get("onFailure") == "block"]
    assert [h for _, h, _ in core.load_guards([core.GUARDS])] == guards != hooks


@pytest.mark.skipif(
    os.name == "nt" or os.geteuid() == 0, reason="needs a file this user cannot read"
)
def test_settings_this_user_may_not_read_refuse_the_call(world):
    settings(world.home, SKIP).chmod(0)
    kind, why = world.bash("agy", "ls")
    assert kind == "deny" and "settings.json could not be read" in why


def test_the_whole_check_ends_at_its_deadline(core, tmp_path):
    more = tmp_path / "more.json"
    slow = {"type": "command", "command": "sleep 30", "onFailure": "block"}
    more.write_text(json.dumps({"hooks": {"PreToolUse": [{"hooks": [slow, slow]}]}}))
    start = time.monotonic()
    verdict = core.Guards([str(more)], deadline=0.5).decide([{"tool_name": "Bash"}])
    assert verdict.kind == "deny" and "no answer" in verdict.reason
    assert time.monotonic() - start < 5


def test_an_engine_that_never_closes_the_input_still_gets_an_answer(world, tmp_path, monkeypatch):
    plugin = edited(tmp_path, lambda h: None)
    script = plugin / "hooks" / "guard_core.py"
    script.write_text(script.read_text().replace("DEADLINE = 80.0", "DEADLINE = -1.5"))
    settings(world.home, SKIP)
    theirs, ours = os.pipe()  # OURS stays open until the answer is in
    try:
        done = subprocess.run(
            ["sh", "-c", command_of("agy", plugin)],
            stdin=theirs,
            capture_output=True,
            text=True,
            env=world.env,
            timeout=20,
        )
    finally:
        os.close(ours)
        os.close(theirs)
    out = json.loads(done.stdout)
    assert done.returncode == 0
    assert out["decision"] == "deny" and "ran past 0.5 s" in out["reason"]


def test_the_time_limits_nest(core, monkeypatch):
    (options,) = load_phylax_hooks(monkeypatch, "git_options")
    guards = [t for _, hook, _ in core.load_guards([core.GUARDS]) for t in [hook["timeout"]]]
    entries = [
        h["timeout"]
        for g in json.loads((PHYLAX / "hooks" / "hooks.json").read_text())["hooks"]["PreToolUse"]
        for h in g["hooks"]
    ]
    assert options.BUDGET < max(guards) < core.DEADLINE < min(entries) - 5
    assert len(entries) == len(ENTRY)


@pytest.mark.parametrize("name", ENTRY)
def test_without_python3_the_call_is_refused_only_while_a_guard_may_be_on(world, tmp_path, name):
    bare = stub_dir(tmp_path, links=("sh", "grep"))
    assert world.bash(name, GOOD, PATH=bare) == ("allow", "")
    settings(world.home, "budget_mode", off=[SKIP])
    assert world.bash(name, GOOD, PATH=bare) == ("allow", "")
    settings(world.home, SKIP)
    kind, why = world.bash(name, GOOD, PATH=bare)
    assert kind == "deny" and "python3 is not on PATH" in why
    (tmp_path / "broken").mkdir()
    broken = stub_dir(tmp_path / "broken", {"python3": "exit 9"}, links=("sh", "grep"))
    kind, why = world.bash(name, GOOD, PATH=broken)
    assert kind == "deny" and "exit 9" in why
    # the other settings folder, and one that cannot be read
    settings(world.home)
    other = settings(world.home, SKIP, folder="other").parent
    refused(world.bash(name, GOOD, PATH=bare, CLAUDE_CONFIG_DIR=str(other)), "python3")
    if os.name != "nt" and os.geteuid():
        settings(world.home, off=[SKIP]).chmod(0)
        refused(world.bash(name, GOOD, PATH=bare), "python3")
        (world.home / ".claude" / "settings.json").chmod(0o600)
    # another hooks file has no option to turn it off
    settings(world.home)
    more = command_of(name).replace(f" {name} ", f" {name} /more.json ", 1)
    assert more != command_of(name)
    payload = SEND[name]("Bash", {"command": "ls"}, world.repo)
    refused(world.hook(name, payload, more, PATH=bare), "python3")


@pytest.mark.parametrize("name", ENTRY)
@pytest.mark.parametrize(
    ("file", "text", "says"),
    [
        ("guard_core.py", None, "No module named 'guard_core'"),
        ("engine_guard.py", '"\\', "SyntaxError"),
    ],
)
def test_an_install_that_is_broken_is_named(world, tmp_path, name, file, text, says):
    plugin = edited(tmp_path, lambda h: None)
    (plugin / "hooks" / file).unlink()
    if text is not None:
        (plugin / "hooks" / file).write_text(text)
    settings(world.home, SKIP)
    payload = SEND[name]("Bash", {"command": GOOD}, world.repo)
    kind, why = world.hook(name, payload, command_of(name, plugin))
    assert kind == "deny" and says in why


@pytest.mark.parametrize("name", ENTRY)
def test_a_missing_script_refuses_in_the_engines_own_shape(world, tmp_path, name):
    kind, why = world.hook(name, "{}", command_of(name, tmp_path / "gone"))
    assert kind == "deny" and "Reinstall phylax" in why


# --- where it is wired -------------------------------------------------------------------


def test_another_hooks_file_judges_the_call_too(world, tmp_path):
    """As the fleet's own guard is added: its file is Claude Code's managed settings."""
    more = tmp_path / "more.json"
    script = (
        "import json,sys; d=json.load(sys.stdin); sys.exit(2 if 'x' in str(d['tool_input']) else 0)"
    )
    hook = {"type": "command", "command": HOOK_PYTHON, "args": ["-c", script], "onFailure": "block"}
    more.write_text(
        json.dumps({"hooks": {"PreToolUse": [{"matcher": "Bash|Write|Edit", "hooks": [hook]}]}})
    )
    command = f'sh "{PHYLAX}/hooks/engine_guard.sh" agy "{more}"'
    data = agy("Bash", {"command": "ls x"}, world.repo)
    refused(world.hook("agy", data, command), "gave no reason")
    refused(world.hook("agy", recorded("edit_file"), command), "gave no reason")  # new.txt
    data = agy("Bash", {"command": "ls"}, world.repo)
    assert world.hook("agy", data, command) == ("allow", "")
    more.unlink()
    kind, why = world.hook("agy", data, command)
    assert kind == "deny" and str(more) in why


def test_a_hook_of_another_file_that_fails_refuses_and_names_the_file(world, tmp_path):
    """Whatever its onFailure says: Claude Code would let the call run on one that may fail."""
    data = agy("Bash", {"command": "ls"}, world.repo)
    for code, want in ((0, "allow"), (2, "deny"), (1, "deny")):
        command = hooks_file(tmp_path, command=f"echo why >&2; exit {code}")
        kind, why = world.hook("agy", data, command)
        assert kind == want and ("why" in why) == (code != 0)
        assert ("more.json" in why) == (code == 1) and "/config" not in why


def test_a_hook_that_leaves_a_process_behind_refuses(world, tmp_path):
    data = agy("Bash", {"command": "ls"}, world.repo)
    for code in (0, 2):
        command = hooks_file(tmp_path, command=f"sleep 30 & exit {code}", timeout=1)
        kind, why = world.hook("agy", data, command)
        assert kind == "deny" and "left a process running" in why


@pytest.mark.parametrize("form", ["shell", "exec", "args"])
def test_a_hook_kept_in_the_project_is_found_wherever_the_call_runs(world, tmp_path, form):
    script = world.repo / ".claude" / "hooks" / "no.sh"
    script.parent.mkdir(parents=True)
    script.write_text("#!/bin/sh\ngrep -q bad && { pwd >&2; exit 2; }\nexit 0\n")
    script.chmod(0o755)
    path = "${CLAUDE_PROJECT_DIR}/.claude/hooks/no.sh"
    command = {
        "shell": hooks_file(tmp_path, command=f'"{path}"'),
        "exec": hooks_file(tmp_path, command=path, args=[]),
        "args": hooks_file(tmp_path, command="sh", args=[path]),
    }[form]
    (world.repo / "sub").mkdir()
    for folder in (None, "sub", str(tmp_path)):
        for text, want in (("bad", "deny"), ("ls", "allow")):
            data = agy("Bash", {"command": text}, world.repo)
            data["toolCall"]["args"].pop("Cwd", None)
            if folder:
                data["toolCall"]["args"]["Cwd"] = folder
            kind, why = world.hook("agy", data, command, CLAUDE_PROJECT_DIR="/elsewhere")
            where = os.path.realpath(world.repo / (folder or "."))
            assert (kind, why) == (want, where if want == "deny" else ""), (folder, text)


DENIES = {
    "hookSpecificOutput": {**EVENT, "permissionDecision": "deny", "permissionDecisionReason": "why"}
}
ANSWERS = [
    # stdout, then the verdict on exit 0, 1 and 2 of a hook whose failure blocks, by
    # https://code.claude.com/docs/en/hooks#exit-code-output
    ("", "allow deny deny"),
    ("all good", "allow deny deny"),
    ("{half open", "allow deny deny"),
    ("half open}", "allow deny deny"),
    ('["a list"]', "allow deny deny"),
    ("{}", "allow deny deny"),
    ("{no json}", "deny deny deny"),
    ({"decision": "maybe"}, "deny deny deny"),
    ({"decision": "approve"}, "allow deny deny"),
    ({"decision": "block", "reason": "why"}, "deny deny deny"),
    ({"continue": False}, "deny deny deny"),
    ({"continue": True}, "allow deny deny"),
    ({"continue": "no"}, "deny deny deny"),
    ({"systemMessage": "note"}, "warn deny deny"),
    ({"systemMessage": 3}, "deny deny deny"),
    ({"reason": 3}, "deny deny deny"),
    ({"stopReason": 3}, "deny deny deny"),
    ({"hookSpecificOutput": {**EVENT, "additionalContext": "note"}}, "warn deny deny"),
    ({"hookSpecificOutput": 3}, "deny deny deny"),
    ({"hookSpecificOutput": []}, "deny deny deny"),
    ({"hookSpecificOutput": {}}, "allow deny deny"),
    ({"hookSpecificOutput": {"permissionDecision": "allow"}}, "deny deny deny"),
    ({"hookSpecificOutput": {"hookEventName": "Stop"}}, "deny deny deny"),
    ({"hookSpecificOutput": EVENT}, "allow deny deny"),
    (DENIES, "deny deny deny"),
    ({"hookSpecificOutput": {**EVENT, "permissionDecision": "deny"}}, "deny deny deny"),
    ({"hookSpecificOutput": {**EVENT, "permissionDecision": "allow"}}, "allow deny deny"),
    ({"hookSpecificOutput": {**EVENT, "permissionDecision": "ask"}}, "deny deny deny"),
    ({"hookSpecificOutput": {**EVENT, "permissionDecision": "defer"}}, "deny deny deny"),
    ({"hookSpecificOutput": {**EVENT, "permissionDecision": "no"}}, "deny deny deny"),
    ({"hookSpecificOutput": {**EVENT, "updatedInput": {}}}, "deny deny deny"),
]


@pytest.mark.parametrize(("out", "wants"), ANSWERS, ids=[str(row[0]) for row in ANSWERS])
def test_a_hooks_answer_counts_as_in_claude_code(core, out, wants):
    out = out if isinstance(out, str) else json.dumps(out)
    for code, want in enumerate(wants.split()):
        try:
            said = core.read(code, out, "err")
        except core.Broken as exc:
            said = core.failure(exc)
        assert (said.kind, bool(said.reason)) == (want, want != "allow"), (code, said)
        if want == "deny" and '"why"' in out:
            assert said.reason == "why"
        elif code == 2:
            assert said.reason == "err"


def hooks_file(tmp_path, matcher=None, **hook):
    more = tmp_path / "more.json"
    group = {"hooks": [{"type": "command", **hook}]} | (
        {} if matcher is None else {"matcher": matcher}
    )
    more.write_text(json.dumps({"hooks": {"PreToolUse": [group]}}))
    return f'sh "{PHYLAX}/hooks/engine_guard.sh" agy "{more}"'


@pytest.mark.parametrize(
    ("hook", "says"),
    [
        ({"type": "prompt", "prompt": "ok?"}, "not a command"),
        ({"type": "http", "url": "http://localhost"}, "not a command"),
        ({"command": "exit 0", "if": "Bash(rm *)"}, "'Bash(rm *)' alone"),
        ({"command": "exit 0", "shell": "powershell"}, "powershell"),
    ],
)
def test_a_hook_only_claude_code_can_run_refuses_and_says_so(world, tmp_path, hook, says):
    kind, why = world.hook(
        "agy", agy("Bash", {"command": "ls"}, world.repo), hooks_file(tmp_path, **hook)
    )
    assert kind == "deny" and says in why and "only Claude Code" in why


def test_a_background_hook_refuses_nothing(world, tmp_path):
    data = agy("Bash", {"command": "ls"}, world.repo)
    for key in ("async", "asyncRewake"):
        command = hooks_file(tmp_path, command="exit 2", onFailure="block", **{key: True})
        assert world.hook("agy", data, command) == ("allow", "")
    command = hooks_file(tmp_path, command="echo no >&2; exit 2", shell="bash")
    assert world.hook("agy", data, command) == ("deny", "no")


def test_a_hook_runs_in_the_calls_folder(world, tmp_path):
    command = hooks_file(tmp_path, command="pwd >&2; exit 2")
    data = agy("Bash", {"command": "ls"}, world.repo)
    assert world.hook("agy", data, command, cwd=tmp_path) == ("deny", os.path.realpath(world.repo))
    data = agy("Bash", {"command": "ls"}, tmp_path / "gone")
    assert world.hook("agy", data, command, cwd=tmp_path) == ("deny", os.path.realpath(tmp_path))


def test_a_matcher_with_other_signs_is_found_anywhere_in_the_name(world, tmp_path):
    data = agy("Bash", {"command": "ls"}, world.repo)
    for matcher, want in (
        ("as.", "deny"),
        ("^as.", "allow"),
        ("as", "allow"),
        ("Edit, Bash", "deny"),
    ):
        command = hooks_file(tmp_path, matcher, command="exit 2")
        assert world.hook("agy", data, command)[0] == want, matcher


def test_settings_with_a_byte_order_mark_are_read(world):
    path = settings(world.home, SKIP)
    path.write_text("\ufeff" + path.read_text(), encoding="utf-8")
    assert SKIP_WHY in world.bash("agy", BAD)[1]
    assert world.bash("agy", GOOD) == ("allow", "")


def test_the_copy_agy_plugin_install_makes_still_refuses(world, tmp_path):
    """agy 1.6.5 moves hooks/hooks.json into a file of its own form, keeps every other file, and
    runs the commands from the plugin folder with `./` for the plugin root (seen 2026-12)."""
    plugin = tmp_path / "converted"
    shutil.copytree(PHYLAX, plugin, ignore=shutil.ignore_patterns("__pycache__", "tests"))
    (plugin / "hooks" / "hooks.json").unlink()
    settings(world.home, SKIP)
    command = command_of("agy", pathlib.Path("."))
    kind, why = world.hook("agy", agy("Bash", {"command": BAD}, world.repo), command, cwd=plugin)
    assert kind == "deny" and SKIP_WHY in why


def test_the_engines_groups_match_no_tool_of_claude_codes(probes):
    ours = json.loads((PHYLAX / "hooks" / "hooks.json").read_text())["hooks"]["PreToolUse"]
    tools = ("Bash", "Monitor", "Agent", "Task", "Write", "Edit", "mcp__x__y")
    assert not [t for g in ours for t in tools if probes.matches(g["matcher"], t)]
    guards = json.loads((PHYLAX / "hooks" / "guards.json").read_text())["hooks"]
    assert guards.keys() == {"PreToolUse"}
    manifest = json.loads((PHYLAX / ".claude-plugin" / "plugin.json").read_text())
    assert manifest["hooks"] == "./hooks/guards.json"
    # Copilot reads .plugin/plugin.json before Claude Code's manifest, whose hooks are not for it:
    # https://docs.github.com/en/copilot/reference/copilot-cli-reference/cli-plugin-reference
    copilot = json.loads((PHYLAX / ".plugin" / "plugin.json").read_text())
    assert copilot.pop("hooks") == "./hooks/hooks.json"
    assert copilot == {key: manifest[key] for key in copilot} and "version" not in manifest
