#!/usr/bin/env python3
"""Show which phylax options are on, prove each one works by sending its hook one bad and one good
call (probes.py), and check what each one needs, with the fix for each gap.

Runs on the system python3 (3.9 or newer, standard library only) and installs nothing.
Usage: python3 doctor.py KEY=VALUE ...  (the setup skill passes each option's value)
       test_ggshield=true  also test ggshield, which sends the made-up key to GitGuardian
"""

from __future__ import annotations

import functools
import json
import os
import shlex
import signal
import stat
import sys
import time
from collections.abc import Sequence
from pathlib import Path

sys.dont_write_bytecode = True  # a doctor leaves no file behind, not even in the plugin cache
PLUGIN = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(PLUGIN / "_shared"), str(Path(__file__).resolve().parent)]
import doctor_lib as d  # noqa: E402  # ty: ignore[import-not-found]
import installed as host  # noqa: E402
import probes  # noqa: E402

HOOKS = PLUGIN / "hooks"
OPTIONS = (
    "block_attribution_trailers",
    "block_commits_md",
    "warn_main_checkout_commit",
    "block_secrets",
    "block_long_bodies",
    "block_skipped_hooks",
    "block_piped_gate",
    "block_background_loops",
    "block_pkill_full",
    "require_subagent_model",
    "email_greeting",
    "check_sent_drafts",
    "restart_on_update",
    "budget_mode",
)
# Budget mode's numbers and paths, passed through as text, and two that are no option of the
# user's: ${CLAUDE_PLUGIN_DATA} and ${CLAUDE_PROJECT_DIR}, the folder the session started in.
OWN = ("plugin_data", "project")
VALUES = (
    "budget_lean_pace",
    "budget_lean_used",
    "budget_frugal_pace",
    "budget_frugal_used",
    "budget_state_file",
    "email_timezone",
    *OWN,
)
# The git guards: they need git and may run from the mod.
GUARDS = (
    "block_attribution_trailers",
    "block_commits_md",
    "warn_main_checkout_commit",
    "block_secrets",
    "block_long_bodies",
    "block_skipped_hooks",
    "block_piped_gate",
)
# The command-shape guards: python3 only, no git, and no mod.
SHAPES = ("block_background_loops", "block_pkill_full")
MOD_ADDED = (2, 1, 287)
# 2.1.288 fixed a mod's tool.call hook breaking Bash in subagents that run in a worktree.
MOD_MINIMUM = (2, 1, 288)
# 2.1.295 added a hook's onFailure, which phylax sets so a guard that crashes refuses the call.
FAIL_CLOSED_ADDED = (2, 1, 295)
TEST_GGSHIELD = "test_ggshield=true"
HOOK_FALLBACK = "the command hook runs the guards on any version"
RESTART_OFF = "restart_on_update is off"
RESTART_LINES = ("proc", "launcher", "claude", "session-file", "state-dir")
# This session, which look() takes out of the environment: the hook gets both from Claude Code.
PID, SESSION = (os.environ.get(name, "") for name in ("CLAUDE_PID", "CLAUDE_CODE_SESSION_ID"))
NOT_SEEN = (
    "this check starts the hooks itself, so it cannot see whether Claude Code obeys them in this"
    " session, the guard mod at work, what a folder added with /add-dir switches on, or what the"
    " session keeps from a setting or a plugin that has changed since; the hooks for Antigravity"
    " and for the restart itself are compared with the shipped ones, not run; a few calls do not"
    " prove that a guard catches every form of a command"
)
NOT_WORKING = (
    "fix: clear the other missing lines first; if this one stays, reinstall phylax with /plugin,"
    " then run /reload-plugins"
)


def parse_options(argv: Sequence[str]) -> dict[str, bool | str | None]:
    """KEY=VALUE pairs, read as the hooks read them: on only for exactly `true`. An unset
    option arrives empty or as its literal placeholder (None); any other value is kept as
    text, so the report can name it, and is off."""
    values: dict[str, bool | str | None] = {key: None for key in OPTIONS}
    for arg in argv:
        key, sep, value = arg.partition("=")
        if sep and key in values:
            unset = value == "" or value.startswith("${user_config.")
            values[key] = {"true": True, "false": False}.get(value, None if unset else value)
    return values


