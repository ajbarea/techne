"""Load the skill-shipped scripts as importable modules.

Skills ship standalone scripts, not packages, so there is nothing to install
and nothing on sys.path. Each one is loaded from its path by file.

Two ways of faking a subprocess are in use, and the split is deliberate. Use
pytest-subprocess (`fp`) to stand in for a command's output and to assert the
exact argv, which is what the catchup sweep needs across many gh and git calls.
Use monkeypatch where the assertion is about the environment a command runs in:
`fp.calls` records argv only, so it cannot see that the latex build sets
max_print_line, which is the line the log parsing depends on. A hook or script run as its
own process (the board hook on python3 3.9) gets `gh_stub`: a fake gh first on PATH, answering
from rules and logging every call.
"""

from __future__ import annotations

import functools
import importlib.util
import json
import os
import pathlib
import pwd
import re
import shlex
import shutil
import signal
import subprocess
import sys
import time
import tomllib
import types
from collections.abc import Callable, Iterable, Mapping

import pytest

# A passed run leaves nothing in the temporary folder; in CI, a skip that is not listed fails.
pytest_plugins = ["leftovers", "ci_skips"]

ROOT = pathlib.Path(__file__).resolve().parent.parent
SKILLS = ROOT / "plugins" / "techne" / "skills"
DOC_SKILLS = ROOT / "plugins" / "graphe" / "skills"
LATEX_SCRIPT = DOC_SKILLS / "latex" / "scripts" / "latex.py"
RENDER_SCRIPT = DOC_SKILLS / "pdf" / "scripts" / "render.py"
SWEEP_SCRIPT = SKILLS / "catchup" / "scripts" / "sweep.py"
SLIDES_SCRIPT = DOC_SKILLS / "slides" / "scripts" / "slides.py"
HYGIENE_SCRIPT = SKILLS / "sisters" / "scripts" / "hygiene.py"
AGENTS_MD_SCRIPT = SKILLS / "sisters" / "scripts" / "agents_md.py"
CLEANUP_SCRIPT = ROOT / "plugins" / "techne" / "_shared" / "cleanup.py"
LOGCHECK_SCRIPT = SKILLS / "logging" / "scripts" / "logcheck.py"
REPO_META_SCRIPT = SKILLS / "docsync" / "scripts" / "repo_meta.py"
BOARD_SCRIPT = SKILLS / "board" / "scripts" / "board.py"
PROSE_SCRIPT = ROOT / "plugins" / "graphe" / "_shared" / "prose_check.py"
COHESION_SCRIPT = ROOT / "plugins" / "graphe" / "_shared" / "cohesion_check.py"
LESSON_LINK_SCRIPT = ROOT / "plugins" / "graphe" / "_shared" / "lesson_link.py"
CALIBRATE_SCRIPT = ROOT / "plugins" / "graphe" / "_shared" / "cohesion_calibrate.py"
DOKIMASIA_SCRIPT = ROOT / "plugins" / "dokimasia" / "skills" / "check" / "scripts" / "dokimasia.py"
DOCTOR_LIB = ROOT / "plugins" / "techne" / "_shared" / "doctor_lib.py"
SCHOLARLY_SCRIPT = ROOT / "plugins" / "techne" / "_shared" / "scholarly.py"
REPO_KIND_SCRIPT = ROOT / "plugins" / "techne" / "_shared" / "repo_kind.py"
GOLD_RUNNER = ROOT / "scripts" / "heuresis_gold.py"

# The doctors and hooks run on the user's system python3; `make test-hooks-oldest` sets this
# to python3 3.9.
HOOK_PYTHON = os.environ.get("TECHNE_GUARD_PYTHON", sys.executable)

# The PDF read-back tests (web deck export, markdown render) use poppler's pdftotext and pdfinfo.
# A machine without it declares so with TECHNE_NO_POPPLER=1; test_slides_web.py fails otherwise.
NO_POPPLER = os.environ.get("TECHNE_NO_POPPLER") == "1"
HAVE_POPPLER = not NO_POPPLER and all(shutil.which(t) for t in ("pdftotext", "pdfinfo"))
needs_poppler = pytest.mark.skipif(
    not HAVE_POPPLER, reason="no poppler (declared by TECHNE_NO_POPPLER)"
)


