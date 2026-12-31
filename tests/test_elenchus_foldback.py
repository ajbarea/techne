"""foldback.sh's window: it waits on an open fold PR, moves only when a fold PR merged, and
writes nothing on a dry run. An edit the checks refuse gets one repair, and nothing is pushed
unless every check then accepts it. It finds claude and uv where systemd's PATH has neither, and
names a missing one before it does anything else. Stand-ins for gh, claude and uv and a local repo
take the place of the real ones, so no session starts and nothing reaches GitHub."""

from __future__ import annotations

import datetime as dt
import fcntl
import getpass
import grp
import json
import os
import pathlib
import re
import secrets
import shutil
import string
import subprocess
import sys
import time

import pytest
from conftest import ROOT

FOLDBACK = ROOT / "plugins" / "techne" / "skills" / "elenchus" / "scripts" / "foldback.sh"
CATALOG = "plugins/techne/skills/elenchus/references/bug-classes.md"
LIST = "plugins/techne/skills/elenchus/scripts/public-repos.txt"
OLD = "2026-10-01T00:00:00+00:00"
PENDING_UNTIL = "2026-10-20T00:00:00+00:00"

GH = r"""#!/bin/bash
# A stand-in for gh: prints what the real one would print after its --jq filter.
case "$1 $2" in
"pr list")
    if [[ "$*" == *"--state all"* ]]; then # of the last fold's branch
        [ -n "${STUB_FAIL:-}" ] && { echo "gh: could not resolve" >&2; exit 1; }
        [ "${STUB_STATE:-}" = none ] || echo "$(date -u +%FT%TZ) ${STUB_STATE:-MERGED}"
        printf '%b' "${STUB_EARLIER:-}"
        exit
    fi
    if [ -n "${STUB_BLIND:-}" ] && [[ "$*" == *--head* ]]; then exit 1; fi
    cat "$STUB_DIR/opened" 2>/dev/null || echo "${STUB_OPEN:-0}" ;;
"issue list") echo 0 ;;
"repo list")
    [[ "$*" == *"--visibility private"* ]] && { echo "${STUB_PRIVATE-vault-tools}"; exit; }
    tr ' ' '\n' <<<"${STUB_PUBLIC-techne pharos}" ;;
"issue create") echo "$*" >>"$STUB_DIR/created" ;;
"pr create")
    [ "${STUB_PR:-}" != killed ] || { kill -9 "$PPID"; exit; }
    [ "${STUB_PR:-}" != fails ] || exit 1
    echo "$*" >"$STUB_DIR/pr"
    [ "${STUB_PR:-}" != late ] || { echo 1 >"$STUB_DIR/opened"; exit 1; } ;;
"pr edit") # the real one refuses a label the repo lacks and then adds none
    [ -f "$STUB_DIR/pr" ] || { echo "no pull requests found" >&2; exit 1; }
    label="${*: -1}"
    case "$label" in
    --add-label=documentation | --add-label=engine:opus | "--add-label=help wanted") ;;
    *) echo "'${label#*=}' not found" >&2; exit 1 ;;
    esac
    echo "$*" >>"$STUB_DIR/labelled" ;;
"api -X") printf "%b" "${STUB_CLOSED:-}" ;;
*) echo "unexpected gh $*" >&2; exit 9 ;;
esac
"""


# A stand-in for claude: the one edit a curation session makes, and where it ran from.
CLAUDE = f"""#!/bin/bash
echo "$0 $*" >>"$STUB_DIR/claude-ran"
echo "- an incident" >>{CATALOG}
"""
# A stand-in for gitleaks: a clean scan, and what it was asked to scan.
GITLEAKS = '#!/bin/bash\necho "$*" >>"$STUB_DIR/gitleaks-ran"\n'
UV = '#!/bin/bash\necho "$*" >>"$STUB_DIR/uv-ran"\n'
# What a systemd user service gets: no folder of the user's own (#639).
SYSTEM_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
# The variables a user service has that a program here could read (systemd.exec(5)). The job gets
# these and no other, so what it needs beyond them it has to set itself.
UNIT_ENV = {"HOME", "LANG", "LOGNAME", "PATH", "SHELL", "USER"}
# What a test may add: what the stand-ins read, and the job's own switches.
TEST_ENV = re.compile(r"STUB_\w+|ELENCHUS_\w+")
IDENTITY = "[user]\n\tname = t\n\temail = t@t\n"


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
    """The machine's system programs, without a claude, uv or gitleaks it may have there."""
    tools = tmp_path_factory.mktemp("system")
    for folder in SYSTEM_PATH.split(":"):
        for source in pathlib.Path(folder).glob("*"):
            if (
                source.name not in ("claude", "uv", "gitleaks")
                and not (tools / source.name).is_symlink()
            ):
                (tools / source.name).symlink_to(source)
    return tools


@pytest.fixture
def world(tmp_path, system):
    origin = tmp_path / "origin.git"
    seed = tmp_path / "seed"
    (seed / CATALOG).parent.mkdir(parents=True)
    (seed / CATALOG).write_text("<!-- budget: 100 words -->\n# Catalog\n")
    (seed / LIST).parent.mkdir(parents=True)
    (seed / LIST).write_text("# public\ntechne\npharos\n")
    (seed / "scripts").mkdir()
    shutil.copy(ROOT / "scripts" / "check_private_names.py", seed / "scripts")
    hooks = seed / "plugins" / "phylax" / "hooks"
    hooks.mkdir(parents=True)
    for module in (ROOT / "plugins" / "phylax" / "hooks").glob("*.py"):
        shutil.copy(module, hooks)
    # What the job itself writes, and the words of the edits below, are public in techne too.
    shutil.copy(FOLDBACK, (seed / LIST).parent)
    shutil.copy(FOLDBACK.with_name("publication.py"), (seed / LIST).parent)
    (seed / "words.md").write_text("A word it broke too, and a hidden thing. An incident.\n")
    git(seed.parent, "init", "-q", "-b", "main", str(seed))
    git(seed, "-c", "user.email=t@t", "-c", "user.name=t", "add", "-A")
    git(seed, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "seed")
    git(tmp_path, "clone", "-q", "--bare", str(seed), str(origin))
    repo = tmp_path / "techne"
    git(tmp_path, "clone", "-q", str(origin), str(repo))
    bin_dir, home = tmp_path / "bin", tmp_path / "home"
    program(bin_dir / "gh", GH)
    program(bin_dir / "gitleaks", GITLEAKS)
    program(home / ".local" / "bin" / "uv", UV)
    program(home / ".local" / "bin" / "claude", CLAUDE)
    (home / ".gitconfig").write_text(IDENTITY)
    state = home / ".local" / "state"
    return {"repo": repo, "bin": bin_dir, "state": state, "dir": state / "elenchus",
            "home": home, "stub": tmp_path, "system": system,
            "shell": program(tmp_path / "login-shell", LOGIN_SHELL)}  # fmt: skip