def parse_values(argv: Sequence[str]) -> dict[str, str]:
    """The VALUES keys' raw text; an unset one arrives empty or as its literal placeholder."""
    found = dict.fromkeys(VALUES, "")
    for arg in argv:
        key, sep, value = arg.partition("=")
        if sep and key in found and not value.startswith("${"):
            found[key] = value
    return found


def option_line(key: str, value: bool | str | None) -> d.Check:
    if value is True:
        return d.Check(d.OK, key, "on")
    if value is False:
        state = "off"
    elif value is None:
        state = "not set, so off"
    else:
        state = f"set to {value!r}, which the hooks do not read as true, so off"
    return d.Check(d.NA, key, f"{state}; switch it on in /config under the phylax plugin's options")


def proven(key: str, result: probes.Result, off: tuple[set[str], set[str]]) -> d.Check:
    """An option that is on, with what its probe showed. OFF holds the git config keys that
    switch guards off for every repo, and for the current one."""
    name = probes.git_key(key)
    everywhere, here = (key in GUARDS and name.lower() in keys for keys in off)
    if everywhere:
        detail = f"on in /config, but the user's git config sets {name} to false for every repo"
        return d.Check(d.NA, key, detail)
    if not result.works:
        return d.Check(d.MISSING, key, f"on, but {result.detail}", (NOT_WORKING,))
    note = f"; switched off in this repo by its git config ({name})" if here else ""
    return d.Check(d.OK, key, f"on and {result.detail}{note}")


def option_lines(
    options: dict[str, bool | str | None], values: dict[str, str] | None, ggshield: bool = False
) -> list[d.Check]:
    """A line for each option. Those that are on are tested, all at once."""
    on = [key for key in OPTIONS if options[key] is True]
    given = {k: v for k, v in (values or parse_values(())).items() if k not in OWN}
    results = probes.run(PLUGIN, on, given, ggshield)
    if "block_secrets" in results and uses_ggshield() and not ggshield:
        result = results["block_secrets"]
        partly = f"{result.detail}; tested with gitleaks only, not with the ggshield you use"
        results["block_secrets"] = result._replace(detail=partly)
    off = (set(), set())
    if any(key in GUARDS for key in on):
        off = (probes.off_in_git(Path(os.path.abspath(os.sep))), probes.off_in_git(Path(".")))
    return [
        proven(key, results[key], off) if key in results else option_line(key, options[key])
        for key in OPTIONS
    ]


def hooks_file() -> d.Check:
    """Whether every file in hooks/ is the one this version ships, whatever the calls showed."""
    changed = host.changes(PLUGIN)
    if not changed:
        return d.Check(d.OK, "hooks-file", "every file in hooks/ is the one this version ships")
    detail = f"hooks/ is not the one this version ships: {'; '.join(changed)}"
    return d.Check(d.MISSING, "hooks-file", detail, (host.REINSTALL,))


def uses_ggshield() -> bool:
    """Whether block_secrets scans commits with ggshield, as secret_scan.py decides it."""
    return bool(os.environ.get("GITGUARDIAN_API_KEY") and d.which("ggshield"))


def ggshield_line(asked: bool) -> d.Check:
    """A test of ggshield sends the made-up key to GitGuardian, so it runs only when ASKED."""
    if not uses_ggshield():
        return d.Check(d.NA, "ggshield", "not in use, so gitleaks scans every commit")
    if asked:
        detail = "tested on the block_secrets line, in place of gitleaks"
        return d.Check(d.NA, "ggshield", detail)
    detail = (
        "not tested: it scans your commits, and a test would send a made-up key to GitGuardian;"
        " block_secrets was tested with gitleaks"
    )
    fix = f"fix: to send it, run this doctor again with {TEST_GGSHIELD} added"
    return d.Check(d.OPTIONAL, "ggshield", detail, (fix,))


@functools.lru_cache(maxsize=1)
def claude_version() -> tuple[tuple[int, ...] | None, str]:
    """The Claude Code version on PATH, or None and why it could not be read (run once: the
    mod and fail-closed lines both read it)."""
    claude = d.which("claude")
    if not claude:
        return None, "claude is not on PATH, so its version is unknown"
    code, out = d.run([claude, "--version"])
    version = d.parse_version(out) if code == 0 else None
    if version is None:
        return None, f"could not read the Claude Code version ({d.first_line(out) or 'no output'})"
    return version, ""