def hook_env(
    on: Iterable[str] | Mapping[str, str] = (), drop: tuple[str, ...] = (), **extra: str
) -> dict[str, str]:
    """A plugin hook's environment: ours without any inherited CLAUDE_PLUGIN_OPTION_* or DROP
    prefix and without the developer's global or system git config (where a phylax.* key
    would switch a guard off), each ON option set ("true" for a key, or the value a mapping
    gives), then EXTRA."""
    if isinstance(on, str):
        raise TypeError("hook_env takes a list of option keys or a mapping, not one string")
    env = {
        k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE_PLUGIN_OPTION_", *drop))
    }
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    values = on if isinstance(on, Mapping) else dict.fromkeys(on, "true")
    env.update({f"CLAUDE_PLUGIN_OPTION_{key.upper()}": value for key, value in values.items()})
    env.update(extra)
    return env


def hook_events(plugin: str, root: pathlib.Path = ROOT) -> dict[str, list[dict]]:
    """Every hook group PLUGIN registers, by event: those of hooks/hooks.json and of the file its
    manifest names, which Claude Code merges."""
    folder = root / "plugins" / plugin
    manifest = json.loads((folder / ".claude-plugin" / "plugin.json").read_text())
    files = ["hooks/hooks.json", *([manifest["hooks"]] if "hooks" in manifest else [])]
    events: dict[str, list[dict]] = {}
    for file in files:
        for event, groups in json.loads((folder / file).read_text())["hooks"].items():
            events.setdefault(event, []).extend(groups)
    return events


def hook_handlers(plugin: str, event: str, matcher: str | None = None) -> list[dict]:
    """The handlers PLUGIN registers for EVENT, in groups matching MATCHER."""
    groups = hook_events(plugin).get(event, [])
    return [
        h
        for g in groups
        if matcher in (None, g.get("matcher"), *g.get("matcher", "").split("|"))
        for h in g["hooks"]
    ]


def hook_shell(
    plugin: str, handler: Mapping, python: str | None = HOOK_PYTHON, root: pathlib.Path = ROOT
) -> str:
    """HANDLER's shell-form command with ROOT's plugin folder filled in, and each python3 that
    runs a script (`exec python3 "..."` or `python3 "..."`) run on PYTHON (None keeps the PATH
    lookup, for a test that python3 never starts)."""
    shell = handler["command"].replace("${CLAUDE_PLUGIN_ROOT}", str(root / "plugins" / plugin))
    if python is None:
        return shell
    return re.sub(r'(?<![\w-])python3 (?=")', lambda _: f"{shlex.quote(python)} ", shell)


def load_phylax_hooks(monkeypatch, *names: str) -> list[types.ModuleType]:
    """The phylax hook modules NAMES, imported fresh from plugins/phylax/hooks in this process,
    and removed from sys.modules and sys.path after the test, so module state one test sets
    never reaches the next. The modules they import from that folder load fresh too."""
    hooks = ROOT / "plugins" / "phylax" / "hooks"
    for path in hooks.glob("*.py"):
        # Setting then deleting records the name's state before the test, which teardown
        # restores: gone if it was gone, the earlier module if there was one.
        monkeypatch.setitem(sys.modules, path.stem, types.ModuleType(path.stem))
        monkeypatch.delitem(sys.modules, path.stem)
    monkeypatch.syspath_prepend(str(hooks))
    return [importlib.import_module(name) for name in names]


@pytest.fixture
def judge_here(monkeypatch, capsys):
    """Runs the git guard on (command, folder, options) in this process and gives its JSON output,
    or None when it is silent: a whole table of cases in seconds, where a process for each takes
    a minute. scripts/mutation.py runs such a test first when pyproject.toml names it or its name
    sorts first, and it ends most mutants at once, one that loops included."""
    (checks,) = load_phylax_hooks(monkeypatch, "git_checks")

    def late(signum: int, frame: object) -> None:
        raise TimeoutError("one command took over 10 s")

    def judge(command: str, cwd: pathlib.Path, on: Iterable[str]) -> dict | None:
        with monkeypatch.context() as m:
            env = hook_env(on)
            for key in set(os.environ) - set(env):
                m.delenv(key)
            for key, value in env.items():
                m.setenv(key, value)
            signal.alarm(10)
            try:
                code = checks.check({"cwd": str(cwd)}, command)
            finally:
                signal.alarm(0)
        said = capsys.readouterr()
        assert code == 0, said.err
        return json.loads(said.out) if said.out else None

    was = signal.signal(signal.SIGALRM, late)
    yield judge
    signal.signal(signal.SIGALRM, was)