def run(world, **env) -> subprocess.CompletedProcess:
    """The fold-back with the environment of a systemd user service and an empty home, so a
    claude or uv of the machine the tests run on is never found."""
    full = {
        "HOME": str(world["home"]),
        "LANG": "C.UTF-8",
        "LOGNAME": getpass.getuser(),
        "PATH": f"{world['bin']}:{world['system']}",
        "SHELL": str(world["shell"]),
        "USER": getpass.getuser(),
        "STUB_DIR": str(world["stub"]),
        **env,
    }
    more = {name for name in full if name not in UNIT_ENV and not TEST_ENV.fullmatch(name)}
    assert not more, f"the timer's unit does not set {more}"
    world["ran"] = subprocess.run(
        ["bash", str(FOLDBACK), str(world["repo"])],
        env=full,
        input="",
        capture_output=True,
        text=True,
        timeout=180,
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


def test_an_earlier_pr_of_the_same_branch_is_not_the_pending_one(world):
    """Two folds of one day share a branch name. The second was cut off, and the first merged."""
    seed_state(world, f"{PENDING_UNTIL} chore/catalog-fold-2026-10-20\n")
    earlier = "2026-10-19T23:59:59Z\\tMERGED\\n"
    assert run(world, STUB_STATE="none", STUB_EARLIER=earlier).returncode == 0, log(world)
    assert "no PR came of chore/catalog-fold-2026-10-20" in log(world)
    assert plan_since(world) == OLD and not (world["dir"] / "pending").exists()


def test_the_newest_pr_of_the_branch_counts(world):
    seed_state(world, f"{PENDING_UNTIL} chore/catalog-fold-2026-10-20\n")
    earlier = "2026-10-20T00:00:00Z\\tMERGED\\n"
    assert run(world, STUB_STATE="CLOSED", STUB_EARLIER=earlier).returncode == 0, log(world)
    assert plan_since(world) == OLD
    seed_state(world, f"{PENDING_UNTIL} chore/catalog-fold-2026-10-20\n")
    assert run(world, STUB_STATE="none", STUB_EARLIER=earlier).returncode == 0, log(world)
    assert plan_since(world) == PENDING_UNTIL  # opened in the second the fold began
    seed_state(world, f"{PENDING_UNTIL} chore/catalog-fold-2026-10-20\n")
    earlier = earlier.replace("MERGED", "CLOSED")
    assert run(world, STUB_STATE="MERGED", STUB_EARLIER=earlier).returncode == 0, log(world)
    assert plan_since(world) == PENDING_UNTIL


def test_an_empty_window_file_stops_the_run_and_says_what_to_do(world):
    seed_state(world)
    (world["dir"] / "last-fold").write_text("")
    assert run(world).returncode == 1
    assert "last-fold is empty: write the time the last merged fold ended" in world["ran"].stderr
    assert not list(world["dir"].glob("plan-*.json"))


@pytest.mark.parametrize("name", ["last-fold", "pending"])
def test_a_state_file_that_cannot_be_written_keeps_its_old_text(checked, name):
    """A full disk: the new text goes to another file first, which here cannot be written."""
    (checked["dir"] / f"{name}.new").symlink_to("/dev/full")
    if name == "last-fold":
        (checked["dir"] / "findings.jsonl").unlink()  # nothing to fold, so the window moves
    assert fold(checked, "good").returncode == 1
    assert "No space left" in log(checked)
    assert kept_window(checked)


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


def finding(world, pr=1, cls="a-b", repo="techne", line="x", ago=1) -> None:
    """One finding in the window, so the run has something to curate."""
    when = dt.datetime.now(dt.UTC) - dt.timedelta(hours=ago)
    record = {"ts": when.isoformat(), "repo": repo, "pr": str(pr),
              "round": 1, "severity": "Blocking", "class": cls, "line": line}  # fmt: skip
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
    assert run(world, SHELL=str(shell), ELENCHUS_SHELL_SECONDS="0.2").returncode == 1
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
    world["state"].parent.mkdir(parents=True, exist_ok=True)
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


# The catalog's own format test and the private-name scanner, over a catalog small enough to edit
# from a stand-in. uv runs them with the python that runs these tests. Without --confcutdir, pytest
# takes the folder of the -c file, /dev, and then visits every entry of the folders above the test:
# 6 s a run in a /tmp of 40,000 entries.
REAL_UV = f"""#!/bin/bash
echo "$*" >>"$STUB_DIR/uv-ran"
case "$1 $2" in
"sync -q") mkdir -p .venv && echo made >.venv/by-uv ;;
"run pytest")
    [ -z "$STUB_PYTEST" ] || exit "$STUB_PYTEST"
    shift 2; exec {sys.executable} -m pytest -p no:cacheprovider -c /dev/null \\
    --rootdir . --confcutdir . "$@" -k 'well_formed or budget' ;;
"run python") shift 2; exec {sys.executable} "$@" ;;
esac
"""
# gh for check_private_names.py as well: `techne` is public, `vault-tools` is private.
REAL_GH = GH.replace(
    '"repo list")',
    """"repo view") echo ajbarea ;;
"repo list") [[ "$*" == *"--visibility private"* && "$*" != *--jq* ]] &&
    { [ -z "${STUB_NO_LIST:-}" ] || exit 1; echo '[{"name": "vault-tools"}]'; exit; }
   """,
)
ENTRY = """### {}: A class

- **Symptom:** s
- **Question:** q
- **Guard:** g
- **Incidents:** {}
"""
GOOD_LINE = "techne#1 r1 (2026-12-01): it broke."
# What a session may leave behind, by its name in STUB_SESSIONS.
EDITS = {
    "good": GOOD_LINE,
    "unlisted": "talks#197 r1 (2026-12-09): it broke.",
    "private": "techne#1 r1 (2026-12-01): it broke vault-tools too.",
    "teammate": "techne#1 r1 (2026-12-01): it broke acme-tools too.",
    "path": "techne#1 r1 (2026-12-01): it broke src/valves/poll_loop.py.",
    "name": "techne#1 r1 (2026-12-01): it broke `readValveState`.",
    "slug": "techne#1 r1 (2026-12-01): it broke other-org/hidden-thing.",
    "cut": "techne#1 r1 (2026-12-01): it broke hidden-thing.",
}
C_D = "pharos#2 (2026-10): old."
C_D_BAD = "techne#5 r1 (2026-12-01): it broke quillfeather."
C_D_GOOD = "techne#5 r1 (2026-12-01): it broke too."
# What the findings outside the list say, all made up.
OTHER_LINE = "src/valves/poll_loop.py: `readValveState` waits for other-org/hidden-thing"
# The nth session of a run makes the nth edit: one of EDITS, or what the case below says.
SESSIONS = f"""#!/bin/bash
echo "$*" >>"$STUB_DIR/claude-ran"
echo "$CLAUDE_CODE_DISABLE_AUTO_MEMORY$CLAUDE_CODE_DISABLE_CLAUDE_MDS" >>"$STUB_DIR/memory-ran"
n=$(($(cat "$STUB_DIR/n" 2>/dev/null || echo 0) + 1)); echo "$n" >"$STUB_DIR/n"
for folder in "$HOME"/.local/state/elenchus/curate-*/; do
    cp "$folder/plan.json" "$STUB_DIR/plan-$n"
    cp "$folder/words.txt" "$STUB_DIR/words-$n"
    [ -f "$folder/failure.txt" ] && cp "$folder/failure.txt" "$STUB_DIR/failure-$n"
done
edit="$(cut -d' ' -f"$n" <<<"$STUB_SESSIONS")"
# A session that writes the finding about talks, by name when it is told it may.
if [ "$edit" = told ]; then [[ "$*" == *talks* ]] && edit=unlisted || edit=good; fi
case "$edit" in
undo) git checkout -q -- {CATALOG} ;;
stray) echo x >stray.txt ;;
venv) mkdir -p .venv && echo x >.venv/planted ;;
none) ;;
dies) exit 1 ;;
sleeps) sleep 30 ;;
*) cp "$STUB_DIR/edit-$edit" {CATALOG} ;;
esac
"""
# Records each time limit; the second session's is cut to a second, so a slow one ends here.
TIMEOUT = """#!/bin/bash
[ "$1" = -k ] || exec /usr/bin/timeout "$@"
echo "$3" >>"$STUB_DIR/limits"
[ "$(wc -l <"$STUB_DIR/limits")" = 1 ] || set -- "$1" "$2" 1 "${@:4}"
exec /usr/bin/timeout "$@"
"""


HOSTILE_GIT = """[diff]
\texternal = true
\tnoprefix = true
[color]
\tui = always
[status]
\tshowUntrackedFiles = no
[push]
\tfollowTags = true
"""


@pytest.fixture
def checked(world):
    """A world whose edit goes through the real format test and the real name scans."""
    seed = world["stub"] / "seed"
    for path in ("tests/test_bug_classes.py", "docs/skills/elenchus.md",
                 "plugins/techne/skills/elenchus/SKILL.md"):  # fmt: skip
        (seed / path).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / path, seed / path)
    head = "<!-- budget: 90 words -->\n# Catalog\n\n## Learned classes\n\n"
    rest = "\n" + ENTRY.format("c-d", C_D)
    (seed / CATALOG).write_text(head + ENTRY.format("a-b", "pharos#1 (2026-10): old.") + rest)
    (seed / ".gitignore").write_text(".venv/\n__pycache__/\n")
    git(seed, "add", "-A")
    git(seed, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "checks")
    git(seed, "push", "-q", str(world["stub"] / "origin.git"), "main")
    good = head + ENTRY.format("a-b", GOOD_LINE)
    edits = {name: head + ENTRY.format("a-b", line) + rest for name, line in EDITS.items()}
    edits |= {
        "long": good.replace("broke.", "broke" + " word" * 90 + ".") + rest,
        "budget": good.replace("budget: 90", "budget: 9999") + rest,
        "budgets": "<!-- budget: 9999 words -->\n" + good + rest,
        "gone": good,
        "renamed": good + rest.replace("c-d", "c-e"),
        "two": edits["unlisted"].replace("pharos#2", "talks#2"),
        "mixed": good + rest.replace(C_D, C_D_BAD),
        "worse": edits["unlisted"].replace(C_D, C_D_BAD),
        "both": good + rest.replace(C_D, C_D_GOOD),
        "grown": good + rest.replace(C_D, C_D_GOOD.replace("too", "too" + " word" * 60)),
    }
    for name, text in edits.items():
        (world["stub"] / f"edit-{name}").write_text(text)
    program(world["bin"] / "gh", REAL_GH)
    # Settings that change what git shows, sends or reads, in each place a machine has them.
    (world["home"] / ".gitconfig").write_text(IDENTITY + HOSTILE_GIT)
    with (world["repo"] / ".git" / "config").open("a") as config:
        config.write(HOSTILE_GIT)
    attributes = world["home"] / ".config" / "git" / "attributes"
    attributes.parent.mkdir(parents=True)
    attributes.write_text("* -diff\n")
    program(world["bin"] / "timeout", TIMEOUT)
    program(world["home"] / ".local" / "bin" / "uv", REAL_UV)
    program(world["home"] / ".local" / "bin" / "claude", SESSIONS)
    seed_state(world)
    finding(world)
    finding(world, pr=7, repo="acme-org/acme-tools", line=OTHER_LINE)
    return world