def fail_closed(platform: d.Platform, refusing_on: bool) -> d.Check:
    """Whether this Claude Code honours the guards' onFailure, so a broken guard refuses."""
    if not refusing_on:
        return d.Check(d.NA, "fail-closed", "no refusing guard is on")
    version, why = claude_version()
    if version is None:
        return d.Check(d.OPTIONAL, "fail-closed", f"{why}; a guard that crashes may let calls run")
    if version < FAIL_CLOSED_ADDED:
        detail = (
            f"Claude Code {d.fmt_version(version)} ignores onFailure (added in"
            f" {d.fmt_version(FAIL_CLOSED_ADDED)}), so a guard that crashes or times out lets the"
            " call run; update"
        )
        return d.Check(
            d.OPTIONAL, "fail-closed", detail, d.fix_lines(platform, d.FIXES["claude-update"])
        )
    return d.Check(
        d.OK,
        "fail-closed",
        f"Claude Code {d.fmt_version(version)} refuses a call when its guard crashes or times out",
    )


def mod_missing() -> str:
    """Why this copy of phylax has no guard mod for Claude Code to load, or nothing."""
    try:
        named = json.loads((HOOKS / "hooks.json").read_text(encoding="utf-8")).get("modules") or []
    except (OSError, ValueError, AttributeError):
        named = []
    if not named:
        return "hooks.json names no mod"
    for name in named:
        try:
            if not (HOOKS / name).read_text(encoding="utf-8").strip():
                return f"hooks/{Path(name).name} is empty"
        except OSError:
            return f"hooks/{Path(name).name} cannot be read"
    return ""


def mod(platform: d.Platform, guards_on: bool) -> d.Check:
    if not guards_on:
        return d.Check(d.NA, "mod", "no guard is on")
    missing = mod_missing()
    if missing:
        detail = f"{missing}; the command hook checks every command instead"
        return d.Check(d.OPTIONAL, "mod", detail, (host.REINSTALL,))
    version, why = claude_version()
    if version is None:
        return d.Check(d.OPTIONAL, "mod", f"{why}; {HOOK_FALLBACK}")
    if version < MOD_ADDED:
        detail = (
            f"Claude Code {d.fmt_version(version)} predates mods ({d.fmt_version(MOD_ADDED)});"
            " the command hook runs the guards instead"
        )
        return d.Check(d.OPTIONAL, "mod", detail, d.fix_lines(platform, d.FIXES["claude-update"]))
    if version < MOD_MINIMUM:
        detail = (
            f"Claude Code {d.fmt_version(version)} loads the guard mod, but its Bash hook breaks"
            f" Bash in worktree subagents until {d.fmt_version(MOD_MINIMUM)}; update"
        )
        return d.Check(d.OPTIONAL, "mod", detail, d.fix_lines(platform, d.FIXES["claude-update"]))
    return d.Check(d.OK, "mod", f"Claude Code {d.fmt_version(version)} can load the guard mod")


def budget_module():
    sys.path.insert(0, str(HOOKS))
    import budget as module

    return module