def assert_log_line(row: dict, **own) -> None:
    """ROW is the whole of one line a phylax hook logged: it passes the shared log schema, and
    apart from what differs in each run it holds OWN and nothing else. A line above INFO says in
    its message which guard it is about."""
    import jsonschema

    shared = ROOT / "plugins/techne/skills/logging/templates/shared"
    schema = json.loads((shared / "log_schema.json").read_text())
    jsonschema.Draft202012Validator(schema).validate(row)
    assert list(row)[: len(schema["required"])] == schema["required"]
    run = {"ts": row["ts"], "run_id": row["run_id"], "service": "phylax", "version": "checkout"}
    assert row == {**run, **own}
    if own["level"] != "INFO":
        assert own.get("guard", "block_secrets") in row["message"]


def run_hook_handler(
    plugin: str,
    handler: Mapping,
    stdin: str,
    env: Mapping[str, str],
    cwd: pathlib.Path | None = None,
) -> subprocess.CompletedProcess:
    """Run HANDLER through sh, as Claude Code runs a shell-form hook."""
    return subprocess.run(
        ["sh", "-c", hook_shell(plugin, handler)],
        input=stdin,
        capture_output=True,
        text=True,
        env=dict(env),
        cwd=cwd,
        check=False,
        timeout=60,
    )


# One doctor output line: a check, an indented fix, or the closing result.
DOCTOR_LINE = re.compile(
    r"^(ok|missing|optional|n/a) [^\s:]+: .+$"
    r"|^  fix( \((Debian/Ubuntu|macOS)\))?: .+$"
    r"|^result: (ready|missing .+)$"
)

# Published text must not carry a personal address or a path from someone's machine.
EMAIL = re.compile(
    r"[\w.+-]+@(?!(?:[\w-]+\.)*example\.(?:com|edu|org)(?![\w-]*\.\w))[\w-]+\.[A-Za-z][\w.]*"
)
MACHINE_PATH = re.compile(r"/(?:home|mnt|Users)/|[A-Za-z]:\\Users")


def stub_dir(
    root: pathlib.Path, stubs: Mapping[str, str] | None = None, links: Iterable[str] = ()
) -> str:
    """A PATH holding only the given stubs and links to chosen real tools.

    A stub body is POSIX sh after a `#!/bin/sh` line; anything it runs besides sh builtins
    must be named by absolute path, since PATH holds only this directory.
    """
    bindir = root / "stub-bin"
    if bindir.exists():
        shutil.rmtree(bindir)  # each call defines the whole PATH
    bindir.mkdir()
    for name, body in (stubs or {}).items():
        script = bindir / name
        script.write_text(f"#!/bin/sh\n{body}\n")
        script.chmod(0o755)
    for name in links:
        real = shutil.which(name)
        assert real, f"{name} is needed on this machine to build the stub PATH"
        (bindir / name).symlink_to(real)
    return str(bindir)


def fake_chromium(
    root: pathlib.Path, revision: str = "1243", body: str = "echo 'Chromium 150.0.7871.0'"
) -> pathlib.Path:
    """The headless-shell executable `playwright install chromium` puts under `root`."""
    exe = root / f"chromium_headless_shell-{revision}" / "chrome-headless-shell-linux64"
    exe.mkdir(parents=True, exist_ok=True)
    exe = exe / "chrome-headless-shell"
    exe.write_text(f"#!/bin/sh\n{body}\n")
    exe.chmod(0o755)
    return exe


