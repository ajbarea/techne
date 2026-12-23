"""Tests for the shared logger, applog.py, and the sample lines every language is held to.

It runs without conftest.py too, so CI can run this one file on Windows and macOS. A program under
test is a child process on TECHNE_GUARD_PYTHON (`make test-hooks-oldest` sets it to 3.9), since the
hooks, the exit line and the rotation between processes only exist in a real one.
"""

from __future__ import annotations

import ast
import datetime
import enum
import importlib.util
import io
import json
import logging
import os
import re
import signal
import stat
import subprocess
import sys
import threading
import time
import types
from collections import Counter
from collections.abc import Iterator
from pathlib import Path

import jsonschema
import pytest

ROOT = Path(__file__).resolve().parent.parent
SKILL = ROOT / "plugins" / "techne" / "skills" / "logging"
SHARED = SKILL / "templates" / "shared"
PY = os.environ.get("TECHNE_GUARD_PYTHON", sys.executable)
SCHEMA = json.loads((SHARED / "log_schema.json").read_text(encoding="utf-8"))
VALID = jsonschema.Draft202012Validator(SCHEMA)
SAMPLES = [
    json.loads(row)
    for row in (SHARED / "log_samples.jsonl").read_text(encoding="utf-8").splitlines()
]
posix = pytest.mark.skipif(os.name == "nt", reason="POSIX modes, signals or fork")


def load(name: str = "applog") -> types.ModuleType:
    spec = importlib.util.spec_from_file_location(name, SHARED / "applog.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def al(monkeypatch: pytest.MonkeyPatch) -> Iterator[types.ModuleType]:
    """The logger as a new process has it; the hooks and the root logger go back afterwards."""
    monkeypatch.delenv("TRACEPARENT", raising=False)
    root = logging.getLogger()
    kept, level = root.handlers[:], root.level
    monkeypatch.setattr(sys, "excepthook", sys.excepthook)
    monkeypatch.setattr(threading, "excepthook", threading.excepthook)
    module = load()
    monkeypatch.setattr(module.atexit, "register", lambda *a: None)
    yield module
    for handler in root.handlers[:]:
        if handler not in kept:
            root.removeHandler(handler)
            handler.close()
    root.setLevel(level)


def read(path: Path) -> list[dict]:
    """Every line of path, each a valid line of the schema."""
    data = path.read_bytes()
    assert data.endswith(b"\n") and b"\r" not in data
    rows = [json.loads(row) for row in data.decode("ascii").split("\n")[:-1]]
    for row in rows:
        VALID.validate(row)
    return rows


def child_env(**env: str) -> dict[str, str]:
    base = {k: v for k, v in os.environ.items() if k != "TRACEPARENT"}
    return {**base, "PYTHONPATH": str(SHARED), "PYTHONDONTWRITEBYTECODE": "1", **env}


def program(
    tmp_path: Path, body: str, setup: str = "", **env: str
) -> tuple[subprocess.CompletedProcess[str], list[dict]]:
    """Run BODY after setup() in its own process; the process and the lines it logged."""
    log = tmp_path / "log" / "demo.log"
    source = (
        "import logging, sys, os, threading, applog\n"
        f"applog.setup('demo', '1.0', file={str(log)!r}{', ' if setup else ''}{setup})\n"
        f"log = logging.getLogger('demo.part')\n{body}\n"
    )
    done = subprocess.run(
        [PY, "-c", source],
        capture_output=True,
        text=True,
        env=child_env(**env),
        check=False,
        timeout=60,
    )
    return done, read(log) if log.exists() else []


def lines_of(rows: list[dict]) -> list[dict]:
    """rows without the start and the goodbye."""
    return [r for r in rows if r["event"] not in ("process.start", "process.stop")]


# --- the sample lines -------------------------------------------------------------------------

LEVELS = {"DEBUG": 10, "INFO": 20, "WARN": 30, "ERROR": 40, "CRITICAL": 50}


@pytest.mark.parametrize("sample", SAMPLES, ids=[s["case"] for s in SAMPLES])
def test_a_sample_line(al, monkeypatch, sample: dict) -> None:
    given, expected = sample["given"], sample["line"]
    VALID.validate(expected)
    if given["traceparent"]:
        monkeypatch.setenv("TRACEPARENT", given["traceparent"])
    log = al.Log(given["service"], given["version"], given["run_id"])
    record = logging.LogRecord(
        given["target"], LEVELS[given["level"]], "", 0, given["message"], None, None
    )
    record.created = given["time_ms"] / 1000
    record.__dict__.update(event=given["event"], fields=given["fields"])
    failure = given.get("exception")
    if failure:
        record.exc_text = failure["stacktrace"]
        monkeypatch.setattr(
            al, "_exception", lambda r: {f"exception.{k}": failure[k] for k in failure}
        )
    data = al._json(al._entry(record, log))
    assert data.count(b"\n") == 1 and data.endswith(b"\n") and b"\r" not in data
    line = json.loads(data)
    assert line == expected
    assert list(line)[: len(SCHEMA["required"])] == SCHEMA["required"]


def test_the_schema_refuses_a_wrong_line() -> None:
    good = SAMPLES[0]["line"]
    for change in (
        {"ts": "2025-10-28T12:00:00Z"},
        {"level": "WARNING"},
        {"event": ""},
        {"trace_id": "0" * 32},
        {"span_id": "b7ad6b7169203331"},  # a span without its trace
        {"outcome": "ok", "duration_ms": 1},
        {"outcome": "success"},  # no duration
        {"duration_ms": "12"},
    ):
        assert not VALID.is_valid({**good, **change}), change
    for key in SCHEMA["required"]:
        assert not VALID.is_valid({k: v for k, v in good.items() if k != key}), key


def test_the_schema_states_the_limits_the_logger_uses(al) -> None:
    limits = SCHEMA["x-limits"]
    assert (limits["text"], limits["items"], limits["depth"]) == (
        al.MAX_TEXT,
        al.MAX_ITEMS,
        al.MAX_DEPTH,
    )
    assert SCHEMA["x-masked"]["text"] == al.MASK


# --- values -----------------------------------------------------------------------------------


class Broken:
    def __str__(self) -> str:
        raise RuntimeError("no")


class Color(str, enum.Enum):  # noqa: UP042  # StrEnum needs 3.11; programs still have these
    RED = "red"


class Code(enum.IntEnum):
    BAD = 3


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (float("nan"), "nan"),
        (float("-inf"), "-inf"),
        (2**64 - 1, 2**64 - 1),
        (2**64, str(2**64)),
        (Path("a.txt"), "a.txt"),
        (b"a\xff", "a\\xff"),
        (Color.RED, "red"),
        (Code.BAD, 3),
        ({3: "x"}, {"3": "x"}),
        (datetime.date(2026, 1, 2), "2026-01-02"),
        ((1, 2), [1, 2]),
        ({"b", "a"}, ["a", "b"]),
        ("\udcff", "\\udcff"),
        (ValueError("bad"), "ValueError: bad"),
        (Broken(), "[Broken: str() raised RuntimeError]"),
        ([Broken()], ["[Broken: str() raised RuntimeError]"]),
        ("", ""),
    ],
    ids=lambda v: type(v).__name__,
)
def test_a_value_reaches_json(al, value: object, expected: object) -> None:
    assert json.loads(json.dumps(al._clean(value), allow_nan=False)) == expected


