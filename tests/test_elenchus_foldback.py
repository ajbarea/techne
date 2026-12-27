"""foldback.sh's window: it waits on an open fold PR, moves only when a fold PR merged, and
writes nothing on a dry run. It finds claude and uv where systemd's PATH has neither, and names
a missing one before it does anything else. Stand-ins for gh, claude and uv and a local repo take
the place of the real ones, so no session starts and nothing reaches GitHub."""

from __future__ import annotations

import datetime as dt
import fcntl
import getpass
import grp
import json
import os
import pathlib
import subprocess
import time

import pytest
from conftest import ROOT

FOLDBACK = ROOT / "plugins" / "techne" / "skills" / "elenchus" / "scripts" / "foldback.sh"
CATALOG = "plugins/techne/skills/elenchus/references/bug-classes.md"
OLD = "2026-10-01T00:00:00+00:00"
PENDING_UNTIL = "2026-10-20T00:00:00+00:00"

GH = r"""#!/bin/bash
# A stand-in for gh: prints what the real one would print after its --jq filter.
case "$1 $2" in
"pr list") echo "${STUB_OPEN:-0}" ;;
"pr view")
    [ -n "${STUB_FAIL:-}" ] && { echo "gh: could not resolve" >&2; exit 1; }
    echo "${STUB_STATE:-MERGED}" ;;
"issue list") echo 0 ;;
"repo list") echo "techne, pharos" ;;
"issue create") echo "$*" >>"$STUB_DIR/created" ;;
"api -X") ;;
*) echo "unexpected gh $*" >&2; exit 9 ;;
esac
"""


# A stand-in for claude: the one edit a curation session makes, and where it ran from.
CLAUDE = f"""#!/bin/bash
echo "$0 $*" >>"$STUB_DIR/claude-ran"
echo "- an incident" >>{CATALOG}
"""
UV = '#!/bin/bash\necho "$*" >>"$STUB_DIR/uv-ran"\n'
# What a systemd user service gets: no folder of the user's own (#639).
SYSTEM_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"


# The user's shell, without the machine's own /etc/profile: that may put claude on PATH.
LOGIN_SHELL = """#!/bin/bash
[ "$1" = -lic ] || exit 9
exec /bin/bash --noprofile --rcfile "$HOME/.bash_profile" -ic "$2"
"""


def program(path: pathlib.Path, text: str) -> pathlib.Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    path.chmod(0o755)
    return path