def budget(values: dict[str, str]) -> d.Check:
    """The level budget mode reads now and the file it read, or what to do about the file."""
    module = budget_module()
    env = {f"CLAUDE_PLUGIN_OPTION_{k.upper()}": v for k, v in values.items() if k not in OWN}
    if os.environ.get("CLAUDE_CONFIG_DIR"):
        env["CLAUDE_CONFIG_DIR"] = os.environ["CLAUDE_CONFIG_DIR"]
    reading = module.level(env, time.time())
    found = module.settings(env)
    notes = [f"{key} not a number from 0 to 100, so its default" for key in found.bad]
    notes += list(found.conflicts)
    now = time.time()
    who = module.role(os.environ, now)
    routed = "routed by budget mode" if who.applies else f"normal routing ({who.reason})"
    notes.append(f"this session is {who.name}, {routed}")
    until = module.paused_until(os.environ, now)
    if until is not None and not who.reason.startswith("paused"):
        notes.append(f"opted-in sessions paused until {module.clock(until)}")
    extra = "".join(f"; {note}" for note in notes)
    if reading.note == "no snapshot yet":
        config = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude")
        data = values.get("plugin_data") or os.path.join(config, "plugins", "data", "phylax-techne")
        copy = shlex.quote(os.path.join(data, "budget_snapshot.py"))
        target = f" {shlex.quote(reading.path)}" if values.get("budget_state_file") else ""
        fix = (
            "fix: put the snapshot in front of your status line in settings.json (cat keeps it"
            f' rendering if the copy is missing): "command": "{{ python3 {copy}{target} || cat; }}'
            ' | <your status line command>", or with no status line of your own'
            f' "python3 {copy}{target} > /dev/null" (the copy appears at the next session start)'
        )
        detail = f"no snapshot yet at {reading.path}, so normal{extra}"
        return d.Check(d.OPTIONAL, "budget", detail, (fix,))
    if reading.note.startswith(("unreadable", "no rate_limits")):
        fix = f"fix: check {reading.path} is the file the status line step writes"
        detail = f"{reading.note} at {reading.path}, so normal{extra}"
        return d.Check(d.OPTIONAL, "budget", detail, (fix,))
    if reading.note.startswith("snapshot "):
        fix = (
            "fix: check the status line step still runs; any response on this account refreshes it"
        )
        detail = f"{reading.note} at {reading.path}, so normal{extra}"
        return d.Check(d.OPTIONAL, "budget", detail, (fix,))
    # A live reading, or every window past its reset (normal until the next response).
    shown = module.why(reading) or reading.note
    return d.Check(d.OK, "budget", f"{reading.level}: {shown}; read {reading.path}{extra}")


def stale_restart():
    sys.path.insert(0, str(HOOKS))
    import stale_restart as module  # ty: ignore[import-not-found]

    return module


def proc() -> d.Check:
    root = stale_restart().PROC
    if root.is_dir():
        return d.Check(d.OK, "proc", str(root))
    return d.Check(
        d.MISSING,
        "proc",
        f"no {root}; restart_on_update works on Linux and WSL only, so switch it off in /config",
    )


def launcher(platform: d.Platform) -> d.Check:
    """Judged by the hook's own launcher_for(), from this session's environment."""
    module = stale_restart()
    pane = os.environ.get("TMUX_PANE", "")
    found = module.launcher_for(pane.startswith("%"))
    if found == "tmux":
        return d.Check(d.OK, "launcher", f"this session runs in tmux at {d.which('tmux')}")
    if found == "wt":
        return d.Check(d.OK, "launcher", "this session runs in Windows Terminal")
    detail = (
        "restart_on_update only restarts a session running inside tmux or Windows Terminal"
        f" under WSL; start Claude Code inside tmux (see {d.CONFIG_DOCS}#restart-on-update)"
    )
    fixes = () if d.which("tmux") else d.fix_lines(platform, d.FIXES["tmux"])
    return d.Check(d.MISSING, "launcher", detail, (*fixes, "fix: tmux new-session claude"))


def session_file() -> d.Check:
    """Judged by the hook's own live_session(), in the folder where the hook looks, and by what
    makes the hook hold this session for as long as it runs."""
    module = stale_restart()
    path = module.SESSIONS / f"{PID}.json"
    why = module.folder_blocker()
    if why:
        return d.Check(d.MISSING, "session-file", why, (host.NEW,))
    session = module.read_json(path)
    if module.live_session(session, SESSION):
        why = module.watch_blocker(session)
        if why:
            why = f"the hook never restarts this session: {why}"
            return d.Check(d.MISSING, "session-file", why, (host.NEW,))
        return d.Check(d.OK, "session-file", str(path))
    detail = f"{path} does not describe this session, so the hook never restarts it"
    return d.Check(d.MISSING, "session-file", detail, (host.NEW,))