def test_a_numpy_number_stays_a_number(al) -> None:
    np = pytest.importorskip("numpy")
    assert al._clean(np.int64(3)) == 3 and al._clean(np.float32(0.5)) == 0.5
    assert al._clean(np.bool_(True)) is True


def test_long_wide_deep_and_looping_values_are_cut_and_say_so(al) -> None:
    assert al._clean("x" * 4096) == "x" * 4096
    assert al._clean("x" * 4097) == "x" * 4096 + "[cut, 4096 of 4097 characters]"
    assert al._clean(b"x" * 5000).endswith("[cut, 4096 of 5000 bytes]")
    assert al._clean(list(range(100))) == list(range(100))
    assert al._clean(list(range(101)))[-1] == "[cut, 100 of 101 items]"
    assert al._clean({i: i for i in range(101)})["[cut]"] == "100 of 101 items"
    loop: list = []
    loop.append(loop)
    assert "[too deep]" in json.dumps(al._clean(loop))


def test_a_huge_line_loses_its_fields_not_its_event(al, tmp_path: Path) -> None:
    path = tmp_path / "big.log"
    al.setup("demo", "1", file=path, stderr=False)
    wide = {f"k{i}": ["y" * 4000] * 90 for i in range(5)}
    al.event(logging.getLogger("demo"), logging.ERROR, "job.failed", "job failed", **wide)
    row = read(path)[-1]
    assert row["event"] == "job.failed" and row["message"] == "job failed"
    assert "bytes, over 131072" in row["log_error"] and "k0" not in row


# --- masking ----------------------------------------------------------------------------------