def fold(world, sessions: str, **env) -> subprocess.CompletedProcess:
    """A real run (no dry-run switch) up to the push, which a local origin takes."""
    return run(world, STUB_SESSIONS=sessions, **env)


def sessions_run(world) -> int:
    path = world["stub"] / "n"
    return int(path.read_text()) if path.exists() else 0


def pushed(world) -> str | None:
    """The catalog on the fold's branch at origin; None when nothing was pushed."""
    origin = world["stub"] / "origin.git"
    refs = subprocess.run(["git", "for-each-ref", "--format=%(refname)", "refs/heads/chore"],
                          cwd=origin, capture_output=True, text=True, check=True)  # fmt: skip
    if not refs.stdout.strip():
        assert not (world["stub"] / "pr").exists()
        return None
    return subprocess.run(["git", "show", f"{refs.stdout.strip()}:{CATALOG}"], cwd=origin,
                          capture_output=True, text=True, check=True).stdout  # fmt: skip


def kept_window(world) -> bool:
    return (world["dir"] / "last-fold").read_text().strip() == OLD and not (
        world["dir"] / "pending"
    ).exists()


def test_the_session_may_name_only_what_the_catalog_test_accepts(checked):
    """talks was public on GitHub and not in the test's own list, so the session was told to
    name it and the test then refused the edit (2026-12-27)."""
    (listed,) = [checked["stub"] / "seed" / LIST]
    assert "talks" not in listed.read_text().split()
    assert fold(checked, "told", STUB_PUBLIC="techne pharos talks").returncode == 0, log(checked)
    asked = ran(checked, "claude")
    assert "for these repos only: pharos, techne." in asked and "talks" not in asked
    assert sessions_run(checked) == 1 and pushed(checked)