def run_doctor(
    script: pathlib.Path,
    *args: str,
    path: str,
    home: pathlib.Path,
    cwd: pathlib.Path | None = None,
    env: Mapping[str, str] | None = None,
    proc: pathlib.Path | None = None,
    start: Mapping[str, str | None] | None = None,
) -> subprocess.CompletedProcess:
    """Run a doctor the way the setup skill does: on the system python3, in a bare env. phylax's
    looks for its session in PROC, a stand-in for /proc made by claude_session(). That session has
    the same env, with START over it, where None takes a variable out. Its administrator set
    nothing: what this machine's did is not read, nor Windows asked, which can take over 10 s."""
    base = {
        "PATH": path,
        "HOME": str(home),
        "LANG": "C.UTF-8",
        "TECHNE_DOCTOR_OS": "debian",
        "TECHNE_DOCTOR_WSL": "0",
        "PLAYWRIGHT_BROWSERS_PATH": str(home / "ms-playwright"),
    }
    argv = [str(script)]
    env = {**base, **(env or {})}
    if proc:
        told = {k: v for k, v in env.items() if k not in IN_A_COMMAND} | dict(start or {})
        words = [f"{name}={value}" for name, value in told.items() if value is not None]
        write_words(proc / "42" / "environ", words)
        folders = [str(script.parent), str(script.parents[3] / "_shared")]
        # Whether later imports write caches is again up to the doctor.
        code = (
            f"import runpy, sys; sys.path[:0] = {folders}; sys.dont_write_bytecode = True;"
            f" import installed, pathlib; installed.PROC = pathlib.Path({str(proc)!r});"
            " installed.MANAGED = installed.WINDOWS = installed.REG = ();"
            " installed.PROFILES = installed.PROC / 'no-profiles';"
            " sys.dont_write_bytecode = False; del sys.argv[0];"
            " runpy.run_path(sys.argv[0], run_name='__main__')"
        )
        argv = ["-c", code, str(script)]
    return subprocess.run(
        [HOOK_PYTHON, *argv, *args],
        cwd=cwd or home,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )


# What a Bash command gets from Claude Code and the session's own process does not have.
IN_A_COMMAND = (
    *("CLAUDE_PID", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_MESSAGING_SOCKET"),
    "CLAUDE_CODE_SESSION_ID",
)
# The file Claude Code keeps for that session, and its line in /proc.
SESSION_FILE = {"pid": 42, "procStart": "7", "sessionId": "0b7c", "kind": "interactive"}
STAT = f"42 (claude) S 1 {'0 ' * 17}7 0 0\n"


def followed_session(runtime: pathlib.Path, lost: str | None = None) -> None:
    """What the restart hook keeps in RUNTIME about that session's process, once it has followed it
    from its start. LOST says why it will never restart it."""
    folder = runtime / f"phylax-restart-{os.getuid()}"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    (folder / "saved-42-7.json").write_text(json.dumps({"lost": lost}))


def write_words(path: pathlib.Path, words: Iterable[str]) -> None:
    path.write_bytes(b"".join(os.fsencode(word) + b"\0" for word in words))


def claude_session(proc: pathlib.Path, stub: str, *flags: str, **env: str) -> Mapping[str, str]:
    """What a Bash command gets from the Claude Code session it runs in. The session is described in
    PROC as in Linux's /proc: it starts now, with FLAGS and ENV, and its program is STUB. Its
    session file is in PROC too, which PHYLAX_RESTART_SESSIONS can name."""
    program, folder = proc.with_name(f"{proc.name}-claude"), proc / "42"
    shutil.rmtree(proc, ignore_errors=True)
    for process in (folder, proc / "self"):
        (process / "ns").mkdir(parents=True)
        (process / "ns" / "mnt").symlink_to("mnt:[1]")
        (process / "root").symlink_to("/")
        (process / "limits").write_text("Max processes 100 100 processes\n")
        (process / "status").write_text("Name:\tx\nUmask:\t0022\nUid:\t1\t1\t1\t1\n")
    program.write_text(f"#!/bin/sh\n{stub}\n")
    program.chmod(0o755)
    write_words(folder / "cmdline", ["claude", *flags])
    write_words(folder / "environ", [f"{k}={v}" for k, v in env.items()])
    (folder / "exe").symlink_to(program)
    (folder / "stat").write_text(STAT)
    (proc / "sessions").mkdir()
    (proc / "sessions" / "42.json").write_text(json.dumps(SESSION_FILE))
    socket = proc / "42.sock"
    socket.write_text("")
    return {**env, **dict(zip(IN_A_COMMAND, ("42", "cli", str(socket), "0b7c"), strict=True))}


def claude_stub(
    plugins: list[dict] | None, version: str = "2.1.296", invalid: Iterable[str] = ()
) -> str:
    """A stand-in for the claude command, whose `plugin list --json` names PLUGINS and whose
    `doctor` names the INVALID settings, or the bad file the setup doctor makes to try it."""
    listed = shlex.quote(json.dumps(plugins))
    head = "Claude Code doctor\n\nInvalid settings\n"
    bad = shlex.quote(head + "".join(f"- {line}\n" for line in invalid) + "\nend")
    own = shlex.quote(head + "- settings.json \u203a disableAllHooks: Expected boolean\n\nend")
    return f"""case "$*" in
*"plugin list --json") printf '%s\\n' {listed} ;;
*doctor)
  line= file=$CLAUDE_CONFIG_DIR/settings.json
  [ ! -f "$file" ] || IFS= read -r line < "$file"
  case $line in *'"a text"'*) printf '%s\\n' {own} ;; *) printf '%s\\n' {bad} ;; esac ;;
*) echo "{version} (Claude Code)" ;;
esac"""


def doctor_lines(proc: subprocess.CompletedProcess) -> dict[str, tuple[str, str]]:
    """{check name: (status, detail)}, after asserting every line is in the doctor format."""
    assert "Traceback" not in proc.stderr, proc.stderr
    lines = proc.stdout.splitlines()
    assert lines and lines[-1].startswith("result: "), proc.stdout
    bad = [line for line in lines if not DOCTOR_LINE.match(line)]
    assert not bad, bad
    found: dict[str, tuple[str, str]] = {}
    for line in lines:
        if line.startswith(("  ", "result: ")):
            continue
        status, _, rest = line.partition(" ")
        name, _, detail = rest.partition(": ")
        found[name] = (status, detail)
    return found


def doctor(
    script: pathlib.Path,
    tmp_path: pathlib.Path,
    home: pathlib.Path,
    *args: str,
    stubs: Mapping[str, str] | None = None,
    links: Iterable[str] = (),
    cwd: pathlib.Path | None = None,
    env: Mapping[str, str] | None = None,
) -> tuple[subprocess.CompletedProcess, dict[str, tuple[str, str]]]:
    """Run a doctor on a PATH of just these stubs and links; (process, parsed lines)."""
    path = stub_dir(tmp_path, stubs, links)
    proc = run_doctor(script, *args, path=path, home=home, cwd=cwd, env=env)
    return proc, doctor_lines(proc)


# The variables a git hook exports that point git at a repository.
GIT_REPO_VARS = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_COMMON_DIR",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_PREFIX",
)


@pytest.fixture(autouse=True, scope="session")
def _no_inherited_env():
    """Unset, for the whole suite, variables the launching shell exports that change what a
    test sees.

    - The repo-locating git variables: from a worktree a hook exports them as absolute paths,
      so a test's `git init` in tmp_path would act on the real repo instead.
    - TRACEPARENT: a launcher that exports one (the fleet does) adds trace_id and span_id to
      every row phylax logs in-process, and exact-row tests then fail.
    """
    with pytest.MonkeyPatch.context() as mp:
        for var in (*GIT_REPO_VARS, "TRACEPARENT"):
            mp.delenv(var, raising=False)
        yield