SECRETS = (
    "password passwd db_password apiKey api_key X-API-Key API_KEY client_secret private_key "
    "secretAccessKey access_token id_token authorization Proxy-Authorization cookie Set-Cookie "
    "bearer jwt passphrase credentials connection_string token_url webhook_secret"
).split()
PLURALS = "tokens api_keys secrets passwords cookies".split()
PLAIN = (
    "token_count tokens_total password_set has_token secret_name key keyboard api key_id monkey "
    "token_type cookie_path credentials_file max_tokens_limit author secretary session_id"
).split()


@pytest.mark.parametrize("name", SECRETS)
def test_a_secret_looking_name_is_masked_at_any_depth(al, name: str) -> None:
    for value in ("s3cr3t", 1234, ["s3cr3t"], {"a": "s3cr3t"}, b"s3cr3t"):
        for shown in (al._named(name, value, 0), al._clean({"in": [{name: value}]})):
            assert "s3cr3t" not in json.dumps(shown) and "1234" not in json.dumps(shown)
            assert al.MASK in json.dumps(shown)
    assert al._named(name, None, 0) is None and al._named(name, "", 0) == ""


@pytest.mark.parametrize("name", PLURALS)
def test_a_plural_shows_counts_and_hides_text(al, name: str) -> None:
    assert al._named(name, 512, 0) == 512
    assert al._named(name, "s3cr3t", 0) == al._named(name, ["s3cr3t"], 0) == al.MASK
    assert al._named(name, {"in": 5, "raw": "s", "token": 7}, 0) == {
        "in": 5,
        "raw": al.MASK,
        "token": al.MASK,
    }


@pytest.mark.parametrize("name", PLAIN)
def test_a_name_that_only_describes_a_secret_is_shown(al, name: str) -> None:
    assert al._named(name, "v", 0) == "v"


def test_the_logger_masks_every_name_the_check_calls_a_secret(al) -> None:
    """logcheck.py flags a name in code; the logger must hide at least those."""
    spec = importlib.util.spec_from_file_location("lc", SKILL / "scripts" / "logcheck.py")
    assert spec and spec.loader
    check = importlib.util.module_from_spec(spec)
    sys.modules["lc"] = check
    spec.loader.exec_module(check)
    parts = sorted(check.SECRET_WORDS | check.DESCRIBES | {"id", "db", "key", "api", "client"})
    names = [*parts, *(f"{a}_{b}" for a in parts for b in parts)]
    flagged = [n for n in names if check.secret_like(n)]
    assert len(flagged) > 100
    assert [n for n in flagged if al.secret_name(n) != "one"] == []


# --- a program's lines ------------------------------------------------------------------------


def test_a_plain_call_an_event_and_a_unit(tmp_path: Path) -> None:
    done, rows = program(
        tmp_path,
        "log.info('synced %d repos', 3)\n"
        "log.info('flat', extra={'event': 'a.b', 'n': 1})\n"
        "applog.event(log, 30, 'pane.refused', 'not ours', name='x', level='y', n=2)\n"
        "with applog.unit(log, 'corpus.fetched', source='s') as facts: facts['rows'] = 4\n",
    )
    assert (done.returncode, done.stdout) == (0, "")
    assert [r["event"] for r in rows] == [
        "process.start", None, "a.b", "pane.refused", "corpus.fetched", "process.stop",
    ]  # fmt: skip
    plain, flat, refused, unit = rows[1:5]
    assert plain["message"] == "synced 3 repos" and plain["target"] == "demo.part"
    assert flat["n"] == 1
    assert (refused["level"], refused["name"], refused["field.level"]) == ("WARN", "x", "y")
    assert (unit["outcome"], unit["rows"], unit["source"]) == ("success", 4, "s")
    assert type(unit["duration_ms"]) is float
    assert len({r["run_id"] for r in rows}) == 1
    assert re.fullmatch(r"[a-f][0-9a-f]{11}", rows[0]["run_id"])
    assert len(done.stderr.splitlines()) == 4  # the start and the goodbye stay out of it
    assert re.match(
        r"[\d-]{10} [\d:]{8} INFO  demo\.part: synced 3 repos$", done.stderr.splitlines()[0]
    )


def test_each_start_has_its_own_run_id(tmp_path: Path) -> None:
    program(tmp_path, "")
    _, rows = program(tmp_path, "")
    assert [r["event"] for r in rows] == ["process.start", "process.stop"] * 2
    assert rows[0]["run_id"] == rows[1]["run_id"] != rows[2]["run_id"] == rows[3]["run_id"]