def state_dir() -> d.Check:
    """Judged by the hook's own state_ok(), without creating the directory."""
    module = stale_restart()
    path = module.STATE
    quoted = shlex.quote(str(path))
    own = "set XDG_RUNTIME_DIR to a directory of your own"
    lost = f"{path} is not a folder that the hook can make and find again; {own}"
    if not path.is_absolute():
        return d.Check(d.MISSING, "state-dir", lost)
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        if os.access(path.parent, os.W_OK | os.X_OK):
            return d.Check(d.OK, "state-dir", f"{path} is created on first use")
        return d.Check(d.MISSING, "state-dir", lost)
    except OSError as exc:
        return d.Check(d.MISSING, "state-dir", f"{path}: {exc.strerror}")
    if stat.S_ISLNK(st.st_mode):
        detail = f"{path} is a symlink, so the hook ignores it"
        return d.Check(d.MISSING, "state-dir", detail, (f"fix: rm {quoted}",))
    if not stat.S_ISDIR(st.st_mode):
        return d.Check(d.MISSING, "state-dir", f"{path} is not a directory", (f"fix: rm {quoted}",))
    if st.st_uid != os.getuid():
        return d.Check(
            d.MISSING,
            "state-dir",
            f"{path} belongs to another user, so the hook ignores it; {own}",
        )
    if not module.state_ok(path) or not os.access(path, os.R_OK | os.W_OK | os.X_OK):
        detail = f"{path} is open to other users, or not to you"
        return d.Check(d.MISSING, "state-dir", detail, (f"fix: chmod 700 {quoted}",))
    return d.Check(d.OK, "state-dir", str(path))


def timezone(name: str) -> d.Check:
    """email_greeting reads the clock in this zone; an unknown name refuses every draft."""
    if not name:
        return d.Check(d.OK, "email-timezone", "this machine's local time")
    try:
        from zoneinfo import ZoneInfo

        ZoneInfo(name)
    except Exception as exc:  # zoneinfo raises several types for a bad key
        return d.Check(
            d.MISSING,
            "email-timezone",
            f"{name!r} is not a time zone this system knows ({type(exc).__name__})",
            ("fix: set email_timezone in /config to an IANA name such as America/New_York",),
        )
    return d.Check(d.OK, "email-timezone", name)


def denied_calls(logging_on: bool) -> d.Check:
    """Denials and linked next calls logged in the last 7 days (hooks/denial_log.py)."""
    if not logging_on:
        return d.Check(d.NA, "denied-calls", "all guards are off")
    state = os.environ.get("XDG_STATE_HOME", "")
    if not state.startswith("/"):  # unset or relative: the XDG default, as the hooks read it
        state = os.path.expanduser("~/.local/state")
    log = Path(state) / "phylax" / "denied-calls.jsonl"
    since = time.time() - 7 * 86400
    counts = {"deny": 0, "next_call": 0}
    for path in (log.with_suffix(".jsonl.1"), log):  # the rotated file may still hold this week
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    try:
                        row = json.loads(line)
                    except ValueError:
                        continue
                    event = row.get("event") if isinstance(row, dict) else None
                    epoch = row.get("epoch") if isinstance(row, dict) else None
                    if event in counts and isinstance(epoch, (int, float)) and epoch >= since:
                        counts[event] += 1
        except FileNotFoundError:
            continue
        except OSError as exc:
            return d.Check(d.MISSING, "denied-calls", f"cannot read {path}: {exc.strerror}")
    return d.Check(
        d.OK,
        "denied-calls",
        f"{counts['deny']} denials, {counts['next_call']} with the next call, in the last 7 "
        f"days ({log})",
    )


def look(project: str) -> host.Look:
    """What the session is. From here on this process has the environment of its hooks, so every
    test and every line below shows what they get."""
    try:
        seen = host.look(Path.cwd(), project)
        if seen.env is not None:
            os.environ.clear()
            os.environ.update(seen.env)
            if hasattr(time, "tzset"):
                time.tzset()
        return seen
    except Exception as exc:
        why = f"the check itself failed ({type(exc).__name__}: {exc})"
        return host.Look([host.Problem(why, host.REINSTALL)], [], None)