@pytest.fixture(autouse=True)
def _private_state_home(monkeypatch, tmp_path):
    """Every test, and every hook it runs (hook_env copies os.environ), writes state under
    tmp_path, never the user's ~/.local/state (phylax's denied-calls log, secret-gate log)."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg-state"))


REAL_HOME = pathlib.Path(pwd.getpwuid(os.getuid()).pw_dir)
REAL_ROSTER = REAL_HOME / ".claude" / "techne.toml"  # what no test may ever clean

# Programs kept in the home folder, under the setting each reads for its place, looked up once,
# before the home is replaced: https://playwright.dev/docs/browsers#managing-browser-binaries and
# https://rust-lang.github.io/rustup/environment-variables.html. Not CARGO_HOME, which can hold
# credentials.toml; an offline build needs nothing from it.
CACHES = REAL_HOME / ("Library/Caches" if sys.platform == "darwin" else ".cache")
TOOLS = {
    name: os.environ.get(name) or str(folder)
    for name, folder in {
        "PLAYWRIGHT_BROWSERS_PATH": CACHES / "ms-playwright",
        "RUSTUP_HOME": REAL_HOME / ".rustup",
    }.items()
    if name in os.environ or folder.is_dir()
}


@pytest.fixture(autouse=True)
def _empty_home(tmp_path, monkeypatch, tmp_path_factory):
    """Every test, and every script it runs, has an empty home: no roster of repos, no login.
    tmp_path comes first, and so goes last: pytest removes a passed test's folder with os.open,
    which some tests patch.
    Only the programs in TOOLS are still found. It starts in an empty folder too: a git call that
    loses its `-C PATH` would otherwise act on the checkout the suite runs in."""
    start = tmp_path_factory.mktemp("cwd")
    monkeypatch.chdir(start)
    # git looks no higher, should pytest's temporary folder itself stand in a checkout
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(start.parent))
    for name, folder in TOOLS.items():
        monkeypatch.setenv(name, folder)
    monkeypatch.setenv("HOME", str(tmp_path_factory.mktemp("empty-home")))


def locked_versions(lock: pathlib.Path) -> dict[str, set[str]]:
    """Package name -> the versions a uv.lock pins for it."""
    out: dict[str, set[str]] = {}
    for pkg in tomllib.loads(lock.read_text())["package"]:
        out.setdefault(pkg["name"], set()).add(pkg.get("version", ""))
    return out


def _load(name: str, path: pathlib.Path) -> types.ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader, f"cannot load {path}"
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


# Registered in sys.modules, so every client that imports polite_http shares this one copy.
polite_http = _load("polite_http", ROOT / "plugins" / "techne" / "_shared" / "polite_http.py")


class Sleeps(list):
    """Seconds polite_http would have slept. `now` is its fake clock, advanced by each sleep."""

    now = 1_000_000.0


@pytest.fixture(autouse=True)
def slept(monkeypatch, tmp_path):
    """No test waits on a real host interval or touches the user's pacing stamps."""
    waits = Sleeps()

    def sleep(seconds: float) -> None:
        waits.append(seconds)
        waits.now += seconds

    monkeypatch.setenv("TECHNE_POLITE_DIR", str(tmp_path / "polite-http"))
    monkeypatch.setattr(polite_http, "_sleep", sleep)
    monkeypatch.setattr(polite_http, "_now", lambda: waits.now)
    monkeypatch.setattr(polite_http, "_ROBOTS", {})
    return waits


@pytest.fixture(scope="session")
def lx() -> types.ModuleType:
    return _load("techne_latex", LATEX_SCRIPT)


@pytest.fixture(scope="session")
def rn() -> types.ModuleType:
    """render.py imports typst lazily, so the module loads without the wheel."""
    return _load("techne_render", RENDER_SCRIPT)


@pytest.fixture(scope="session")
def sw() -> types.ModuleType:
    return _load("techne_sweep", SWEEP_SCRIPT)


@pytest.fixture(scope="session")
def rk() -> types.ModuleType:
    return _load("techne_repo_kind", REPO_KIND_SCRIPT)


@pytest.fixture(scope="session")
def meta() -> types.ModuleType:
    return _load("techne_repo_meta", REPO_META_SCRIPT)


@pytest.fixture(scope="session")
def sl() -> types.ModuleType:
    return _load("techne_slides", SLIDES_SCRIPT)


def load_hygiene(name: str) -> types.ModuleType:
    """hygiene.py, which removes worktrees, without this machine's list of repos. A test that
    reaches a removal by mistake, or because the guard it is about is broken, then finds none."""
    module = _load(name, HYGIENE_SCRIPT)
    vars(module)["TECHNE_TOML"] = pathlib.Path(os.devnull) / "techne.toml"  # never exists
    for entry in ("run_auto", "apply", "remove_folder"):
        vars(module)[entry] = never_on_the_real_roster(module, getattr(module, entry))
    return module