@pytest.mark.parametrize(
    ("body", "outcome", "level", "kind"),
    [
        ("raise TimeoutError('30 s')", "failure", "ERROR", "TimeoutError"),
        ("facts['outcome'] = 'failure'", "failure", "ERROR", None),
        ("facts['outcome'] = 'fine'", "failure", "ERROR", None),
        ("raise KeyboardInterrupt", "cancelled", "WARN", "KeyboardInterrupt"),
        ("sys.exit(0)", "success", "INFO", None),
        ("sys.exit(2)", "failure", "ERROR", "SystemExit"),
    ],
)
def test_how_a_unit_ends(
    tmp_path: Path, body: str, outcome: str, level: str, kind: str | None
) -> None:
    _, rows = program(
        tmp_path,
        f"try:\n  with applog.unit(log, 'w.done') as facts: {body}\nexcept BaseException: pass",
    )
    (row,) = lines_of(rows)
    assert (row["outcome"], row["level"], row.get("exception.type")) == (outcome, level, kind)
    assert ("log_error" in row) == ("'fine'" in body)


def test_an_uncaught_error_is_logged_and_the_program_ends_as_it_would(tmp_path: Path) -> None:
    body = "def load(): return open('/no/such/config.toml')\nload()"
    done, rows = program(tmp_path, body)
    bare = subprocess.run([PY, "-c", body], capture_output=True, text=True, check=False)
    assert (done.returncode, done.stdout) == (bare.returncode, bare.stdout) == (1, "")
    assert done.stderr.count("Traceback") == bare.stderr.count("Traceback") == 1
    failure, stop = rows[-2:]
    assert (failure["event"], failure["level"]) == ("exception", "CRITICAL")
    assert failure["exception.type"] == "FileNotFoundError"
    assert "/no/such/config.toml" in failure["exception.message"]
    assert "in load" in failure["exception.stacktrace"]
    assert (stop["event"], stop["uncaught"], stop["errors"]) == ("process.stop", True, 1)


def test_a_hook_that_was_there_still_runs(tmp_path: Path) -> None:
    log = tmp_path / "d.log"
    source = (
        "import sys, threading, applog\n"
        "sys.excepthook = lambda *a: print('mine', a[0].__name__)\n"
        "threading.excepthook = lambda a: print('thread', a.exc_type.__name__)\n"
        f"applog.setup('demo', '1', file={str(log)!r}, stderr=False)\n"
        "t = threading.Thread(target=lambda: 1 / 0, name='worker'); t.start(); t.join()\n"
        "q = threading.Thread(target=sys.exit); q.start(); q.join()\n"
        "raise KeyError('k')\n"
    )
    done = subprocess.run(
        [PY, "-c", source], capture_output=True, text=True, env=child_env(), check=False
    )
    assert done.stdout.split("\n") == [
        "thread ZeroDivisionError",
        "thread SystemExit",
        "mine KeyError",
        "",
    ]
    rows = lines_of(read(log))
    assert [(r["level"], r["exception.type"], r.get("thread")) for r in rows] == [
        ("ERROR", "ZeroDivisionError", "worker"),
        ("CRITICAL", "KeyError", None),
    ]


@posix
def test_a_killed_program_leaves_no_goodbye(tmp_path: Path) -> None:
    done, rows = program(tmp_path, "log.info('working')\nos.kill(os.getpid(), 9)")
    assert done.returncode == -signal.SIGKILL
    assert [r["event"] for r in rows] == ["process.start", None]
    assert rows[0]["pid"] > 0


@posix
def test_a_forked_child_says_no_goodbye(tmp_path: Path) -> None:
    _, rows = program(
        tmp_path,
        "pid = os.fork()\nlog.info('child' if pid == 0 else 'parent')\n"
        "if pid == 0: sys.exit(0)\nos.waitpid(pid, 0)",
    )
    assert Counter(r["message"] for r in rows) == {
        "started": 1,
        "child": 1,
        "parent": 1,
        "stopped": 1,
    }


def test_start_and_stop_are_kept_at_any_level_and_the_goodbye_counts(tmp_path: Path) -> None:
    body = (
        "for i in range(3): log.warning('slow %d', i)\n"
        "log.error('x', extra={'event': 'a.b'})\nlog.info('no')"
    )
    _, rows = program(tmp_path, body, "level=logging.WARNING")
    assert [r["event"] for r in rows] == ["process.start", None, None, None, "a.b", "process.stop"]
    assert rows[-1]["warned_about"] == {"slow %d": 3, "a.b": 1}
    assert (rows[-1]["warnings"], rows[-1]["errors"], rows[-1]["uncaught"]) == (3, 1, False)


