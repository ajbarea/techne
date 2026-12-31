"""leftovers.py: what a test run leaves in the temporary folder, seen from outside a whole run."""

from __future__ import annotations

import contextlib
import os
import pathlib
import shutil
import signal
import subprocess
import sys
import textwrap
import threading
import time
import tomllib
from collections.abc import Iterator

import leftovers
import pytest

HERE = pathlib.Path(__file__).resolve().parent
SETTINGS = tomllib.loads((HERE.parent / "pyproject.toml").read_text())["tool"]["pytest"]
BOTH = pytest.mark.parametrize("workers", ["0", "2"])


def heed_signals() -> None:
    """nohup and a shell's `&` hand down ignored signals, which a run would keep."""
    for name in (signal.SIGINT, signal.SIGHUP):
        signal.signal(name, signal.SIG_DFL)


class Checkout:
    """A repo with this plugin and these settings, and a temporary folder of its own."""

    def __init__(self, top: pathlib.Path) -> None:
        self.top, self.temp = top / "repo", top / "T"
        self.runs: list[subprocess.Popen[str]] = []
        self.temp.mkdir(parents=True)
        (self.top / "tests").mkdir(parents=True)
        shutil.copy(HERE / "leftovers.py", self.top / "tests")
        self.write("conftest.py", 'pytest_plugins = ["leftovers"]')
        kept = {k: v for k, v in SETTINGS["ini_options"].items() if k.startswith("tmp_path_")}
        lines = [f"{key} = {value!r}" for key, value in kept.items()]
        (self.top / "pyproject.toml").write_text(
            "\n".join(["[tool.pytest.ini_options]", 'pythonpath = ["tests"]', *lines])
        )

    def write(self, name: str, text: str) -> None:
        (self.top / "tests" / name).write_text(textwrap.dedent(text))

    def start(self, workers: str, *before: str, **env: str) -> subprocess.Popen[str]:
        kept = {k: v for k, v in os.environ.items() if not k.startswith("PYTEST_")}
        command = [*before, sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-n", workers]
        proc = subprocess.Popen(
            command,
            cwd=self.top,
            env={**kept, "TMPDIR": str(self.temp), **env},
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            start_new_session=True,
            preexec_fn=heed_signals,
        )
        self.runs.append(proc)
        return proc

    def end(self) -> None:
        """No process of a run's group outlives the test, however that ends."""
        for proc in self.runs:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()
            if proc.stdout:
                proc.stdout.close()

    def run(self, body: str, workers: str = "0", *before: str) -> tuple[int, str]:
        self.write("test_it.py", body)
        proc = self.start(workers, *before)
        said, _ = proc.communicate(timeout=60)
        return proc.returncode, said

    def left(self, pattern: str = "*") -> list[str]:
        return sorted(p.name for p in self.temp.rglob(pattern))


@pytest.fixture
def checkout(tmp_path) -> Iterator[Checkout]:
    made = Checkout(tmp_path)
    yield made
    made.end()


PASSES = """
    def test_a(tmp_path, tmp_path_factory):
        (tmp_path / "x").write_text("x")
        (tmp_path_factory.mktemp("more") / "y").write_text("y")
"""
FAILS = """
    import tempfile
    def test_good(tmp_path):
        (tmp_path / "of-good").write_text("x")
    def test_bad(tmp_path):
        (tmp_path / "of-bad").write_text("x")
        tempfile.mkdtemp(prefix="stray-")
        assert False
"""


@BOTH
def test_a_passed_run_leaves_nothing(checkout, workers):
    code, said = checkout.run(PASSES, workers)
    assert (code, checkout.left()) == (0, []), said


def test_what_the_tests_write_at_exit_goes_too(checkout):
    code, said = checkout.run("""
        import atexit
        def write(path):
            path.mkdir(parents=True)
            (path / "last-line").write_text("x")
        def test_a(tmp_path): atexit.register(write, tmp_path / "log")
    """)
    assert (code, checkout.left()) == (0, []), said


def test_a_run_without_tests_leaves_nothing(checkout):
    code, said = checkout.run("")
    assert (code, checkout.left()) == (5, []), said


@BOTH
@pytest.mark.parametrize(
    "leak",
    [
        "tempfile.mkdtemp(prefix='stray-')",
        "tempfile.NamedTemporaryFile(prefix='stray-', delete=False).close()",
        "subprocess.run(['mktemp', '-d', '-t', 'stray-XXXXXX'], check=True)",
    ],
)
def test_a_passed_test_that_leaves_something_fails(checkout, workers, leak):
    body = f"import subprocess, tempfile\ndef test_leaky():\n    {leak}\ndef test_clean(): pass\n"
    code, said = checkout.run(body, workers)
    assert code == 1 and "ERROR tests/test_it.py::test_leaky" in said, said
    assert "left stray-" in said and "2 passed, 1 error" in said, said


def test_what_a_fixture_removes_is_not_left(checkout):
    code, said = checkout.run("""
        import shutil, tempfile, pytest
        @pytest.fixture
        def box():
            made = tempfile.mkdtemp()
            yield made
            shutil.rmtree(made)
        def test_a(box): pass
    """)
    assert (code, checkout.left()) == (0, []), said


@pytest.mark.parametrize("name", ["uv-0123456789abcdef.lock", ".org.chromium.Chromium.EmZWEs"])
def test_what_uv_and_chromium_leave_is_let_through_and_no_other_name(checkout, name):
    make = "import pathlib, tempfile\nT = pathlib.Path(tempfile.gettempdir())\n"
    code, said = checkout.run(f"{make}def test_a(): (T / '{name}').touch()\n")
    assert (code, checkout.left()) == (0, []), said
    code, said = checkout.run(f"{make}def test_a(): (T / 'my-{name}').touch()\n")
    assert code == 1 and f"left my-{name}" in said, said


@BOTH
def test_only_the_last_failed_run_is_kept_and_no_passed_test_in_it(checkout, workers):
    for _ in range(3):
        code, said = checkout.run(FAILS, workers)
        assert code == 1 and "error" not in said.splitlines()[-1], said
        assert checkout.left("of-*") == ["of-bad"]
        assert len(checkout.left("stray-*")) == 1
    code, said = checkout.run(PASSES, workers)
    assert code == 0 and checkout.left("of-*") == ["of-bad"], said


def test_no_other_session_loses_its_folders(checkout, tmp_path):
    user = checkout.temp / f"pytest-of-{os.environ.get('USER', 'x')}"
    others = [user / f"pytest-{n}" / "kept" for n in range(5)]
    others.append(checkout.temp / "pytest-0badf00d" / "kept")
    for path in others:
        path.mkdir(parents=True)
    for body in (FAILS, FAILS, PASSES):
        checkout.run(body)
    assert all(path.is_dir() for path in others)
    second = Checkout(tmp_path / "second")
    second.write("test_it.py", FAILS)
    try:
        second.start("0", TMPDIR=str(checkout.temp)).communicate(timeout=60)
    finally:
        second.end()
    assert checkout.left("of-*") == ["of-bad", "of-bad"]  # one of each checkout


@BOTH
def test_a_basetemp_that_the_user_gives_is_used_and_stays(checkout, workers):
    checkout.write("test_it.py", FAILS)
    given = checkout.top / "given"
    checkout.start(workers, PYTEST_ADDOPTS=f"--basetemp={given}").communicate(timeout=60)
    assert len(list(given.rglob("of-bad"))) == 1 and checkout.left() == []


def test_a_lock_on_a_folder_that_was_replaced_meanwhile_is_none(tmp_path):
    folder, got = tmp_path / "folder", []
    folder.mkdir()
    held = leftovers.lock(folder)
    assert held is not None and leftovers.lock(folder) is None
    waits = threading.Thread(target=lambda: got.append(leftovers.lock(folder, wait=True)))
    waits.start()
    waits.join(0.3)
    folder.rmdir()
    folder.mkdir()
    os.close(held)
    waits.join(30)
    assert got == [None]


@BOTH
@pytest.mark.parametrize(
    ("whole_group", "sent"),
    [(True, signal.SIGTERM), (False, signal.SIGTERM), (True, signal.SIGHUP), (True, signal.SIGINT)],
)
def test_a_stopped_run_leaves_no_file_and_no_process(checkout, workers, whole_group, sent):
    checkout.write(
        "test_it.py",
        f"""
        import pathlib, subprocess, tempfile, time, pytest
        @pytest.fixture
        def child():
            proc = subprocess.Popen(["sleep", "300"], start_new_session=True)
            yield proc
            pathlib.Path({str(checkout.top)!r}, "stopping").touch()
            time.sleep(1)  # the second signal comes in here
            proc.kill()
            proc.wait()
        def test_a(tmp_path, child):
            tempfile.mkdtemp()
            pathlib.Path({str(checkout.top)!r}, "started").write_text(str(child.pid))
            time.sleep(300)
        """,
    )
    proc, started = checkout.start(workers), checkout.top / "started"
    try:
        deadline = time.monotonic() + 60
        while not (started.exists() and started.read_text()):
            assert proc.poll() is None and time.monotonic() < deadline
            time.sleep(0.05)
        child = int(started.read_text())
        send = os.killpg if whole_group else os.kill
        send(proc.pid, sent)
        while not (checkout.top / "stopping").exists():
            assert proc.poll() is None and time.monotonic() < deadline
            time.sleep(0.05)
        if sent != signal.SIGINT:  # a second Ctrl-C is the user's way to stop at once
            send(proc.pid, sent)
        said, _ = proc.communicate(timeout=30)
        assert (proc.returncode, checkout.left()) == (2, []), said
        assert not pathlib.Path(f"/proc/{child}").exists()
    finally:
        with contextlib.suppress(FileNotFoundError, ValueError, ProcessLookupError):
            os.kill(int(started.read_text()), signal.SIGKILL)


def test_nohup_still_keeps_a_run_going(checkout):
    body = "import os, signal\ndef test_a(): os.kill(os.getpid(), signal.SIGHUP)\n"
    code, said = checkout.run(body, "0", "nohup")
    assert (code, checkout.left()) == (0, []), said


def test_a_run_that_starts_while_another_removes_the_empty_root_works(checkout):
    checkout.write(
        "conftest.py",
        """
        import leftovers
        pytest_plugins = ["leftovers"]
        real, calls = leftovers.lock, []
        def lock(folder, wait=False):
            calls.append(folder)
            if len(calls) == 1:
                folder.rmdir()
            return real(folder, wait)
        leftovers.lock = lock
        """,
    )
    code, said = checkout.run(PASSES)
    assert (code, checkout.left()) == (0, []), said


def test_a_stop_that_a_test_catches_ends_the_run_after_it(checkout):
    code, said = checkout.run("""
        import os, signal, time
        def test_catches():
            try:
                os.kill(os.getpid(), signal.SIGTERM)
                time.sleep(5)
            except KeyboardInterrupt:
                pass
        def test_next(): pass
    """)
    assert (code, checkout.left()) == (2, []) and "1 passed" in said, said


FIRST = """
    import atexit, pathlib, time
    TOP = pathlib.Path({top!r})
    def slow():
        (TOP / "first-ends").touch()
        deadline = time.monotonic() + 30
        while not (TOP / "second-runs").exists() and time.monotonic() < deadline: time.sleep(0.02)
    def test_first(tmp_path):
        atexit.register(slow)
        assert {passes}
"""
SECOND = """
    import pathlib, time
    TOP = pathlib.Path({top!r})
    def test_second(tmp_path):
        (tmp_path / "x").write_text("x")
        (TOP / "second-runs").touch()
        deadline = time.monotonic() + 30
        while not (TOP / "first-ended").exists() and time.monotonic() < deadline: time.sleep(0.02)
        assert (tmp_path / "x").exists(), "another run removed it"
"""


@pytest.mark.parametrize("passes", [True, False])
def test_a_run_that_ends_leaves_a_running_one_alone(checkout, passes):
    """The second run starts when the first one's tests are over and it has yet to exit."""
    top = str(checkout.top)
    checkout.write("test_it.py", FIRST.format(top=top, passes=passes))
    first = checkout.start("0")
    deadline = time.monotonic() + 60
    while not (checkout.top / "first-ends").exists():
        assert first.poll() is None and time.monotonic() < deadline
        time.sleep(0.02)
    checkout.write("test_it.py", SECOND.format(top=top))
    second = checkout.start("0")
    first_said, _ = first.communicate(timeout=60)
    (checkout.top / "first-ended").touch()
    said, _ = second.communicate(timeout=60)
    assert (first.returncode, second.returncode) == (not passes, 0), first_said + said
    assert bool(checkout.left("test_first0")) == (not passes)
    assert checkout.left("test_second0") == []


def test_no_word_gets_into_a_run_s_path_by_chance(checkout):
    """Hook tests look for git and gh in their input, which names the folder."""
    code, said = checkout.run("""
        import re
        def test_a(tmp_path): assert re.fullmatch("[0-9a-f]{8}", tmp_path.parents[1].name)
    """)
    assert code == 0, said


def test_a_run_that_ends_waits_for_one_that_makes_its_folder(checkout):
    """The new folder has no lock yet, and looks like a killed run's."""
    checkout.write(
        "conftest.py",
        f"""
        import os, pathlib, time, leftovers
        pytest_plugins = ["leftovers"]
        real, top = pathlib.Path.mkdir, pathlib.Path({str(checkout.top)!r})
        def mkdir(self, *args, **kwargs):
            real(self, *args, **kwargs)
            if "SLOW" in os.environ and self.parent == leftovers.own_root():
                (top / "made").touch()
                time.sleep(2)
        pathlib.Path.mkdir = mkdir
        real_remove = leftovers.remove
        def remove(folder):  # the first run ends while the second makes its folder
            while not (top / "made").exists(): time.sleep(0.02)
            real_remove(folder)
        if "SLOW" not in os.environ: leftovers.remove = remove
        """,
    )
    checkout.write("test_it.py", PASSES)
    first = checkout.start("0")
    deadline = time.monotonic() + 60
    while not list(checkout.temp.glob("pytest-*/*/r")):  # it has its folder, and its lock
        assert first.poll() is None and time.monotonic() < deadline
        time.sleep(0.02)
    runs = [first, checkout.start("0", SLOW="1")]
    said = [proc.communicate(timeout=60)[0] for proc in runs]
    assert [proc.returncode for proc in runs] == [0, 0], said
    assert checkout.left() == []


def test_a_program_started_after_the_run_can_be_stopped(checkout):
    checkout.write(
        "conftest.py",
        """
        import atexit, pathlib, signal
        def told(): (pathlib.Path(__file__).parent / "said").write_text(
            str(signal.SIG_IGN in map(signal.getsignal, (1, 2, 15))))
        atexit.register(told)  # before the plugin's, and so after it
        pytest_plugins = ["leftovers"]
        """,
    )
    code, said = checkout.run(PASSES)
    assert (code, (checkout.top / "tests" / "said").read_text()) == (0, "False"), said


def test_many_runs_at_once_all_pass_and_leave_nothing(checkout):
    checkout.write("test_it.py", PASSES)
    for _ in range(3):
        runs = [checkout.start("0") for _ in range(4)]
        said = [proc.communicate(timeout=60)[0] for proc in runs]
        assert [proc.returncode for proc in runs] == [0] * 4, said
    assert checkout.left() == []


def test_the_next_run_removes_what_a_killed_one_left(checkout):
    checkout.run(FAILS)
    code, _ = checkout.run("""
        import os, signal
        def test_killed(tmp_path): os.kill(os.getpid(), signal.SIGKILL)
    """)
    assert code == -signal.SIGKILL and checkout.left("test_killed0")
    code, said = checkout.run(PASSES)
    assert code == 0 and checkout.left("test_killed0") == [], said
    assert checkout.left("of-*") == ["of-bad"]  # the last failed run's stays


def test_a_passed_run_lets_go_of_the_failed_one_it_keeps(checkout):
    """Or a failed run that ends meanwhile takes that one for a running one, and two stay."""
    checkout.run(FAILS)
    checkout.run("""
        import os, signal
        def test_killed(tmp_path): os.kill(os.getpid(), signal.SIGKILL)
    """)
    checkout.write(
        "conftest.py",
        """
        import pathlib, leftovers
        pytest_plugins = ["leftovers"]
        real = leftovers.remove
        def remove(folder):
            (kept,) = folder.parent.glob("*/failed")
            if held := leftovers.lock(kept.parent):
                leftovers.unlock(held)
            (pathlib.Path(__file__).parent / "said").open("a").write(f"{held is not None} ")
            real(folder)
        leftovers.remove = remove
        """,
    )
    code, said = checkout.run(PASSES)
    assert code == 0 and checkout.left("test_killed0") == [], said
    assert (checkout.top / "tests" / "said").read_text() == "True True "


@pytest.mark.parametrize("sent", ["SIGTERM", "SIGINT"])
def test_a_stop_while_the_folder_is_removed_does_not_cut_that_short(checkout, sent):
    checkout.write(
        "conftest.py",
        f"""
        import os, signal, leftovers
        pytest_plugins = ["leftovers"]
        real = leftovers.remove
        def remove(folder):
            os.kill(os.getpid(), signal.{sent})
            real(folder)
        leftovers.remove = remove
        """,
    )
    code, said = checkout.run(PASSES)
    assert (code, checkout.left()) == (0, []) and "Traceback" not in said, said


def test_a_fork_that_outlives_a_failed_run_does_not_keep_its_folder(checkout):
    body = """
        import os, pathlib, time
        def test_bad(tmp_path):
            (tmp_path / "of-bad").touch()
            if not os.fork():
                os.setsid()  # it outlives the run
                for fd in range(256):  # all but the lock's, so that nobody waits for the output
                    if not os.path.isdir(f"/proc/self/fd/{fd}"):
                        try: os.close(fd)
                        except OSError: pass
                deadline = time.monotonic() + 60
                while os.path.exists("tests") and time.monotonic() < deadline: time.sleep(0.05)
                os._exit(0)
            assert False
    """
    try:
        for _ in range(2):
            assert checkout.run(body)[0] == 1
        assert checkout.left("of-bad") == ["of-bad"]
    finally:  # the forks end when this is gone
        shutil.rmtree(checkout.top / "tests")


def test_a_fork_of_the_run_that_ends_removes_nothing(checkout):
    code, said = checkout.run("""
        import atexit, os
        def test_a(tmp_path):
            if not (child := os.fork()):
                atexit._run_exitfuncs()
                os._exit(0)
            os.waitpid(child, 0)
            assert tmp_path.is_dir()
    """)
    assert (code, checkout.left()) == (0, []), said


def test_a_folder_that_a_test_made_read_only_goes_too(checkout):
    code, said = checkout.run("""
        def test_a(tmp_path):
            (tmp_path / "shut" / "in").mkdir(parents=True)
            (tmp_path / "shut").chmod(0o500)
    """)
    assert (code, checkout.left()) == (0, []), said


@BOTH
@pytest.mark.parametrize("scope", ["module", "session"])
def test_a_shared_fixture_is_judged_when_it_is_over(checkout, workers, scope):
    body = """
        import shutil, tempfile, pytest
        @pytest.fixture(scope={scope!r})
        def box():
            made = tempfile.mkdtemp(prefix="wide-")
            yield made
            {end}
        def test_a(box): pass
        def test_b(box): pass
    """
    code, said = checkout.run(body.format(scope=scope, end="shutil.rmtree(made)"), workers)
    assert (code, checkout.left()) == (0, []), said
    code, said = checkout.run(body.format(scope=scope, end="pass"), workers)
    assert code == 1 and "share, left wide-" in said, said


@pytest.mark.parametrize("elsewhere", [True, False])
def test_pytests_own_variable_for_the_place_is_heeded(checkout, elsewhere):
    place = checkout.top / "elsewhere"
    place.mkdir()
    checkout.write("test_it.py", FAILS)
    checkout.start("0", PYTEST_DEBUG_TEMPROOT=str(place) if elsewhere else "").communicate()
    (root,) = (place if elsewhere else checkout.temp).iterdir()
    assert not root.name.startswith("pytest-of-")
    assert len(list(place.iterdir())) == elsewhere


def test_a_folder_of_another_user_is_refused(checkout):
    checkout.write(
        "conftest.py",
        """
        import os
        pytest_plugins = ["leftovers"]
        other = os.getuid() + 1
        os.getuid = lambda: other
        """,
    )
    code, said = checkout.run(PASSES)
    assert code == 4 and "is not a folder of yours" in said, said


def test_a_folder_that_is_a_link_is_refused(checkout):
    checkout.run(FAILS)
    (root,) = checkout.temp.iterdir()
    elsewhere = root.rename(checkout.top / "elsewhere")
    root.symlink_to(elsewhere)
    before = sorted(elsewhere.rglob("*"))
    code, said = checkout.run(PASSES)
    assert code == 4 and "is not a folder of yours" in said, said
    assert sorted(elsewhere.rglob("*")) == before