def git(cwd: pathlib.Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


@pytest.fixture(scope="session")
def system(tmp_path_factory) -> pathlib.Path:
    """The machine's system programs, without a claude or uv it may have there."""
    tools = tmp_path_factory.mktemp("system")
    for folder in SYSTEM_PATH.split(":"):
        for source in pathlib.Path(folder).glob("*"):
            if source.name not in ("claude", "uv") and not (tools / source.name).is_symlink():
                (tools / source.name).symlink_to(source)
    return tools


@pytest.fixture
def world(tmp_path, system):
    origin = tmp_path / "origin.git"
    seed = tmp_path / "seed"
    (seed / CATALOG).parent.mkdir(parents=True)
    (seed / CATALOG).write_text("<!-- budget: 100 words -->\n# Catalog\n")
    git(seed.parent, "init", "-q", "-b", "main", str(seed))
    git(seed, "-c", "user.email=t@t", "-c", "user.name=t", "add", "-A")
    git(seed, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "seed")
    git(tmp_path, "clone", "-q", "--bare", str(seed), str(origin))
    repo = tmp_path / "techne"
    git(tmp_path, "clone", "-q", str(origin), str(repo))
    bin_dir, home = tmp_path / "bin", tmp_path / "home"
    program(bin_dir / "gh", GH)
    program(home / ".local" / "bin" / "uv", UV)
    program(home / ".local" / "bin" / "claude", CLAUDE)
    state = tmp_path / "state"
    return {"repo": repo, "bin": bin_dir, "state": state, "dir": state / "elenchus",
            "home": home, "stub": tmp_path, "system": system,
            "shell": program(tmp_path / "login-shell", LOGIN_SHELL)}  # fmt: skip


def run(world, **env) -> subprocess.CompletedProcess:
    """The fold-back with the environment of a systemd user service and an empty home, so a
    claude or uv of the machine the tests run on is never found."""
    full = {
        "HOME": str(world["home"]),
        "LANG": "C.UTF-8",
        "PATH": f"{world['bin']}:{world['system']}",
        "PYTHONDONTWRITEBYTECODE": "1",
        "SHELL": str(world["shell"]),
        "STUB_DIR": str(world["stub"]),
        "XDG_STATE_HOME": str(world["state"]),
        **env,
    }
    world["ran"] = subprocess.run(
        ["bash", str(FOLDBACK), str(world["repo"])],
        env=full,
        input="",
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    return world["ran"]


def seed_state(world, pending: str | None = None) -> None:
    world["dir"].mkdir(parents=True, exist_ok=True)
    (world["dir"] / "last-fold").write_text(OLD + "\n")
    if pending is not None:
        (world["dir"] / "pending").write_text(pending)


def log(world) -> str:
    path = world["dir"] / "foldback.log"
    ran = world["ran"]
    assert path.exists(), f"no log; the run exited {ran.returncode} and said: {ran.stderr}"
    return path.read_text()


def plan_since(world) -> str:
    (plan,) = world["dir"].glob("plan-*.json")
    return json.loads(plan.read_text())["since"]


def test_an_open_fold_pr_holds_the_window(world):
    seed_state(world, f"{PENDING_UNTIL} chore/catalog-fold-2026-10-20\n")
    assert run(world, STUB_OPEN="1").returncode == 0
    assert (world["dir"] / "last-fold").read_text().strip() == OLD
    assert (world["dir"] / "pending").exists()
    assert "still open" in log(world)


def test_a_merged_fold_pr_moves_the_window_to_its_end(world):
    seed_state(world, f"{PENDING_UNTIL} chore/catalog-fold-2026-10-20\n")
    assert run(world, STUB_STATE="MERGED").returncode == 0, log(world)
    assert plan_since(world) == PENDING_UNTIL
    assert not (world["dir"] / "pending").exists()


def test_a_fold_pr_closed_unmerged_keeps_the_window(world):
    seed_state(world, f"{PENDING_UNTIL} chore/catalog-fold-2026-10-20\n")
    assert run(world, STUB_STATE="CLOSED").returncode == 0, log(world)
    assert plan_since(world) == OLD  # its findings are read again


def test_a_dry_run_writes_nothing(world):
    seed_state(world, f"{PENDING_UNTIL} chore/catalog-fold-2026-10-20\n")
    assert run(world, STUB_STATE="MERGED", ELENCHUS_DRY_RUN="1").returncode == 0, log(world)
    assert (world["dir"] / "last-fold").read_text().strip() == OLD
    assert (world["dir"] / "pending").exists()


@pytest.mark.parametrize(
    ("pending", "env", "message"),
    [
        (f"{PENDING_UNTIL} chore/catalog-fold-2026-10-20\n", {"STUB_FAIL": "1"}, "pending kept"),
        ("", {}, "empty or damaged"),
    ],
)
def test_an_unreadable_pending_fold_stops_and_keeps_state(world, pending, env, message):
    seed_state(world, pending)
    assert run(world, **env).returncode == 1
    assert (world["dir"] / "pending").exists()
    assert (world["dir"] / "last-fold").read_text().strip() == OLD
    assert message in log(world)


def test_a_second_run_waits_for_the_first(world):
    seed_state(world)
    lock = world["dir"] / "foldback.lock"
    with lock.open("w") as fh:
        held = subprocess.Popen(["flock", "-x", str(lock), "sleep", "5"])
        try:
            # Wait until flock holds the lock, not a fixed sleep that load can outlast.
            deadline = time.monotonic() + 10
            while True:
                with lock.open() as probe:
                    try:
                        fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    except BlockingIOError:
                        break
                    fcntl.flock(probe, fcntl.LOCK_UN)
                assert held.poll() is None and time.monotonic() < deadline, "flock never locked"
                time.sleep(0.01)
            assert run(world).returncode == 0
            assert "another fold-back is running" in log(world)
        finally:
            held.kill()
            fh.close()


def finding(world, pr: int = 1, cls: str = "boundary-input") -> None:
    """One finding in the window, so the run has something to curate."""
    when = dt.datetime.now(dt.UTC) - dt.timedelta(hours=1)
    record = {"ts": when.isoformat(), "repo": "techne", "pr": str(pr),
              "round": 1, "severity": "Blocking", "class": cls, "line": "x"}  # fmt: skip
    world["dir"].mkdir(parents=True, exist_ok=True)
    with (world["dir"] / "findings.jsonl").open("a") as ledger:
        ledger.write(json.dumps(record) + "\n")


def ran(world, tool: str) -> str:
    path = world["stub"] / f"{tool}-ran"
    return path.read_text() if path.exists() else ""


# Where an install puts claude, by the home it is in: the native installer, npm under nvm (two
# Node versions: the newest counts, by number and not by letter), and a folder only the user's
# own shell knows.
INSTALLS = {
    "native": (".local/bin", {}),
    "nvm": (".nvm/versions/node/v24.10.0/bin", {".nvm/versions/node/v24.9.0/bin": CLAUDE}),
    "login shell": ("tools/node/bin", {}),
}


@pytest.mark.parametrize("install", INSTALLS)
def test_the_timer_finds_claude_wherever_it_is_installed(world, install):
    (world["home"] / ".local" / "bin" / "claude").unlink()
    folder, others = INSTALLS[install]
    claude = program(world["home"] / folder / "claude", CLAUDE)
    for other, text in others.items():
        program(world["home"] / other / "claude", text)
    if install == "login shell":
        # As a stock .bashrc does: return early unless the shell is interactive, and be chatty.
        (world["home"] / ".bash_profile").write_text(". ~/.bashrc\n")
        (world["home"] / ".bashrc").write_text(
            "case $- in *i*) ;; *) return ;; esac\necho welcome\n"
            'PATH="$PATH:$HOME/tools/node/bin"\n'
            'trap "echo bye; echo $HOME; echo /usr/bin/env" EXIT\n'
        )
    seed_state(world)
    finding(world)
    proc = run(world, ELENCHUS_DRY_RUN="1")
    assert proc.returncode == 0, log(world)
    assert ran(world, "claude").split(" ")[0] == str(claude)
    assert "pytest" in ran(world, "uv")  # uv is not on systemd's PATH either
    assert "would commit, push and open a PR" in log(world)


@pytest.mark.parametrize("missing", ["claude", "uv"])
def test_a_missing_program_is_named_before_anything_is_done(world, missing):
    (world["home"] / ".local" / "bin" / missing).unlink()
    seed_state(world)
    for pr in (1, 2, 3):  # three PRs: the class would get an issue
        finding(world, pr)
    proc = run(world)
    assert proc.returncode == 1
    assert f"cannot find {missing}" in log(world)
    for place in (world["system"], ".local/bin", ".nvm/versions/node", world["shell"]):
        assert str(place) in log(world)
    assert f"cannot find {missing}" in proc.stderr  # and in the journal
    assert not (world["stub"] / "created").exists()
    assert not (world["repo"] / ".claude" / "worktrees").exists()
    assert ran(world, "claude") == ""
    assert (world["dir"] / "last-fold").read_text().strip() == OLD


def test_a_failed_run_says_why_in_the_journal_and_removes_its_worktree(world):
    program(
        world["home"] / ".local" / "bin" / "claude", "#!/bin/bash\necho not signed in\nexit 1\n"
    )
    seed_state(world)
    finding(world)
    proc = run(world)
    assert proc.returncode == 1
    assert "not signed in" in proc.stderr and "curation session failed" in proc.stderr
    assert not list((world["repo"] / ".claude" / "worktrees").glob("*"))


def test_a_cleanup_that_fails_does_not_hide_why_the_run_failed(world):
    program(
        world["home"] / ".local" / "bin" / "claude", "#!/bin/bash\necho not signed in\nexit 1\n"
    )
    program(world["bin"] / "rm", "#!/bin/bash\necho cannot remove >&2\nexit 1\n")
    seed_state(world)
    finding(world)
    proc = run(world)
    assert proc.returncode == 1
    assert "not signed in" in proc.stderr and "curation session failed" in proc.stderr
    assert "cannot remove" in proc.stderr


def test_a_shell_that_hangs_does_not_hang_the_run(world):
    """The user's own startup files run when claude is looked for, and may wait for a terminal."""
    (world["home"] / ".local" / "bin" / "claude").unlink()
    shell = program(world["stub"] / "sh", "#!/bin/bash\ntrap '' TERM\nsleep 40\n")
    seed_state(world)
    start = time.monotonic()
    assert run(world, SHELL=str(shell), ELENCHUS_SHELL_SECONDS="1").returncode == 1
    assert time.monotonic() - start < 20
    assert "cannot find claude" in log(world)


def test_a_path_a_startup_file_prints_is_not_taken_for_the_program(world):
    """A profile that prints its home and a tool's path passed them off as claude."""
    (world["home"] / ".local" / "bin" / "claude").unlink()
    other = program(world["home"] / "claude-tools" / "run", "#!/bin/bash\n")
    gone = world["home"] / "gone" / "claude"
    folder = world["home"] / "a-folder" / "claude"
    folder.mkdir(parents=True)
    text = program(world["home"] / "notes" / "claude", "not a program\n")
    text.chmod(0o644)
    (world["home"] / ".bash_profile").write_text(
        f"echo $HOME; echo /usr/bin/env; echo {other}; echo {gone}; echo {folder}; echo {text}\n"
    )
    seed_state(world)
    finding(world)
    assert run(world).returncode == 1
    assert "cannot find claude" in log(world)
    assert not (world["repo"] / ".claude" / "worktrees").exists()


@pytest.mark.parametrize("place", [".local/bin", ".nvm/versions/node/v24.1.0/bin", "tools"])
@pytest.mark.parametrize("mode", [0o757, 0o777])
def test_a_program_others_could_replace_is_refused_and_named(world, place, mode):
    """The job runs claude with the user's sign-in, so the file must be the user's own."""
    (world["home"] / ".local" / "bin" / "claude").unlink()
    claude = program(world["home"] / place / "claude", CLAUDE)
    (world["home"] / ".bash_profile").write_text(f"PATH=$PATH:{world['home']}/tools\n")
    program(world["bin"] / "uv", UV)  # uv is found, whatever .local/bin allows
    claude.parent.chmod(mode)
    seed_state(world)
    finding(world)
    assert run(world).returncode == 1
    assert f"not using {claude}: another user can write to it or to its folder" in log(world)
    assert "cannot find claude" in log(world) and ran(world, "claude") == ""


def test_a_program_file_others_can_write_to_is_refused(world):
    claude = world["home"] / ".local" / "bin" / "claude"
    claude.chmod(0o757)
    seed_state(world)
    assert run(world).returncode == 1
    assert f"not using {claude}: another user can write to it" in log(world)
    assert ran(world, "claude") == ""


def test_a_folder_of_the_users_own_group_is_accepted(world):
    """Where the user's files get a group of their own (umask 002), 775 is still theirs alone."""
    folder = world["home"] / ".local" / "bin"
    folder.chmod(0o775)
    own = folder.group() == getpass.getuser()
    seed_state(world)
    assert run(world).returncode == (0 if own else 1), log(world)


def test_a_folder_another_group_can_write_to_is_refused(world):
    others = [g for g in os.getgroups() if grp.getgrgid(g).gr_name != getpass.getuser()]
    if not others:
        pytest.skip("this user is in no group but its own")
    folder = world["home"] / ".local" / "bin"
    os.chown(folder, -1, others[0])
    folder.chmod(0o775)
    seed_state(world)
    assert run(world).returncode == 1
    assert "another user can write to it or to its folder" in log(world)


def tools_without(world, missing: str) -> str:
    """A PATH with the system programs the script starts with, MISSING left out."""
    tools = world["stub"] / "tools"
    tools.mkdir()
    for folder in ("/usr/bin", "/bin"):
        for name in ("bash", "cat", "date", "dirname", "flock", "git", "grep", "id", "mkdir", "mv",
                     "python3", "setsid", "sort", "stat", "tail", "timeout"):  # fmt: skip
            source = pathlib.Path(folder, name)
            if source.exists() and name != missing and not (tools / name).exists():
                (tools / name).symlink_to(source)
    if missing != "gh":
        program(tools / "gh", GH)
    return str(tools)


@pytest.mark.parametrize("missing", ["gh", "git", "python3"])
def test_a_missing_system_program_is_named_too(world, missing):
    seed_state(world)
    shell = program(world["stub"] / "sh", "#!/bin/bash\n")
    proc = run(world, PATH=tools_without(world, missing), SHELL=str(shell))
    assert proc.returncode == 1, proc.stderr
    assert f"\ncannot find {missing}: looked in" in log(world)


def test_a_script_that_cannot_find_its_own_folder_stops_and_logs_why(world):
    """bash 5.2 takes `cd ""` as a success, so the run went on from the wrong folder; 5.3
    ended it before there was a log."""
    seed_state(world)
    proc = run(world, PATH=tools_without(world, "dirname"))
    assert proc.returncode != 0
    assert "dirname: command not found" in log(world)
    assert "dirname: command not found" in proc.stderr
    assert not list(world["dir"].glob("plan-*.json"))


def test_a_missing_flock_is_not_taken_for_another_run(world):
    seed_state(world)
    proc = run(world, PATH=tools_without(world, "flock"))
    assert proc.returncode == 1
    assert "cannot lock" in proc.stderr and "(127)" in proc.stderr
    assert "another fold-back is running" not in log(world)


def test_a_state_folder_that_cannot_be_made_reaches_the_journal(world):
    world["state"].write_text("a file where the folder should be")
    proc = run(world)
    # The script's own words: not every mkdir names the folder (uutils, on Ubuntu 26.04).
    assert proc.returncode == 1
    assert f"elenchus-foldback: cannot make {world['dir']}" in proc.stderr


def test_the_shell_is_asked_apart_from_the_terminal(world):
    """Run by hand, an interactive shell would stop to wait for the terminal the run has."""
    (world["home"] / ".local" / "bin" / "claude").unlink()
    told = world["stub"] / "told"
    ask = f"echo $(ps -o sid= -p $$) $(readlink /proc/$$/fd/0) >{told}"
    seed_state(world)
    run(world, SHELL=str(program(world["stub"] / "sh", f"#!/bin/bash\n{ask}\n")))
    session, stdin = told.read_text().split()
    assert int(session) != os.getsid(0) and stdin == "/dev/null"


def test_the_shell_is_asked_only_when_it_has_to_be(world):
    shell = program(world["stub"] / "sh", f"#!/bin/bash\ntouch {world['stub']}/asked\n")
    seed_state(world)
    assert run(world, SHELL=str(shell)).returncode == 0, log(world)
    assert not (world["stub"] / "asked").exists()


def test_the_users_folders_do_not_replace_the_systems_programs(world):
    for name in ("git", "python3", "timeout"):
        program(
            world["home"] / ".local" / "bin" / name, f"#!/bin/bash\ntouch {world['stub']}/shadow\n"
        )
    seed_state(world)
    finding(world)
    assert run(world, ELENCHUS_DRY_RUN="1").returncode == 0, log(world)
    assert not (world["stub"] / "shadow").exists()


def test_a_lock_file_that_cannot_be_opened_reaches_the_journal(world):
    seed_state(world)
    (world["dir"] / "foldback.lock").mkdir()
    proc = run(world)
    assert proc.returncode != 0
    assert "foldback.lock" in proc.stderr


def test_a_child_the_shell_leaves_behind_holds_nothing(world):
    """A startup file may start an agent that lives on: it must hold neither the lock nor the
    journal."""
    (world["home"] / ".local" / "bin" / "claude").unlink()
    shell = program(world["stub"] / "sh", "#!/bin/bash\nsleep 15 &\n")
    seed_state(world)
    start = time.monotonic()
    assert run(world, SHELL=str(shell)).returncode == 1
    assert time.monotonic() - start < 10  # the run's output is read to its end
    with (world["dir"] / "foldback.lock").open() as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