@pytest.mark.parametrize(
    ("value", "level", "warned"),
    [
        ("debug", "DEBUG", False),
        (" WARNING ", "WARN", False),
        ("", "INFO", False),
        ("loud", "INFO", True),
    ],
)
def test_the_level_variable(tmp_path: Path, value: str, level: str, warned: bool) -> None:
    done, rows = program(tmp_path, "", DEMO_LOG_LEVEL=value)
    assert rows[0]["log_level"] == level
    bad = [r for r in rows if r["event"] == "log.bad_level"]
    assert [r["value"] for r in bad] == (["loud"] if warned else [])
    assert ("DEMO_LOG_LEVEL" in done.stderr) == warned


def test_a_second_setup_changes_nothing(tmp_path: Path) -> None:
    log = str(tmp_path / "log" / "demo.log")
    _, rows = program(
        tmp_path,
        f"a = applog.setup('demo', '1.0', file={log!r})\n"
        "b = applog.setup('other', '2.0', file=False)\nassert a is b\nlog.info('once')",
    )
    assert [r["event"] for r in rows] == [
        "process.start",
        "log.setup_ignored",
        None,
        "process.stop",
    ]
    assert rows[1]["asked_service"] == "other"


def test_stderr_can_be_off_or_have_a_level(tmp_path: Path) -> None:
    body = "log.info('low')\nlog.warning('high')"
    assert program(tmp_path, body, "stderr=False")[0].stderr == ""
    shown = program(tmp_path, body, "stderr=logging.WARNING")[0].stderr
    assert "high" in shown and "low" not in shown


def test_a_terminal_line_cannot_be_forged_or_drive_the_terminal(tmp_path: Path) -> None:
    done, _ = program(
        tmp_path,
        "log.info('a\\n2026-01-01 00:00:00 ERROR fake\\x1b[2J', extra={'k': 'v\\r\\nw'})\n"
        "try: raise ValueError('b\\n2026-01-01 00:00:00 ERROR fake\\x1b[2J')\n"
        "except ValueError: log.exception('failed')",
    )
    assert "\x1b" not in done.stderr
    assert not [row for row in done.stderr.splitlines() if row.startswith("2026-01-01 00:00:00")]
    assert "  ValueError: b" in done.stderr


def test_a_call_whose_arguments_do_not_fit_keeps_its_line(tmp_path: Path) -> None:
    done, rows = program(tmp_path, "log.info('%d repos', 'three')\nlog.info('next')")
    first, second = lines_of(rows)
    assert first["message"] == "%d repos" and first["log_args"] == ["three"]
    assert first["log_error"].startswith("TypeError") and second["message"] == "next"
    assert "Traceback" not in done.stderr


# --- never into the program -------------------------------------------------------------------


@pytest.mark.parametrize("how", ["folder-is-a-file", "path-is-a-folder"])
def test_a_log_that_cannot_be_written_is_said_once_and_changes_nothing(
    tmp_path: Path, how: str
) -> None:
    (tmp_path / "f").write_text("")
    path = tmp_path / "f" / "demo.log" if how == "folder-is-a-file" else tmp_path
    source = (
        "import logging, applog\n"
        f"applog.setup('demo', '1', file={str(path)!r})\n"
        "for i in range(5): logging.info('n %d', i)\nprint('result')\nraise SystemExit(3)\n"
    )
    done = subprocess.run(
        [PY, "-c", source], capture_output=True, text=True, env=child_env(), check=False
    )
    assert (done.returncode, done.stdout) == (3, "result\n")
    assert done.stderr.count("a log line was not written") == 1
    assert done.stderr.count("INFO  root: n ") == 5 and "Traceback" not in done.stderr


@pytest.mark.skipif(not os.path.exists("/dev/full"), reason="no /dev/full")
def test_a_full_disk_changes_nothing() -> None:
    source = (
        "import logging, applog\napplog.setup('demo', '1', file='/dev/full')\n"
        "logging.info('x')\nprint('result')\n"
    )
    done = subprocess.run(
        [PY, "-c", source], capture_output=True, text=True, env=child_env(), check=False
    )
    assert (done.returncode, done.stdout) == (0, "result\n")
    assert "No space left on device" in done.stderr


@posix
def test_a_short_write_leaves_the_next_line_whole(al, tmp_path: Path, monkeypatch) -> None:
    path = tmp_path / "s.log"
    log = al.setup("demo", "1", file=path, stderr=False)
    real = os.write
    monkeypatch.setattr(
        al.os, "write", lambda fd, data: real(fd, data[:20] if len(data) > 20 else data)
    )
    logging.getLogger("demo").info("cut short")
    monkeypatch.setattr(al.os, "write", real)
    logging.getLogger("demo").info("whole")
    rows = path.read_text().splitlines()
    assert len(rows) == 3 and len(rows[1]) == 20 and json.loads(rows[2])["message"] == "whole"
    assert log.lost == 1