def never_on_the_real_roster(module: types.ModuleType, entry: types.FunctionType) -> Callable:
    """ENTRY, a way to a removal, failing the test when it would act on this machine's repos. It
    stands here, not in hygiene.py: a check inside the code under test breaks along with it."""

    @functools.wraps(entry)
    def checked(*args, **kwargs):
        if os.path.realpath(module.TECHNE_TOML) == os.path.realpath(REAL_ROSTER):
            pytest.fail(f"{entry.__name__} was called with this machine's own roster")
        return entry(*args, **kwargs)

    return checked


@pytest.fixture(scope="session")
def hy() -> types.ModuleType:
    return load_hygiene("techne_hygiene")


@pytest.fixture(scope="session")
def am() -> types.ModuleType:
    return _load("techne_agents_md", AGENTS_MD_SCRIPT)


@pytest.fixture(scope="session")
def pc() -> types.ModuleType:
    return _load("techne_prose_check", PROSE_SCRIPT)


@pytest.fixture(scope="session")
def cc() -> types.ModuleType:
    return _load("techne_cohesion_check", COHESION_SCRIPT)


@pytest.fixture(scope="session")
def ll() -> types.ModuleType:
    return _load("techne_lesson_link", LESSON_LINK_SCRIPT)


@pytest.fixture(scope="session")
def cal() -> types.ModuleType:
    return _load("techne_cohesion_calibrate", CALIBRATE_SCRIPT)


@pytest.fixture(scope="session")
def dk() -> types.ModuleType:
    return _load("techne_dokimasia", DOKIMASIA_SCRIPT)


@pytest.fixture(scope="session")
def pb() -> types.ModuleType:
    """The board's shared module, registered as project_board so board.py imports this copy."""
    return _load("project_board", ROOT / "plugins" / "techne" / "_shared" / "project_board.py")


@pytest.fixture(scope="session")
def bd(pb: types.ModuleType) -> types.ModuleType:
    return _load("techne_board", BOARD_SCRIPT)


@pytest.fixture
def gates():
    """Reduce findings to the (severity, gate) pairs a test actually asserts on."""

    def _gates(found) -> set[tuple[str, str]]:
        return {(f.severity, f.gate) for f in found}

    return _gates


@pytest.fixture
def write_log(tmp_path):
    """Write a .log beside a fake source and hand back its path."""

    def _write(body: str, stem: str = "doc") -> pathlib.Path:
        log = tmp_path / f"{stem}.log"
        log.write_text(body, encoding="utf-8")
        return log

    return _write


GH_STUB = ROOT / "tests" / "fixtures" / "gh_stub.py"


class GhStub:
    """A fake gh on PATH plus a HOME and cache under tmp_path; see fixtures/gh_stub.py."""

    def __init__(self, tmp_path: pathlib.Path) -> None:
        self.home = tmp_path / "home"
        (self.home / ".claude").mkdir(parents=True)
        bin_dir = tmp_path / "bin"
        bin_dir.mkdir()
        shim = bin_dir / "gh"
        shim.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{GH_STUB}" "$@"\n')
        shim.chmod(0o755)
        self.log = tmp_path / "gh-calls.jsonl"
        self.rules_file = tmp_path / "gh-rules.json"
        self.rules([])
        self.env = {
            "PATH": f"{bin_dir}{os.pathsep}/usr/bin{os.pathsep}/bin",
            "HOME": str(self.home),
            "XDG_CACHE_HOME": str(tmp_path / "cache"),
            "XDG_STATE_HOME": str(tmp_path / "state"),
            "LANG": "C.UTF-8",
            "PYTHONDONTWRITEBYTECODE": "1",
            "GH_STUB_LOG": str(self.log),
            "GH_STUB_RULES": str(self.rules_file),
        }

    def rules(self, rules: list[dict]) -> None:
        self.rules_file.write_text(json.dumps(rules))

    def config(self, text: str) -> None:
        (self.home / ".claude" / "techne.toml").write_text(text)

    def calls(self) -> list[dict]:
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def argvs(self) -> list[list[str]]:
        return [c["argv"] for c in self.calls()]