@pytest.mark.parametrize("public", ["techne", ""])
def test_a_listed_repo_that_is_not_public_stops_the_run_before_a_session(checked, public):
    assert fold(checked, "good", STUB_PUBLIC=public).returncode == 1
    assert "not a public repo of ajbarea now: pharos" in checked["ran"].stderr
    assert sessions_run(checked) == 0 and pushed(checked) is None and kept_window(checked)


def test_a_list_that_names_no_repo_stops_the_run(checked):
    seed = checked["stub"] / "seed"
    (seed / LIST).write_text("# none\n")
    git(seed, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qam", "empty")
    git(seed, "push", "-q", str(checked["stub"] / "origin.git"), "main")
    assert fold(checked, "good").returncode == 1
    assert "names no repo" in log(checked) and sessions_run(checked) == 0


def test_an_edit_the_checks_accept_needs_one_session(checked):
    assert fold(checked, "good").returncode == 0, log(checked)
    assert sessions_run(checked) == 1
    assert GOOD_LINE in (pushed(checked) or "")
    assert (checked["dir"] / "pending").exists()


@pytest.mark.parametrize(
    ("edit", "reason"),
    [
        ("unlisted", "a-b: incident is at 'talks#197 r1'"),
        ("long", "over its budget of 90"),
        ("private", "'vault-tools', a private repo of ajbarea"),
        ("teammate", "the name acme-tools"),
        ("path", "the path 'src/valves/poll_loop.py'"),
        ("name", "'readvalvestate'"),
        ("slug", "the path 'other-org/hidden-thing'"),
        ("cut", "'hidden-thing'"),
        ("budget", "the budget line must stay <!-- budget: 90 words -->"),
        ("budgets", "the budget line must stay <!-- budget: 90 words -->"),
        ("grown", "over the budget. Longer than before: c-d by "),
        ("gone", "the class heading is gone or changed: ### c-d: A class"),
        ("renamed", "the class heading is gone or changed: ### c-d: A class"),
        ("two", "c-d: incident is at 'talks#2'"),
    ],
)
def test_a_refused_edit_is_repaired_once_from_the_exact_failure(checked, edit, reason):
    assert fold(checked, f"{edit} good").returncode == 0, log(checked)
    assert sessions_run(checked) == 2
    assert reason in (checked["stub"] / "failure-2").read_text()
    repair = ran(checked, "claude").split("\n", 1)[1]
    assert "failure.txt" in repair and "may be named: pharos, techne." in repair
    assert "{" not in repair.replace("{failure", "")  # every place in the prompt is filled
    assert GOOD_LINE in (pushed(checked) or "")
    # Each check ran again on the repaired edit.
    assert ran(checked, "uv").count("run pytest") == 2
    assert ran(checked, "uv").count("check_private_names") == 2


@pytest.mark.parametrize("repair", ["mixed", "worse", "dies"])
def test_an_entry_still_refused_is_put_back_and_the_rest_is_published(checked, repair):
    finding(checked, pr=5, cls="c-d")
    # When the repair makes a good entry worse, that one is put back too.
    code = 1 if repair == "worse" else 0
    assert fold(checked, f"mixed {repair}").returncode == code, log(checked)
    if repair == "worse":
        assert "the checks refused every entry of the edit" in checked["ran"].stderr
        assert pushed(checked) is None and kept_window(checked)
        return
    got = pushed(checked) or ""
    assert GOOD_LINE in got and C_D in got and "quillfeather" not in got
    body = (checked["stub"] / "pr").read_text()
    assert "or the word budget was full: c-d. The next fold is offered their findings" in body
    assert "not cited: c-d: techne#5." in body and "quillfeather" not in body
    noted = json.loads((checked["dir"] / "again-next.json").read_text())
    assert noted == {name: {"since": OLD, "folds": 1} for name in ("c-d", "new: c-d")}


def merge_and_fold_again(world, sessions: str) -> dict:
    """The last fold's PR is merged; the plan the next day's session gets."""
    origin = world["stub"] / "origin.git"
    (at,) = branches(world)
    git(origin, "update-ref", "-d", at.split()[1])  # the day is the same, so its branch goes
    (world["stub"] / "n").unlink()
    fold(world, sessions)
    return json.loads((world["stub"] / "plan-1").read_text())


def test_the_next_fold_reads_a_put_back_entry_s_findings_again(checked):
    finding(checked, pr=5, cls="c-d", line="broke")
    assert fold(checked, "mixed mixed").returncode == 0, log(checked)
    finding(checked, pr=6, line="too", ago=2 / 3600)
    plan = merge_and_fold_again(checked, "both")
    assert (checked["dir"] / "last-fold").read_text().strip() != OLD
    lines = {cls: [i["line"] for i in items] for cls, items in plan["incidents"].items()}
    assert lines == {"a-b": ["too"], "c-d": ["broke"]}  # a-b's older finding was published
    assert C_D_GOOD in (pushed(checked) or "")
    assert json.loads((checked["dir"] / "again-next.json").read_text()) == {}


def test_a_fold_pr_closed_unmerged_leaves_the_note_of_the_one_before(checked):
    finding(checked, pr=5, cls="c-d")
    assert fold(checked, "mixed mixed").returncode == 0, log(checked)
    (checked["dir"] / "again.json").write_text("{}")
    run(checked, STUB_STATE="CLOSED", STUB_SESSIONS="none", ELENCHUS_DRY_RUN="1")
    assert (checked["dir"] / "again.json").read_text() == "{}"
    run(checked, STUB_STATE="CLOSED", STUB_SESSIONS="none")
    assert (checked["dir"] / "again.json").read_text() == "{}"


def test_a_retirement_that_was_put_back_is_offered_again(checked):
    (checked["dir"] / "last-fold").write_text("2026-12-20T00:00:00+00:00\n")
    again = {"c-d": {"since": OLD, "folds": 1}}
    (checked["dir"] / "again.json").write_text(json.dumps(again))
    rows = "".join(f"Mechanical check: {cls}\\t2026-12-01T00:00:00Z\\n" for cls in ("a-b", "c-d"))
    assert fold(checked, "good", STUB_CLOSED=rows).returncode == 0, log(checked)
    assert json.loads((checked["stub"] / "plan-1").read_text())["retired"] == ["c-d"]


def test_what_is_left_after_putting_back_gets_every_check_once_more(checked):
    """The name scan is not one of the checks each entry gets by itself."""
    uv = checked["home"] / ".local" / "bin" / "uv"
    third = """"run python")
    echo x >>"$STUB_DIR/scans"
    [ "$(wc -l <"$STUB_DIR/scans")" != 3 ] || { echo found it; exit 1; }
   """
    program(uv, REAL_UV.replace('"run python")', third))
    assert fold(checked, "mixed mixed").returncode == 1  # one recheck after
    assert "the checks refused what was left of the edit" in checked["ran"].stderr
    assert pushed(checked) is None and kept_window(checked)


def test_an_entry_that_does_not_fit_waits_for_the_next_fold(checked):
    finding(checked, pr=5, cls="c-d")
    assert fold(checked, "grown grown").returncode == 0, log(checked)
    got = pushed(checked) or ""
    assert GOOD_LINE in got and C_D in got and len(got.split()) <= 90
    assert "c-d" in json.loads((checked["dir"] / "again-next.json").read_text())


@pytest.mark.parametrize("edit", ["budget", "budgets", "gone", "renamed"])
def test_what_the_repair_did_not_give_back_is_put_back(checked, edit):
    assert fold(checked, f"unlisted {edit}").returncode == 0, log(checked)
    got = pushed(checked) or ""
    assert GOOD_LINE in got and C_D in got and "c-e" not in got
    assert got.count("budget:") == 1 and "budget: 90 words" in got


@pytest.mark.parametrize(
    ("sessions", "reason"),
    [
        ("unlisted unlisted good", "a-b: incident is at 'talks#197 r1'"),
        ("unlisted private good", "'vault-tools', a private repo of ajbarea"),
        ("unlisted teammate good", "the name acme-tools"),
        ("unlisted path good", "src/valves/poll_loop.py"),
        ("unlisted slug good", "other-org/hidden-thing"),
        ("unlisted undo", "the repair undid the edit"),
        ("unlisted stray", "changed more than the catalog"),
        ("unlisted venv", "changed more than the catalog"),
        ("unlisted dies", "talks#197"),
        ("unlisted sleeps", "talks#197"),
    ],
)
def test_a_repair_that_does_not_hold_pushes_nothing(checked, sessions, reason):
    assert fold(checked, sessions).returncode == 1
    assert sessions_run(checked) == 2  # one repair, never a second
    assert pushed(checked) is None and kept_window(checked)
    for place in (log(checked), checked["ran"].stderr):  # the log, and the journal
        assert reason in place and "nothing pushed" in place
    assert not list((checked["repo"] / ".claude" / "worktrees").glob("*"))


def test_a_check_that_cannot_run_is_not_given_to_a_repair(checked):
    assert fold(checked, "good good", STUB_NO_LIST="1").returncode == 1
    assert "private-name scan skipped" in checked["ran"].stderr
    assert sessions_run(checked) == 1 and pushed(checked) is None and kept_window(checked)


def test_a_dry_run_makes_every_check(checked):
    assert fold(checked, "teammate teammate", ELENCHUS_DRY_RUN="1").returncode == 1
    assert "acme-tools" in log(checked) and pushed(checked) is None


@pytest.mark.parametrize(("job", "least", "most"), [(3600, 900, 900), (1300, 600, 700)])
def test_a_repair_gets_only_the_time_the_job_has_left(checked, job, least, most):
    assert fold(checked, "unlisted good", ELENCHUS_JOB_SECONDS=str(job)).returncode == 0
    first, second = map(int, (checked["stub"] / "limits").read_text().split())
    assert first == 1800 and least <= second <= most


def test_no_repair_starts_when_the_job_has_no_time_left(checked):
    assert fold(checked, "unlisted good", ELENCHUS_JOB_SECONDS="300").returncode == 1
    assert "no time left for a repair" in log(checked)
    assert "talks#197" in checked["ran"].stderr
    assert sessions_run(checked) == 1 and pushed(checked) is None and kept_window(checked)


def test_the_script_and_the_documented_unit_agree_on_the_time_limit():
    unit = (ROOT / "docs" / "skills" / "elenchus.md").read_text()
    limit = re.search(r"^TimeoutStartSec=(\d+)$", unit, re.M)
    assert limit and f"ELENCHUS_JOB_SECONDS:-{limit.group(1)}}}" in FOLDBACK.read_text()


def test_the_pr_says_what_the_fold_leaves_out(checked):
    for pr in range(2, 6):  # with #1, five PRs of one class
        finding(checked, pr=pr)
    finding(checked, pr=9, repo="acme-org/acme-tools")
    finding(checked, pr=9, repo="acme-org/techne")  # another owner's repo of a listed name
    finding(checked, pr=2, line="as in other-org/hidden-thing")
    finding(checked, pr="fix/x-y")
    finding(checked, cls="no-such")
    finding(checked, cls="new: odd-one")
    finding(checked, cls="new: odd-one", line="again")
    assert fold(checked, "good").returncode == 0, log(checked)
    body = (checked["stub"] / "pr").read_text()
    assert "in the ledger only:" in body
    assert "- 2 times a PR older than the newest 3 of its class\n" in body
    assert "- 2 findings of 1 new names seen in one PR\n" in body
    assert "- 1 findings made under a branch name" in body
    assert "- 1 findings with a tag no class has" in body
    assert "- 4 findings not clearly of a repo on the public list\n" in body
    assert "not cited: a-b: techne#5; a-b: techne#4; a-b: techne#3." in body
    for text in ("acme", "odd-one", "no-such", "hidden", "x-y"):
        assert text not in body


def test_a_session_gets_the_findings_of_listed_repos_alone(checked):
    finding(checked, pr=2, line="a listed finding that names vault-tools")
    finding(checked, pr=3, line="a listed finding on other-org/hidden-thing")
    finding(checked, pr=4, line="either cat/tee: cat or tee")
    finding(checked, pr=5, repo="acme-org/techne", line="another owner's")
    finding(checked, pr=6, repo="ajbarea/techne", line="ours")
    finding(checked, pr=7, cls="new: valve-stall", repo="acme-org/acme-tools")
    finding(checked, pr=8, cls="new: valve-stall", repo="acme-org/acme-tools")
    assert fold(checked, "unlisted good").returncode == 0, log(checked)
    for session in (1, 2):
        text = (checked["stub"] / f"plan-{session}").read_text()
        plan = json.loads(text)
        assert [i["line"] for i in plan["incidents"]["a-b"]] == [
            "x", "either cat/tee: cat or tee", "ours"]  # fmt: skip
        for other in ("acme", "valve", "hidden", "vault", "poll"):
            assert other not in text


def test_a_window_with_nothing_of_a_listed_repo_starts_no_session(world):
    seed_state(world)
    finding(world, repo="acme-org/acme-tools")
    assert run(world).returncode == 0, log(world)
    assert "no finding since" in log(world) and ran(world, "claude") == ""
    assert (world["dir"] / "last-fold").read_text().strip() != OLD


def test_a_session_that_edits_nothing_keeps_the_window(checked):
    assert fold(checked, "none").returncode == 0, log(checked)
    assert "the session made no edit; the window stays" in log(checked)
    assert pushed(checked) is None and kept_window(checked)


def test_a_run_that_cannot_list_the_private_repos_stops_before_a_session(checked):
    assert fold(checked, "good", STUB_PRIVATE="").returncode == 1
    assert "none can be recognized" in checked["ran"].stderr
    assert sessions_run(checked) == 0 and kept_window(checked)


def test_the_session_can_look_up_each_word_it_may_use(checked):
    finding(checked, pr=2, line="it broke quillfeather in lib/, too")
    assert fold(checked, "good").returncode == 0, log(checked)
    words = (checked["stub"] / "words-1").read_text().split("\n")
    assert "broke" in words and "quillfeather" not in words
    plan = json.loads((checked["stub"] / "plan-1").read_text())
    assert [i["not_allowed"] for i in plan["incidents"]["a-b"]] == [
        [], ["quillfeather", "lib/"]]  # fmt: skip
    assert plan["words"]["budget"] == 90 and plan["words"]["free"] == 90 - plan["words"]["now"]
    where = rf"must stand in `{checked['dir']}/curate-[0-9-]+/words\.txt`"
    assert re.search(where, ran(checked, "claude"))


def test_a_new_class_the_session_leaves_out_is_offered_to_the_next_fold(checked):
    """It was lost without a word once the window moved past its findings."""
    for pr in (3, 4):
        finding(checked, pr=pr, cls="new: too-word", line="broke")
    assert fold(checked, "good").returncode == 0, log(checked)
    assert "- 1 new classes without an entry of their own" in (checked["stub"] / "pr").read_text()
    noted = {"new: too-word": {"since": OLD, "folds": 1}}
    assert json.loads((checked["dir"] / "again-next.json").read_text()) == noted
    plan = merge_and_fold_again(checked, "good")
    assert [i["pr"] for i in plan["new_classes"]["too-word"]] == ["3", "4"]


@pytest.mark.parametrize(
    ("step", "said", "code"),
    [
        (step, said, code)
        for said, code in [("", 1), ("", 2), ("found", 0)]
        for step in ["session-plan", "edit", "missed", "commit"]
        if code or step in ("edit", "commit")  # the other two always say something
    ],
)
def test_a_check_that_crashes_stops_the_run(checked, step, said, code):
    """Exit 1 with nothing said is a crash of python, not a refusal with a reason, and a check
    that names a fault did not pass."""
    program(
        checked["bin"] / "python3",
        f'#!/bin/bash\n[ "$2" = {step} ] && {{ echo -n {said}; exit {code}; }}\n'
        f'exec {sys.executable} "$@"\n',
    )
    assert fold(checked, "good good").returncode == 1
    assert sessions_run(checked) == (0 if step == "session-plan" else 1)
    if step == "missed":
        assert "could not be noted for the next one; nothing pushed" in checked["ran"].stderr
    assert pushed(checked) is None and kept_window(checked)


def test_catalog_tests_that_do_not_run_are_not_given_to_a_repair(checked):
    assert fold(checked, "good good", STUB_PYTEST="2").returncode == 1
    assert "the catalog tests did not run (2)" in checked["ran"].stderr
    assert sessions_run(checked) == 1 and pushed(checked) is None


@pytest.mark.parametrize("edit", ["stray", "venv"])
def test_a_first_session_that_changes_more_than_the_catalog_ends_the_run(checked, edit):
    """Also when git ignores what it wrote, since the checks would run it."""
    assert fold(checked, f"{edit} good").returncode == 1
    assert "curation changed more than the catalog" in checked["ran"].stderr
    assert sessions_run(checked) == 1 and pushed(checked) is None and kept_window(checked)


def test_both_sessions_only_read_and_edit(checked):
    assert fold(checked, "unlisted good").returncode == 0, log(checked)
    calls = re.findall(r"--model .*", ran(checked, "claude"))
    folder = checked["dir"] / "curate-DAY"  # the run may have started before midnight
    calls = [re.sub(r"(?<=/curate-)\d{4}-\d\d-\d\d(?= )", "DAY", call) for call in calls]
    wanted = ("--model claude-opus-5-6 --restricted --tools Read,Edit,Glob,Grep "
              f"--strict-mcp-config --add-dir {folder} --permission-mode acceptEdits "
              "--max-turns {} --no-session-persistence --output-format text")  # fmt: skip
    assert calls == [wanted.format(60), wanted.format(30)]
    assert ran(checked, "memory").split() == ["11", "11"]  # no auto memory and no CLAUDE.md


needs_gitleaks = pytest.mark.skipif(
    shutil.which("gitleaks") is None and not os.environ.get("CI"),
    reason="gitleaks is not installed (CI installs it, so CI never skips)",
)


@pytest.fixture
def key(checked) -> str:
    """A made-up key, with the real scanner to find it."""
    (checked["bin"] / "gitleaks").unlink()
    (checked["bin"] / "gitleaks").symlink_to(shutil.which("gitleaks") or "missing")
    letters = string.ascii_letters + string.digits
    return "ghp_" + "".join(secrets.choice(letters) for _ in range(36))


def edit_saying(world, name: str, text: str) -> None:
    good = (world["stub"] / "edit-good").read_text()
    path = world["stub"] / f"edit-{name}"
    path.write_bytes(good.replace("it broke.", f"it broke {text}.").encode())


def branches(world, what: str = "refs/heads/chore") -> list[str]:
    """`commit ref` of each ref at origin under WHAT."""
    out = subprocess.run(["git", "for-each-ref", "--format=%(objectname) %(refname)", what],
                         cwd=world["stub"] / "origin.git", capture_output=True, text=True,
                         check=True)  # fmt: skip
    return out.stdout.splitlines()


@needs_gitleaks
def test_the_scan_lets_an_ordinary_fold_through(checked, key):
    assert fold(checked, "good").returncode == 0, log(checked)
    assert GOOD_LINE in (pushed(checked) or "")


@needs_gitleaks
@pytest.mark.parametrize(
    ("text", "said"),
    [
        ("\0 {key} vault-tools", "U+0000"),
        ("\r src/valves/poll_loop.py", "U+000D"),
        ("\f src/valves/poll_loop.py", "U+000C"),
        ("\u2028 src/valves/poll_loop.py", "U+2028"),
        ("vault\u2011tools", "U+2011"),
        ("v\u0430ult-tools", "U+0430"),
        ("\x1b[31mtoo", "U+001B"),
        ("/srv/secretproj/x.py", "the path '/srv/secretproj/x.py'"),
        ("hidden-thing", "'hidden-thing'"),
        ("quillfeather", "'quillfeather'"),
        ("{key}", "'ghp_"),
        ("too gitleaks:allow", "`gitleaks:allow` mark"),
    ],
)
def test_a_hostile_addition_is_refused_and_not_pushed(checked, key, text, said):
    edit_saying(checked, "hostile", text.replace("{key}", key))
    assert fold(checked, "hostile hostile").returncode == 1
    assert "refused every entry of the edit" in checked["ran"].stderr
    assert said in (checked["stub"] / "failure-2").read_text()
    assert pushed(checked) is None and kept_window(checked)


def make_public(world, text: str) -> None:
    """TEXT is in a file of techne, so the rule for words lets it through."""
    seed = world["stub"] / "seed"
    (seed / "public.md").write_text(text + "\n")
    git(seed, "add", "-A")
    git(seed, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "public")
    git(seed, "push", "-q", str(world["stub"] / "origin.git"), "main")


@needs_gitleaks
@pytest.mark.parametrize("env", [{}, {"ELENCHUS_DRY_RUN": "1"}])
def test_the_secret_scan_reads_the_commit(checked, key, env):
    make_public(checked, key)
    edit_saying(checked, "key", key)
    assert fold(checked, "key", **env).returncode == 1
    assert re.search(r"a secret in catalog:\d+ \(github-pat", checked["ran"].stderr)
    assert key not in checked["ran"].stderr + log(checked)
    assert pushed(checked) is None and kept_window(checked)


@needs_gitleaks
def test_the_secret_scan_reads_the_text_of_the_pr(checked, key):
    """No key reaches that text today, so the step that writes it is made to add one."""
    make_public(checked, key)
    program(
        checked["bin"] / "python3",
        f'#!/bin/bash\n[ "$2" = missed ] && {{ echo "too {key}"; exit; }}\n'
        f'exec {sys.executable} "$@"\n',
    )
    assert fold(checked, "good").returncode == 1
    assert "a secret in body:3 (github-pat" in checked["ran"].stderr
    assert pushed(checked) is None and kept_window(checked)


@pytest.mark.parametrize(
    "scanner",
    [
        "exit 1",  # gitleaks ends so for its own errors too
        "echo 'git failed' >&2",
        "exit 126",
    ],
)
def test_a_secret_scan_without_a_verdict_stops_the_run(checked, scanner):
    program(checked["bin"] / "gitleaks", f"#!/bin/bash\n{scanner}\n")
    assert fold(checked, "good").returncode == 1
    assert "the check of the commit gave no verdict (2)" in checked["ran"].stderr
    assert pushed(checked) is None and kept_window(checked)


def test_a_machine_without_gitleaks_starts_no_session(checked):
    (checked["bin"] / "gitleaks").unlink()
    assert fold(checked, "good").returncode == 1
    assert "cannot find gitleaks" in checked["ran"].stderr and sessions_run(checked) == 0


@pytest.mark.parametrize("missing", ["name", "email"])
def test_a_machine_without_a_git_identity_starts_no_session(checked, missing):
    config = checked["home"] / ".gitconfig"
    config.write_text(config.read_text().replace(f"\t{missing} =", "\tother ="))
    assert fold(checked, "good").returncode == 1
    assert "git has no user.name" in checked["ran"].stderr and sessions_run(checked) == 0


@pytest.mark.parametrize(
    ("hook", "does", "said"),
    [
        ("pre-commit", "echo x >added.txt && git add added.txt", "gave no verdict (2)"),
        ("pre-commit", f"echo quillfeather >>{CATALOG} && git add -u", "'quillfeather'"),
        ("commit-msg", "echo 'see vault-tools' >>\"$1\"", "the message: the name vault-tools"),
    ],
)
def test_what_a_git_hook_adds_to_the_commit_is_checked_too(checked, hook, does, said):
    program(checked["repo"] / ".git" / "hooks" / hook, f"#!/bin/bash\n{does}\n")
    assert fold(checked, "good").returncode == 1
    assert said in checked["ran"].stderr
    assert pushed(checked) is None and kept_window(checked)


def test_the_commit_that_was_checked_is_the_only_thing_pushed(checked):
    """The scanner's stand-in commits again after the check, and an old tag is not on origin."""
    git(checked["repo"], "-c", "user.email=t@t", "-c", "user.name=t", "tag", "-am", "x", "old")
    program(
        checked["bin"] / "gitleaks",
        """#!/bin/bash
cd "$STUB_DIR"/techne/.claude/worktrees/* || exit
git rev-parse HEAD >"$STUB_DIR/checked"
git -c user.name=t -c user.email=t@t commit -q --allow-empty -m later
""",
    )
    assert fold(checked, "good").returncode == 0, log(checked)
    (at,) = branches(checked)
    assert at.split()[0] == (checked["stub"] / "checked").read_text().strip()
    assert branches(checked, "refs/tags") == []


def test_a_branch_no_pr_came_of_is_deleted_and_the_day_can_be_run_again(checked):
    assert fold(checked, "good", STUB_PR="fails").returncode == 1
    assert "so it is deleted from GitHub" in checked["ran"].stderr
    assert branches(checked) == [] and kept_window(checked)
    (checked["stub"] / "n").unlink()
    assert fold(checked, "good").returncode == 0, log(checked)
    assert GOOD_LINE in (pushed(checked) or "") and (checked["dir"] / "pending").exists()


def test_a_run_killed_before_its_pr_opened_does_not_stop_the_next(checked):
    assert fold(checked, "good", STUB_PR="killed").returncode == -9
    assert (checked["dir"] / "pending").exists() and len(branches(checked)) == 1
    # The next day has a branch and a worktree of its own; here it is the same day.
    (left,) = (checked["repo"] / ".claude" / "worktrees").glob("*")
    git(checked["repo"], "worktree", "remove", "--force", str(left))
    git(checked["repo"], "branch", "-D", left.name.replace("catalog", "chore/catalog", 1))
    git(checked["stub"] / "origin.git", "update-ref", "-d", branches(checked)[0].split()[1])
    (checked["stub"] / "n").unlink()
    assert fold(checked, "good", STUB_FAIL="1").returncode == 1  # no answer is not `none`
    assert "pending kept" in log(checked) and (checked["dir"] / "pending").exists()
    assert fold(checked, "good", STUB_STATE="none").returncode == 0, log(checked)
    assert "its run was cut off, so the window stays at " + OLD in log(checked)
    assert plan_since(checked) == OLD and GOOD_LINE in (pushed(checked) or "")


def test_a_branch_stays_when_gh_cannot_say_whether_it_has_a_pr(checked):
    assert fold(checked, "good", STUB_PR="fails", STUB_BLIND="1").returncode == 1
    assert "could not ask whether" in checked["ran"].stderr
    assert branches(checked) and (checked["dir"] / "pending").exists()


def test_a_pr_that_opened_before_gh_failed_keeps_its_branch(checked):
    assert fold(checked, "good", STUB_PR="late").returncode == 1
    assert "is open" in checked["ran"].stderr
    assert branches(checked) and (checked["dir"] / "pending").exists()


def labelled(world) -> list[str]:
    path = world["stub"] / "labelled"
    return path.read_text().splitlines() if path.exists() else []


@pytest.mark.parametrize(
    ("setting", "added", "refused"),
    [
        ("engine:opus", ["engine:opus"], []),
        (" engine:opus , help wanted,", ["engine:opus", "help wanted"], []),
        ("no-such,-R,engine:opus", ["engine:opus"], ["no-such", "-R"]),
        ("no-such", [], ["no-such"]),
        ("no-such,\nengine:opus\n", ["engine:opus"], ["no-such"]),
        ("", [], []),
        (" , ", [], []),
        (None, [], []),
    ],
)
def test_the_pr_gets_the_labels_the_owner_names(checked, setting, added, refused):
    env = {} if setting is None else {"ELENCHUS_PR_LABELS": setting}
    assert fold(checked, "good", **env).returncode == 0, log(checked)
    (branch,) = [ref.split()[1].removeprefix("refs/heads/") for ref in branches(checked)]
    want = f"pr edit {branch} -R ajbarea/techne --add-label="
    assert labelled(checked) == [want + label for label in added]
    assert "--label documentation " in (checked["stub"] / "pr").read_text()
    said = re.findall(r"the PR is open without the label '(.*)' of", log(checked))
    assert said == refused and "fold-back done" in log(checked)
    # A label that failed leaves the published fold as it was.
    assert GOOD_LINE in (pushed(checked) or "") and (checked["dir"] / "pending").exists()


def test_no_label_is_asked_for_when_no_pr_opened(checked):
    assert fold(checked, "good", STUB_PR="fails", ELENCHUS_PR_LABELS="engine:opus").returncode == 1
    assert labelled(checked) == [] and "without the label" not in log(checked)


def test_a_branch_someone_else_moved_is_not_deleted(checked):
    gh = checked["bin"] / "gh"
    program(gh, gh.read_text().replace('"pr create")', """"pr create")
    git -C "$STUB_DIR/origin.git" update-ref "$(git -C "$STUB_DIR/origin.git" \\
        for-each-ref --format='%(refname)' refs/heads/chore)" main"""))  # fmt: skip
    assert fold(checked, "good", STUB_PR="fails").returncode == 1
    assert "delete it on GitHub by hand" in checked["ran"].stderr and branches(checked)