def test_no_stderr_at_all_is_no_error(al, tmp_path: Path, monkeypatch) -> None:
    log = al.setup("demo", "1", file=tmp_path / "n.log")
    monkeypatch.setattr(sys, "stderr", None)
    logging.getLogger("demo").warning("quiet")
    log.problem(OSError("x"), lost=False)
    assert read(tmp_path / "n.log")[-1]["message"] == "quiet"


# --- the file ---------------------------------------------------------------------------------


@posix
def test_the_file_is_private_even_when_it_was_not(tmp_path: Path) -> None:
    (tmp_path / "log").mkdir()
    path = tmp_path / "log" / "demo.log"
    path.touch(0o644)
    path.chmod(0o644)
    program(tmp_path, "for i in range(30): log.info('x' * 100)", "max_bytes=2000")
    files = [p for p in path.parent.iterdir() if p.name != ".demo.log.lock"]
    assert len(files) > 2
    assert {stat.S_IMODE(p.stat().st_mode) for p in path.parent.iterdir()} == {0o600}


@pytest.mark.parametrize("locked", [False, True])
def test_it_rotates_by_size_and_keeps_n(tmp_path: Path, locked: bool) -> None:
    if os.name == "nt" and not locked:
        pytest.skip("Windows always locks")
    _, last = program(
        tmp_path,
        "for i in range(200): log.info('n %04d', i)",
        f"max_bytes=3000, keep=3, stderr=False, lock_writes={locked}",
    )
    names = sorted(p.name for p in (tmp_path / "log").iterdir())
    assert names == [".demo.log.lock", "demo.log", "demo.log.1", "demo.log.2", "demo.log.3"]
    kept: list[dict] = []
    for name in ("demo.log.3", "demo.log.2", "demo.log.1", "demo.log"):
        path = tmp_path / "log" / name
        assert path.stat().st_size <= 3000
        kept += read(path)
    numbers = [r["message"] for r in kept if r["event"] is None]
    assert numbers == [f"n {i:04d}" for i in range(200 - len(numbers), 200)]
    assert last[-1]["event"] == "process.stop"


@posix
def test_a_line_follows_the_path_when_the_file_is_moved_or_its_folder_deleted(
    tmp_path: Path,
) -> None:
    _, rows = program(
        tmp_path,
        "import shutil\nf = applog.setup.__globals__['_current'].path\nlog.info('one')\n"
        "os.rename(f, f + '.old')\nlog.info('two')\n"
        "shutil.rmtree(os.path.dirname(f))\nlog.info('three')",
    )
    assert [r["message"] for r in rows] == ["three", "stopped"]