@pytest.fixture
def gh_stub(tmp_path: pathlib.Path) -> GhStub:
    return GhStub(tmp_path)


BOARD_TOML = '[board]\nowner = "ajbarea"\nnumber = 7\n'
BOARD_OPTIONS = {"Idea": "o_idea", "Issue": "o_issue", "In PR": "o_pr", "Merged": "o_merged",
                 "Live": "o_live"}  # fmt: skip


def board_rules(options: Mapping[str, str] = BOARD_OPTIONS) -> list[dict]:
    """gh answers for a board whose Status field holds OPTIONS: its IDs, field-list, item-add
    (item id PVTI_<n> from the URL's number), the two mutations (node N_<n> becomes item
    PVTI_<n>), and a membership query that finds no item on the board."""
    fields = {
        "fields": [
            {"id": "F_TITLE", "name": "Title", "type": "ProjectV2Field"},
            {
                "id": "F_STATUS",
                "name": "Status",
                "type": "ProjectV2SingleSelectField",
                "options": [{"id": i, "name": n} for n, i in options.items()],
            },
        ],
        "totalCount": 2,
    }
    status = {k: v for k, v in fields["fields"][1].items() if k in ("id", "options")}
    ids = {"data": {"repositoryOwner": {"projectV2": {"id": "PVT_7", "field": status}}}}
    rules: list[dict] = [
        {"match": ["api", "graphql", "owner=ajbarea"], "stdout": json.dumps(ids)},
        {"match": ["project", "field-list"], "stdout": json.dumps(fields)},
        {"match": ["api", "graphql", "field=F_STATUS"], "stdout": '{"data": {}}'},
    ]
    for n in range(1, 10):
        rules.append(
            {
                "match": ["project", "item-add", f"*/{n}"],
                "stdout": json.dumps({"id": f"PVTI_{n}", "type": "Issue"}),
            }
        )
        added = {"data": {"addProjectV2ItemById": {"item": {"id": f"PVTI_{n}"}}}}
        rules.append(
            {
                "match": ["api", "graphql", "project=PVT_7", f"content=N_{n}"],
                "stdout": json.dumps(added),
            }
        )
    absent = {"data": {"resource": {"projectItems": {"nodes": []}}}}
    rules.append({"match": ["api", "graphql"], "stdout": json.dumps(absent)})
    return rules


def board_edits(stub: GhStub) -> list[tuple[str, str]]:
    """(item id, option id) for each Status that was set, all on board PVT_7's Status field."""
    out = []
    for argv in stub.argvs():
        values = dict(a.split("=", 1) for a in argv if "=" in a)
        if "option" in values:
            assert (values["project"], values["field"]) == ("PVT_7", "F_STATUS")
            out.append((values["item"], values["option"]))
    return out


def proc_state(pid: int) -> str:
    """The /proc state letter of PID, or "Z" once it is gone (reaped between two reads too)."""
    try:
        with open(f"/proc/{pid}/stat") as f:
            return f.read().rsplit(")", 1)[1].split()[0]
    except OSError:
        return "Z"


def assert_gone(pid: int) -> None:
    """Fail unless PID has exited (a zombie counts: init reaps it later) within 2 s; it is
    killed afterwards either way."""
    try:
        for _ in range(40):
            if proc_state(pid) == "Z":
                return
            time.sleep(0.05)
        raise AssertionError(f"process {pid} is still running")
    finally:
        try:
            os.kill(pid, 9)
        except ProcessLookupError:
            pass


# test_hook_latency.py appends one line per case it timed; the run's summary prints them, so a CI
# log shows each hook's ratio to the python3 floor beside its budget.
LATENCY_LINES = pytest.StashKey[list[str]]()


def pytest_terminal_summary(terminalreporter, exitstatus, config):
    lines = config.stash.get(LATENCY_LINES, [])
    if lines:
        terminalreporter.section("hook latency (median, ratio to the python3 floor)")
        for line in lines:
            terminalreporter.write_line(line)