def checks(
    platform: d.Platform,
    options: dict[str, bool | str | None],
    values: dict[str, str] | None = None,
    ggshield: bool = False,
) -> list[d.Check]:
    guards_on = any(options[key] is True for key in GUARDS)
    model_on = options["require_subagent_model"] is True
    greeting_on = options["email_greeting"] is True
    # A Stop hook: the message is already shown, and Claude Code ignores onFailure there.
    drafts_on = options["check_sent_drafts"] is True
    restart_on = options["restart_on_update"] is True
    budget_on = options["budget_mode"] is True
    shapes_on = any(options[key] is True for key in SHAPES)
    any_on = any(options[key] is True for key in OPTIONS)
    seen = look((values or parse_values(()))["project"]) if any_on else None
    found = option_lines(options, values, ggshield)
    # These lines read the hook's own module, which could hang or end this check if it is broken.
    works = {check.name for check in found if check.status == d.OK}
    if seen:
        found.append(d.guarded("hooks-file", True, hooks_file))
        found.append(host.hooks_on(seen))
        found.append(d.guarded(host.INSTALLED, True, lambda: host.installed(PLUGIN, seen)))
    else:
        found += [
            d.Check(d.NA, name, "every option is off")
            for name in ("hooks-file", host.HOOKS_ON, host.INSTALLED)
        ]
    found.append(d.guarded("mod", False, lambda: mod(platform, guards_on)))
    blocking_on = any(options[key] is True for key in GUARDS if key != "warn_main_checkout_commit")
    refusing_on = blocking_on or shapes_on or model_on or greeting_on
    found.append(d.guarded("fail-closed", False, lambda: fail_closed(platform, refusing_on)))
    if any_on:
        found.append(
            d.program(
                platform,
                "python3",
                "python3",
                version_argv=d.PYTHON_VERSION_ARGV,
                minimum=(3, 9),
                why="the hooks run on the system python3",
            )
        )
    else:
        found.append(d.Check(d.NA, "python3", "every option is off, so no hook starts python3"))
    if guards_on:
        found.append(d.program(platform, "git", "git"))
    else:
        found.append(d.Check(d.NA, "git", "no guard is on"))
    if options["block_secrets"] is True:
        found.append(
            d.program(
                platform,
                "gitleaks",
                "gitleaks",
                version_argv=("version",),
                minimum=(8, 19, 0),
                why="block_secrets refuses every commit and push while no scanner is installed",
            )
        )
    else:
        found.append(d.Check(d.NA, "gitleaks", "block_secrets is off"))
    if options["block_secrets"] is True:
        found.append(ggshield_line(ggshield))
    else:
        found.append(d.Check(d.NA, "ggshield", "block_secrets is off"))
    if restart_on and "restart_on_update" not in works:
        skipped = "not checked, since restart_on_update does not work"
        found += [d.Check(d.NA, name, skipped) for name in RESTART_LINES]
    elif restart_on:
        found += [
            d.guarded("proc", True, proc),
            d.guarded("launcher", True, lambda: launcher(platform)),
            d.program(
                platform, "claude", "claude", why="restart_on_update starts the claude on PATH"
            ),
            d.guarded("session-file", True, session_file),
            d.guarded("state-dir", True, state_dir),
        ]
    else:
        found += [d.Check(d.NA, name, RESTART_OFF) for name in RESTART_LINES]
    if greeting_on:
        found.append(timezone((values or parse_values(()))["email_timezone"].strip()))
    else:
        found.append(d.Check(d.NA, "email-timezone", "email_greeting is off"))
    if budget_on and "budget_mode" not in works:
        found.append(d.Check(d.NA, "budget", "not checked, since budget_mode does not work"))
    elif budget_on:
        found.append(d.guarded("budget", False, lambda: budget(values or parse_values(()))))
    else:
        found.append(d.Check(d.NA, "budget", "budget_mode is off"))
    found.append(d.guarded("denied-calls", False, lambda: denied_calls(refusing_on or drafts_on)))
    found.append(d.Check(d.NA, "not-seen", NOT_SEEN))
    return found


def main(argv: Sequence[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    options, values = parse_options(args), parse_values(args)
    return d.report(checks(d.detect_platform(), options, values, TEST_GGSHIELD in args))


def end(signum: int, frame: object) -> None:
    signal.signal(signum, signal.SIG_IGN)  # a second one must not cut the clean-up short
    sys.exit(128 + signum)


if __name__ == "__main__":
    # A stopped check still deletes its temporary folder: SystemExit runs the clean-up.
    for name in ("SIGTERM", "SIGHUP"):
        if hasattr(signal, name) and signal.getsignal(getattr(signal, name)) != signal.SIG_IGN:
            signal.signal(getattr(signal, name), end)
    sys.exit(main())