@posix
def test_a_held_lock_never_stops_a_line(al, tmp_path: Path) -> None:
    """Another process is stuck in a rotation: lines still go to the file, now past its cap."""
    import fcntl

    path = tmp_path / "h.log"
    log = al.setup("demo", "1", file=path, stderr=False, max_bytes=500)
    with open(tmp_path / ".h.log.lock", "w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        began = time.monotonic()
        for i in range(20):
            logging.getLogger("demo").info("n %d", i)
        assert time.monotonic() - began < 1
    assert len(read(path)) == 21 and log.lost == 0
    logging.getLogger("demo").info("after")
    assert (tmp_path / "h.log.1").exists() and len(read(path)) == 1


@posix
@pytest.mark.skipif(os.name == "posix" and os.geteuid() == 0, reason="root ignores folder modes")
def test_a_folder_that_takes_no_lock_file_still_takes_lines(al, tmp_path: Path, capsys) -> None:
    folder = tmp_path / "ro"
    folder.mkdir()
    (folder / "r.log").touch()
    folder.chmod(0o500)
    try:
        log = al.setup("demo", "1", file=folder / "r.log", stderr=False, max_bytes=300)
        for i in range(5):
            logging.getLogger("demo").info("n %d", i)
        assert len(read(folder / "r.log")) == 6 and log.lost == 0
    finally:
        folder.chmod(0o700)
    assert capsys.readouterr().err.count("not rotated") == 1


@posix
def test_a_new_file_is_private_from_its_first_moment(al, tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(al.os, "fchmod", lambda *a: None)  # no later repair to lean on
    al.setup("demo", "1", file=tmp_path / "m.log", stderr=False)
    logging.getLogger("demo").info("x")
    assert stat.S_IMODE((tmp_path / "m.log").stat().st_mode) == 0o600


def test_a_line_is_ascii_so_every_reader_sees_one_line(al, tmp_path: Path) -> None:
    path = tmp_path / "s.log"
    al.setup("demo", "1", file=path, stderr=False)
    logging.getLogger("demo").info("a\u2028b\u0085c\r\nd \u00e9")
    raw = path.read_bytes()
    assert raw.isascii() and len(raw.decode().splitlines()) == 2
    assert read(path)[-1]["message"] == "a\u2028b\u0085c\r\nd \u00e9"


@posix
def test_a_file_another_process_already_rotated_is_not_rotated_again(al, tmp_path: Path) -> None:
    """Both saw the file full; the second must not push the new, nearly empty one out."""
    path = tmp_path / "t.log"
    log = al.setup("demo", "1", file=path, stderr=False, lock_writes=False)
    logging.getLogger("demo").info("one")
    path.rename(tmp_path / "t.log.1")
    path.write_text("new\n")
    assert log._file._rotate() is True
    assert path.read_text() == "new\n" and not (tmp_path / "t.log.2").exists()


def test_a_line_that_cannot_have_the_lock_is_counted_never_written_over(
    al, tmp_path: Path, monkeypatch, capsys
) -> None:
    path = tmp_path / "w.log"
    log = al.setup("demo", "1", file=path, stderr=False, lock_writes=True)
    monkeypatch.setattr(log._file, "_patience", 0.6)
    holder = log._file._lock(0)
    began = time.monotonic()
    for _ in range(5):
        logging.getLogger("demo").info("no")
    assert 0.6 <= time.monotonic() - began < 2  # the first waits, the rest hardly
    assert len(read(path)) == 1 and log.lost == 5
    log._file._unlock(holder)
    logging.getLogger("demo").info("yes")
    assert read(path)[-1]["message"] == "yes" and log._file._patience == al.LOCK_WAIT
    assert capsys.readouterr().err.count("keeps the log's lock") == 1


@posix
def test_the_lock_is_given_back_though_a_forked_child_still_holds_a_copy(al, tmp_path) -> None:
    log = al.setup("demo", "1", file=tmp_path / "u.log", stderr=False)
    lock = log._file._lock(0)
    childs = os.dup(lock)
    log._file._unlock(lock)
    again = log._file._lock(0)
    log._file._unlock(again)
    os.close(childs)


@posix
def test_a_file_system_without_locks_still_takes_lines(al, tmp_path: Path, monkeypatch) -> None:
    def refuse(*_: object) -> None:
        raise OSError(37, "No locks available")

    monkeypatch.setattr(al.fcntl, "flock", refuse)
    path = tmp_path / "k.log"
    log = al.setup("demo", "1", file=path, stderr=False, lock_writes=True, max_bytes=100)
    logging.getLogger("demo").info("kept")
    assert read(path)[-1]["message"] == "kept" and log.lost == 0


MOUNTS = """\
22 1 8:1 / / rw shared:1 - ext4 /dev/sda1 rw
30 22 0:30 / /mnt/c rw - 9p C:\\ rw
31 22 0:31 / /mnt/my\\040disk rw - xfs /dev/sdb rw
32 22 0:32 / /home/u/share rw - nfs4 host:/x rw
33 22 0:33 / /data rw - ext4 /dev/sdc rw
34 22 0:34 / /data rw - cifs //host/x rw
"""


@pytest.mark.parametrize(
    ("path", "platform", "locked"),
    [
        ("/var/log/a.log", "linux", False),
        ("/mnt/c/a.log", "linux", True),
        ("/mnt/cat/a.log", "linux", False),
        ("/mnt/my disk/a.log", "linux", False),
        ("/home/u/share/x/a.log", "linux", True),
        ("/data/a.log", "linux", True),  # the later mount hides the earlier one
        ("/a.log", "darwin", False),
        ("C:/a.log", "win32", True),
    ],
)
@posix
def test_which_files_need_the_lock_for_every_write(
    al, monkeypatch, path: str, platform: str, locked: bool
) -> None:
    monkeypatch.setattr(al, "open", lambda *a, **k: io.StringIO(MOUNTS), raising=False)
    monkeypatch.setattr(al.os.path, "realpath", lambda p: p)
    monkeypatch.setattr(al.sys, "platform", platform)
    assert al._needs_lock(path) is locked


@posix
def test_mounts_that_cannot_be_read_mean_the_lock(al, monkeypatch) -> None:
    def refuse(*_: object, **__: object) -> None:
        raise PermissionError

    monkeypatch.setattr(al, "open", refuse, raising=False)
    monkeypatch.setattr(al.sys, "platform", "linux")
    assert al._needs_lock("/a.log") is True


WRITER = """
import logging, sys, threading, applog
who, path, locked = sys.argv[1], sys.argv[3], sys.argv[5] == "1"
count, size = int(sys.argv[2]), int(sys.argv[4])
applog.setup("demo", "1", file=path, stderr=False, max_bytes=size, keep=400, lock_writes=locked)
log = logging.getLogger("w")
def go(part):
    for i in range(count // 2):
        log.info("n", extra={"who": who, "part": part, "i": i, "pad": "p" * (i * 37 % 900)})
threads = [threading.Thread(target=go, args=(p,)) for p in range(2)]
[t.start() for t in threads]; [t.join() for t in threads]
"""


def write_at_once(folder: Path, processes: int, count: int, size: int, locked: bool) -> int:
    """PROCESSES programs write COUNT lines each to one file; asserts that no line is lost, split
    or written twice, and returns how many files the rotation made."""
    path = folder / "many.log"
    args = [str(count), str(path), str(size), "1" if locked else "0"]
    running = [
        subprocess.Popen([PY, "-c", WRITER, str(n), *args], env=child_env(), stderr=subprocess.PIPE)
        for n in range(processes)
    ]
    for one in running:
        _, err = one.communicate(timeout=300)
        assert (one.returncode, err) == (0, b"")
    files = [p for p in folder.iterdir() if p.name.startswith("many.log")]
    rows = [r for p in files for r in read(p)]
    seen = Counter((r["who"], r["part"], r["i"]) for r in rows if r["event"] is None)
    wanted = {(str(n), p, i) for n in range(processes) for p in range(2) for i in range(count // 2)}
    assert set(seen) == wanted and set(seen.values()) == {1}
    assert Counter(r["event"] for r in rows if r["event"]) == {
        "process.start": processes, "process.stop": processes,
    }  # fmt: skip
    return len(files)


@pytest.mark.parametrize("locked", [False, True])
def test_processes_that_write_and_rotate_at_once_lose_and_split_no_line(
    tmp_path: Path, locked: bool
) -> None:
    if os.name == "nt" and not locked:
        pytest.skip("Windows always locks")
    count = int(os.environ.get("APPLOG_STRESS_LINES", "400"))
    assert write_at_once(tmp_path, 8, count, 60_000, locked) > 10


# --- where it goes, and the file as shipped ---------------------------------------------------


@pytest.mark.parametrize(
    ("platform", "env", "expected"),
    [
        ("linux", {"XDG_STATE_HOME": "/s"}, "/s/app/log"),
        ("linux", {"XDG_STATE_HOME": "rel"}, "/h/.local/state/app/log"),
        ("darwin", {}, "/h/Library/Logs/app"),
        ("win32", {"LOCALAPPDATA": "/l"}, "/l/app/Logs"),
        ("win32", {}, "/h/AppData/Local/app/Logs"),
    ],
)
def test_log_dir(al, monkeypatch, platform: str, env: dict, expected: str) -> None:
    for name in ("XDG_STATE_HOME", "LOCALAPPDATA"):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(al.sys, "platform", platform)
    monkeypatch.setattr(al.os.path, "expanduser", lambda _: "/h")
    monkeypatch.setattr(al.os.path, "isabs", lambda p: p.startswith("/"))
    assert al.log_dir("app").replace("\\", "/") == expected


def test_it_imports_only_the_standard_library() -> None:
    tree = ast.parse((SHARED / "applog.py").read_text(encoding="utf-8"))
    names = {
        (node.module or "" if isinstance(node, ast.ImportFrom) else alias.name).split(".")[0]
        for node in ast.walk(tree)
        if isinstance(node, (ast.Import, ast.ImportFrom))
        for alias in node.names
    }
    assert names <= sys.stdlib_module_names


def test_the_shipped_file_passes_the_lint_and_format_its_header_switches_off() -> None:
    """`ruff: noqa` and `fmt: off` keep another repo's rules off the copy, so techne's run here."""
    ruff = [sys.executable, "-m", "ruff"]
    if subprocess.run([*ruff, "--version"], capture_output=True, check=False).returncode:
        pytest.skip("no ruff here")
    how = ["--isolated", "--target-version", "py39", "--line-length", "100"]
    source = (SHARED / "applog.py").read_text(encoding="utf-8")
    assert "\n# ruff: noqa\n# fmt: off\n" in source
    source = source.replace("\n# ruff: noqa\n# fmt: off\n", "\n")
    for command in (
        ["check", "--select", "E,F,I,UP,B,RUF,G,LOG", *how, "-"],
        ["format", "--diff", *how, "-"],
    ):
        done = subprocess.run(
            [*ruff, *command], input=source, capture_output=True, text=True, check=False
        )
        assert done.returncode == 0, done.stdout
