"""Tests for the shared logger, applog.py, and the sample lines every language is held to.

It runs without conftest.py too, so CI can run this one file on Windows and macOS. A program under
test is a child process on TECHNE_GUARD_PYTHON (`make test-hooks-oldest` sets it to 3.9), since the
hooks, the exit line and the rotation between processes only exist in a real one.
"""

from __future__ import annotations

import argparse
import ast
import collections
import contextlib
import dataclasses
import datetime
import email.message
import enum
import errno
import importlib.util
import io
import json
import logging
import os
import random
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
from growth import grows_linearly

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
        kind = type(failure["type"], (Exception,), {"__module__": "builtins"})
        record.exc_info = (kind, kind(failure["message"]), None)
        monkeypatch.setattr(al.traceback, "format_exception", lambda *a: [failure["stacktrace"]])
    data = al._json(al._entry(record, log))
    assert data.count(b"\n") == 1 and data.endswith(b"\n") and b"\r" not in data
    line = json.loads(data)
    assert line == expected
    assert list(line)[: len(SCHEMA["required"])] == SCHEMA["required"]


# Every kind at its real length, in two pieces, so that no scanner reads a token in this file.
TOKENS = {
    "sk-ant-": "api03-" + "EXAMPLE_" * 11 + "EXAMPLEAA",
    "ghp_": "EXAMPLE1" * 4 + "abcd",
    "gho_": "EXAMPLE1" * 4 + "abcd",
    "ghu_": "EXAMPLE1" * 4 + "abcd",
    "ghr_": "EXAMPLE1" * 4 + "abcd",
    "ghs_": "12345_eyJEXAMPLE1" + ".eyJEXAMPLE2EXAMPLE3.EXAMPLE_4-EXAMPLE5",
    "github_pat_": "EXAMPLE1EXAMPLE1EXAMPL_" + "EXAMPLE2" * 7 + "abc",
    "xoxb-": "111-222-" + "EXAMPLE1" * 3,
    "xoxp-": "111-222-333-" + "EXAMPLE1" * 4,
    "xoxe.xoxp-": "1-" + "EXAMPLE1" * 20,
    "xoxe.xapp-": "1-" + "EXAMPLE1" * 20,
    "xoxd-": "EXAMPLE1%2B" + "EXAMPLE2" * 6 + "%3D",
    "xapp-": "1-A111-222-" + "EXAMPLE1" * 8,
    "xwfp-": "111-222-" + "EXAMPLE1" * 4,
    "AKIA": "IOSFODNN7EXAMPLE",
    "ASIA": "IOSFODNN7EXAMPLE",
}
TOKEN = "ghp_" + TOKENS["ghp_"]


def test_a_token_never_reaches_stderr_or_the_goodbye_line(tmp_path) -> None:
    done, rows = program(
        tmp_path,
        f"log.warning('refused {TOKEN}')\n"
        f"log.warning('{'x' * 180} {TOKEN}')\n"
        f"log.info('m', extra={{'data': b'at {TOKEN}'}})\n"
        f"raise ValueError('{TOKEN}')\n",
    )
    shown = done.stderr.partition("Traceback")[0]  # Python prints an uncaught error by itself
    assert shown.count("[masked]") == 3 and "EXAMPLE" not in shown
    assert "EXAMPLE" not in json.dumps(rows) and rows[-1]["warnings"] == 2
    assert {w["what"] for w in rows[-1]["warned_about"]} == {
        "refused [masked]",
        "x" * 180 + " [masked]",
        "exception",
    }


@pytest.mark.parametrize("kind", TOKENS)
def test_each_kind_of_token_is_known_by_itself(al, kind) -> None:
    assert al._no_tokens(f"at {kind}{TOKENS[kind]} end") == "at [masked] end"


@pytest.mark.parametrize("wrap", [str, str.encode, lambda t: f'{{"a": "{t}"}}'])
@pytest.mark.parametrize("kind", TOKENS)
def test_a_cut_through_a_token_leaves_none_of_it(al, kind, wrap) -> None:
    token = kind + TOKENS[kind]
    log = al.Log("demo", "1.0", None)
    for room in range(1, len(token) + 12, 3):  # characters between the token's start and the cut
        record = logging.LogRecord("demo", 20, "", 0, "m", None, None)
        record.said = wrap("x " * 1000 + "y" * (al.MAX_TEXT - 2000 - room) + f" {token}" + " z" * 9)
        line = al._json(al._entry(record, log)).decode()
        assert "EXA" not in line and line.count("[cut, ") == 1, room


@pytest.mark.parametrize("kind", TOKENS)
def test_a_traceback_cut_through_a_token_leaves_none_of_it(al, kind) -> None:
    record = logging.LogRecord("demo", 40, "", 0, "m", None, None)
    for left in range(1, 60, 7):  # characters of the token after the cut
        record.exc_text = f"{'x ' * 200}{kind}{TOKENS[kind]}\n" + "y" * (al.MAX_STACK - left)
        stack = al._entry(record, al.Log("demo", "1.0", None))["exception.stacktrace"]
        assert "EXA" not in stack and "MPLE" not in stack, left
        assert len(stack.partition("characters]")[2]) == al.MAX_STACK


def test_the_oversized_lines_second_cut_leaves_no_end_of_a_token(al) -> None:
    record = logging.LogRecord("demo", 40, "", 0, "\U0001f642" * 5000, None, None)
    vars(record)["exception.message"] = "\U0001f642" * 5000
    vars(record)["exception.stacktrace"] = f"{chr(0x1F642) * 2500}\n{TOKEN}\n" + chr(0x1F642) * 980
    line = al._json(al._entry(record, al.Log("demo", "1.0", None))).decode()
    assert "cut to 1000 characters" in line
    assert "EXA" not in line and "MPLE" not in line and "abcd" not in line


def test_a_cut_masks_from_the_first_start_and_an_uncut_text_keeps_its_end(al) -> None:
    assert al._head("a xoxe.xoxp-1-AB", 99) == "a [masked]"
    assert al._searched('{"a": "see ghp_"}') == '{"a": "see ghp_"}'
    assert al._searched('{"a": ghp_') == '{"a": ghp_'


def test_a_hostile_text_costs_no_more_than_its_length(al) -> None:
    """Each start of a token in a long run of them must not read the run again."""

    def at(n: int, read):
        text = ("gh" + "p_") * n + " "  # the space: from no start is the rest all token
        return lambda: read(text)

    # Each alone: _head can mask the run, and _no_tokens would then have nothing to read.
    for read in (al._no_tokens, lambda text: al._head(text, len(text))):
        assert grows_linearly(at(4000, read), at(1000, read), fast=0)


def test_the_schema_refuses_a_wrong_line() -> None:
    good = SAMPLES[0]["line"]
    for change in (
        {"ts": "2025-10-28T12:00:00Z"},
        {"level": "WARNING"},
        {"event": ""},
        {"trace_id": "0" * 32},
        {"span_id": "b7ad6b7169203331"},  # a span without its trace
        {"outcome": "ok", "duration_ms": 1},
        {"duration_ms": "12"},
    ):
        assert not VALID.is_valid({**good, **change}), change
    for key in SCHEMA["required"]:
        assert not VALID.is_valid({k: v for k, v in good.items() if k != key}), key


def test_the_schema_states_the_limits_the_logger_uses(al) -> None:
    limits = {k: v for k, v in SCHEMA["x-limits"].items() if k != "description"}
    assert limits == {
        "text": al.MAX_TEXT,
        "stacktrace": al.MAX_STACK,
        "items": al.MAX_ITEMS,
        "depth": al.MAX_DEPTH,
        "line": al.MAX_LINE,
    }
    masked = SCHEMA["x-masked"]
    assert masked["text"] == al.MASK
    assert set(masked["words"]) == al._SECRET and set(masked["plurals"]) == al._SECRETS
    assert tuple(masked["endings"]) == tuple(sorted(al._ENDINGS))
    assert {tuple(p.split()) for p in masked["pairs"]} == al._SECRET_PAIRS
    assert set(masked["describing"]) == al._DESCRIBES
    tokens = SCHEMA["x-tokens"]
    assert ("|".join(tokens["forms"]), tokens["start"]) == (
        al._TOKEN.pattern,
        al._TOKEN_START.pattern,
    )
    assert re.sub(f"[{tokens['characters']}]", "", al._IN_TOKEN) == ""
    assert len(set(al._IN_TOKEN)) == 26 + 26 + 10 + 4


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
        ({b"Accept": "x"}, {"Accept": "x"}),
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


def test_a_number_of_a_numeric_library_stays_a_number(al) -> None:
    def scalar(self: object) -> float:
        return 0.5

    single = type("float32", (), {"__module__": "numpy", "ndim": 0, "item": scalar})()
    assert al._clean(single) == 0.5


def test_anything_that_holds_a_row_of_values_is_a_list(al) -> None:
    held = {"a": 1}
    for value in (collections.deque([1]), {1}, held.values(), (1,)):
        assert al._clean(value) == [1]
    assert al._clean(held.keys()) == ["a"] and al._clean(held.items()) == [["a", 1]]


def test_what_is_left_out_is_said(al) -> None:
    assert al._masked(dict.fromkeys(range(150), 1), True, 0)["[cut]"] == "100 of 150 items"
    assert al._masked({"a": 1}, True, al.MAX_DEPTH) == "[too deep]"
    many = Headers(*((f"k{n}", "v") for n in range(150)))
    assert al._clean(many)["[cut]"] == "100 of more items"
    assert al._clean(set(range(50, 0, -1))) == sorted(range(1, 51), key=str)


def test_a_traceback_that_cannot_be_read_still_names_the_error(al, monkeypatch) -> None:
    monkeypatch.setattr(al.traceback, "format_exception", lambda *a: 1 / 0)
    record = logging.makeLogRecord({"exc_info": (ValueError, ValueError("x"), None)})
    record.stack_info = "Stack (most recent call last)"
    found = al._exception(record)
    assert (
        found["exception.message"] == "x" and "ZeroDivisionError" in found["exception.stacktrace"]
    )
    assert found["code.stacktrace"] == record.stack_info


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
    "bearer jwt passphrase credentials connection_string token_url webhook_secret PGPASSWORD "
    "dbpassword authtoken smtp_pass passcode creds signing_key encryption_key auth_header "
    "key_file_password env_token GITHUB_ENV_TOKEN per_user_token client_name_secret"
).split()
PLURALS = "tokens api_keys secrets passwords cookies".split()
PLAIN = (
    "token_count tokens_total password_set tests_pass pass token_index secret_name key "
    "keyboard api key_id monkey token_type cookie_path credentials_file max_tokens_limit "
    "author secretary session_id"
).split()


@pytest.mark.parametrize("name", SECRETS)
def test_a_secret_looking_name_is_masked_at_any_depth(al, name: str) -> None:
    for value in ("s3cr3t", 1234, ["s3cr3t"], {"a": "s3cr3t"}, b"s3cr3t"):
        for shown in (al._named(name, value, 0), al._clean({"in": [{name: value}]})):
            assert "s3cr3t" not in json.dumps(shown) and "1234" not in json.dumps(shown)
            assert al.MASK in json.dumps(shown)
    assert al._named(name, None, 0) is None and al._named(name, "", 0) == ""


class Headers:
    """Quacks like email.message.Message: names and values, and no registered Mapping."""

    def __init__(self, *pairs: tuple[str, str]) -> None:
        self._all = pairs

    def keys(self) -> list[str]:
        return [k for k, _ in self._all]

    def items(self) -> list[tuple[str, str]]:
        return list(self._all)

    def __len__(self) -> int:
        return len(self._all)


BOTH_QUOTES = "a', s3cr3t\""


class Shown:
    def __init__(self, text: str) -> None:
        self.text = text

    def __str__(self) -> str:
        return self.text


@dataclasses.dataclass
class Login:
    user: str
    password: object


Pair = collections.namedtuple("Pair", "user token")
MAIL = email.message.Message()
MAIL["Authorization"] = "Bearer s3cr3t"


@pytest.mark.parametrize(
    "value",
    [
        types.MappingProxyType({"Authorization": "Bearer s3cr3t"}),
        collections.UserDict(password="s3cr3t"),
        MAIL,
        Headers(("X-API-Key", "s3cr3t")),
        {b"authorization": b"Bearer s3cr3t"},
        [("Authorization", "Bearer s3cr3t")],
        [[b"cookie", b"s3cr3t"]],
        Pair("ann", "s3cr3t"),
        Login("ann", "s3cr3t"),
        Login("ann", "it's \\ s3cr3t, really"),
        Login("ann", b"s3cr3t"),
        Login("ann", ["a", "s3cr3t"]),
        Login("ann", Login("x", "y, s3cr3t")),
        Login("ann", "x" * 5000 + "s3cr3t"),
        types.SimpleNamespace(api_key="s3cr3t", n=1),
        types.SimpleNamespace(db=Login("ann", "s3cr3t"), n=1),
        types.SimpleNamespace(url="u", headers={"Authorization": "Bearer s3cr3t"}),
        types.SimpleNamespace(files=["a.txt"], api_key="s3cr3t"),
        types.SimpleNamespace(size=(1, 2), password="s3cr3t"),
        types.SimpleNamespace(raw="password=s3cr3t"),
        types.SimpleNamespace(headers=[("Accept", "x"), ("Authorization", "Bearer s3cr3t")]),
        types.SimpleNamespace(headers=[(b"accept", b"x"), (b"authorization", b"Bearer s3cr3t")]),
        types.SimpleNamespace(headers=[["X-Api-Key", "s3cr3t"]], n=1),
        types.SimpleNamespace(conf={"smtp.api.key": "s3cr3t", "n": 1}),
        types.SimpleNamespace(conf={b"api key": b"s3cr3t"}),
        types.SimpleNamespace(raw='{"a": "it\'s", "token": "s3cr3t"}'),
        Shown("Cfg(password=a,s3cr3t)"),
        Shown("Cfg(password=None s3cr3t)"),
        Shown("Cfg(password=true s3cr3t=)"),
        types.SimpleNamespace(body=json.dumps([["Authorization", "Bearer s3cr3t"]], indent=2)),
        types.SimpleNamespace(body=json.dumps([["Authorization", "Bearer s3cr3t"]], indent="\t")),
        types.SimpleNamespace(body='{"password"\n: "s3cr3t"}'),
        types.SimpleNamespace(body='{"password"\t:\n"s3cr3t"}'),
        types.SimpleNamespace(raw="host: h\r\nauthorization: Bearer s3cr3t\r\n"),
        types.SimpleNamespace(raw="A=1\napi_key=s3cr3t"),
        types.SimpleNamespace(body=json.dumps({"h": json.dumps({"API key": "s3cr3t"})})),
        json.dumps({"password": "s3cr3t"}),
        json.dumps([["Authorization", "Bearer s3cr3t"]], indent=2),
        " \n" + json.dumps({"password": 'a", s3cr3t'}),
        json.dumps({"password": "s3cr3t"}).encode(),
        bytearray(json.dumps([{"api_key": "s3cr3t"}]).encode()),
        Shown("Cfg(password='a's3cr3t)"),
        Shown(json.dumps({"h": f"C(password={BOTH_QUOTES!r})"})),
        Shown("Cfg(tokens=12 s3cr3t==, n=1)"),
        types.SimpleNamespace(raw=str([(b"authorization", b'Digest u="a", response="s3cr3t"')])),
        types.SimpleNamespace(
            body=json.dumps({"Authorization": 'Digest u="a", response="s3cr3t"'})
        ),
        types.SimpleNamespace(body=json.dumps({"password": 'ab"s3cr3t'})),
        types.SimpleNamespace(body=json.dumps({"password": 'ab", s3cr3t'})),
        types.SimpleNamespace(body=json.dumps({"password": 'ab""s3cr3t'})),
        types.SimpleNamespace(raw=str([("Authorization", 'Digest user="a", response="s3cr3t"')])),
        types.SimpleNamespace(raw=str([("Authorization", "Digest user=a, response=s3cr3t's")])),
        types.SimpleNamespace(body=json.dumps({"h": json.dumps([["password", "a,s3cr3t"]])})),
        types.SimpleNamespace(body=json.dumps({"h": json.dumps({"password": "a\n,b=s3cr3t"})})),
        types.SimpleNamespace(body='{"h": "[[\\"Authorization\\", \\"s3cr3t\\"]]"}'),
        Shown("Cfg(smtp.api.key=s3cr3t)"),
        Shown("Cfg(password=a, s3cr3t, n=1)"),
        ("Authorization", "Bearer s3cr3t"),
        collections.deque([("token", "s3cr3t")]),
        {"password": "s3cr3t"}.items(),
        argparse.Namespace(token="a) s3cr3t"),
    ],
    ids=lambda v: type(v).__name__,
)
def test_a_secret_is_masked_in_every_shape_a_name_can_have(al, value: object) -> None:
    for shown in (al._clean(value), al._clean({"in": [value]})):
        assert "s3cr3t" not in json.dumps(shown) and al.MASK in json.dumps(shown)


def test_no_secret_shows_in_quoted_text_whatever_it_holds(al) -> None:
    """Secrets of awkward pieces, in the text of the usual holders, up to two strings deep."""
    pick = random.Random(7)
    pieces = ["a", '"', "'", ", ", ", x=", " ", "\\", "\n", "]", "==", ": ", "None", "12"]
    holders = (
        lambda row: "C(" + ", ".join(f"{k}={v!r}" for k, v in row) + ")",
        lambda row: " ".join(f"{k}={v!r}" for k, v in row),
        lambda row: str(dict(row)),
        str,
        lambda row: str([(k.encode(), str(v).encode()) for k, v in row]),
        lambda row: json.dumps(dict(row)),
        lambda row: json.dumps(row),
        lambda row: json.dumps(dict(row), indent=2),
        lambda row: json.dumps(row, indent="\t"),
    )
    around = (lambda t: str(types.SimpleNamespace(raw=t)), lambda t: json.dumps({"h": t}))
    for _ in range(4000):
        parts = pick.choices(pieces, k=pick.randint(0, 5))
        parts.insert(pick.randint(0, len(parts)), "s3cr3t")
        row = [("host", "h"), ("Authorization", "".join(parts)), ("tokens", 5), ("n", 1)]
        pick.shuffle(row)
        text = pick.choice(holders)(row)
        for _ in range(pick.randint(0, 2)):
            text = pick.choice(around)(text)
        assert "s3cr3t" not in al._clean(Shown(text)), text
        if text[0] in "{[":
            assert "s3cr3t" not in al._clean(text) + al._clean(text.encode()), text


def test_a_string_is_searched_only_when_it_opens_like_json(al) -> None:
    for whole in (
        "the secret: be kind",
        "password=x",
        " password=x",
        "",
        " ",
        'say {"password": "x"}',
    ):
        assert al._clean(whole) == whole and al._clean(whole.encode()) == whole
    body = json.dumps({"user": "ann", "password": "x", "tokens": 5, "token": None, "n": [1]})
    shown = body.replace('"x"', al.MASK)
    assert al._clean(body) == al._clean(body.encode()) == shown
    assert al._clean({"in": [body]}) == {"in": [shown]}
    long = '{"token": "x", "a": "' + "b" * 5000
    kept = long[: al.MAX_TEXT].replace('"x"', al.MASK)
    assert al._clean(long) == f"{kept}[cut, 4096 of {len(long)} characters]"
    assert al._clean(long.encode()) == f"{kept}[cut, 4096 of {len(long)} bytes]"
    assert al._clean('["\ud800"') == '["\\ud800"'  # still valid text


ERROR = {"error": "invalid_token", "error_description": "Invalid access token: expired"}


@pytest.mark.parametrize(
    "text",
    [
        json.dumps({**ERROR, "code": 401, "request_id": "r-9"}),
        "[ERROR] invalid token: unexpected end of input at line 3",
        "[main 1a2b] Fix token: handle expiry",
        json.dumps({"msg": "used tokens: 5", "code": 42, "file": "a.py"}),
        json.dumps({"h": json.dumps(ERROR), "n": 1}),
        json.dumps({"msg": "tokens: 5", "cmd": "run max_tokens=100", "code": 42}),
        "[2026-12-23 10:00:00] Fix token: handle expiry",
        json.dumps({"n": 1, "token": None}, indent=2).replace("\n", "\r\n"),
        json.dumps({"n": 1, "tokens": 5}, indent=2).replace("\n", "\r\n"),
        "{name}: password=x",
        "[C:\\temp] password=x",
    ],
)
def test_prose_beside_or_inside_json_stays_whole(al, text: str) -> None:
    assert al._clean(text) == al._clean(text.encode()) == text


@pytest.mark.parametrize(
    ("said", "shown"),
    [
        ("https://h/?access_token=s3cr3t&n=1", "https://h/?access_token=[masked]"),
        ("Authorization: Bearer s3cr3t", "Authorization: [masked]"),
        ('Host: h\r\ncookie: a="s3cr3t", b', "Host: h\r\ncookie: [masked]"),
        ("a:\n  api_key: s3cr3t", "a:\n  api_key: [masked]"),
        ("C(password='s3cr3t', n=1)", "C(password=[masked]"),
        ("{password: s3cr3t}", "{password: [masked]"),
        ("a\t api_key: s3cr3t", "a\t api_key: [masked]"),
        ("a\r api_key: s3cr3t", "a\r api_key: [masked]"),
    ],
)
def test_a_secret_inside_a_json_string_is_masked_to_that_strings_end(
    al, said: str, shown: str
) -> None:
    for depth in range(3):
        body, seen = said, shown
        for _ in range(depth):
            body, seen = json.dumps({"h": body}), json.dumps({"h": seen})
        text = json.dumps({"q": body, "status": 500})
        got = al._clean(text)
        assert "s3cr3t" not in got and got.endswith('", "status": 500}')
        assert depth or got == json.dumps({"q": seen, "status": 500})


def test_a_closing_quote_is_trusted_only_in_json(al) -> None:
    for text in (
        str({"h": 'password=a", s3cr3t'}),
        '[1] password=a"s3cr3t',
        '["a"] password=a"b, s3cr3t',
        '[1] password=a", s3cr3t',
        "[1]\npassword: s3cr3t",
        "[1]\rpassword: s3cr3t",
        str({"h": "password: s3cr3t"}),
        '["password=s3cr3t", ' + "[" * 1500 + "]" * 1500 + "]",
    ):
        assert "s3cr3t" not in al._clean(text), text


def test_a_body_is_known_by_what_follows_its_bracket(al) -> None:
    for start in ('{"a": 1, ', "[null, ", "[ -1, ", "[[], ", "{\r\n", '\ufeff{"a": 1, '):
        text = start + '"password": "s3cr3t"}'
        assert al._clean(text) == al._clean(text.encode()) == text.replace('"s3cr3t"', al.MASK)
    for name in ("aws:token", "svc/password"):  # a key's end is enough to know it by
        assert al._clean(json.dumps({name: "s3cr3t", "n": 1})) == f'{{"{name}": {al.MASK}, "n": 1}}'
    crlf = json.dumps({"a": {"password": "s3cr3t"}, "after": 1}, indent=2).replace("\n", "\r\n")
    assert al._clean(crlf) == crlf.replace('"s3cr3t"', al.MASK)


def test_bytes_that_grow_past_the_limit_say_they_were_cut(al) -> None:
    for start in (b"x", b'["'):
        got = al._clean(start + b"\xff" * 1100)
        assert got.endswith(f"[cut, 4096 of {len(start) + 4400} characters]")
        assert len(got) < 4200


def test_the_text_of_an_object_keeps_what_is_no_secret(al) -> None:
    for body in (json.dumps({"token": None, "tokens": 5, "n": 1}, indent=2), "a\nnote: b\nn: 1"):
        held = types.SimpleNamespace(body=body)
        assert al._clean(held) == str(held)
    nested = json.dumps({"h": json.dumps([["token", ""], ["n", "x"]], indent=2)})
    assert al._clean(nested) == nested
    pretty = types.SimpleNamespace(body=json.dumps({"token": "x", "n": 1}, indent=2))
    assert al._clean(pretty) == str(pretty).replace('"x"', al.MASK)
    pairs = types.SimpleNamespace(rows=[("tokens", 5), ("user", "ann"), ("token_count", 3)])
    assert al._clean(pairs) == str(pairs)
    assert al._clean(Shown("Cfg(password=a,b, n=1)")) == "Cfg(password=[masked], n=1)"
    assert al._clean(Shown("Cfg(token=ab) n=1")) == "Cfg(token=[masked]) n=1"
    for end in ("\\n", "\\r"):  # escaped, as a repr holds one: where the value ends is not certain
        shown = Shown(f"Raw('token=x{end}password: ab)hunter2', n=1)")
        assert al._clean(shown) == "Raw('token=[masked]"
    reply = types.SimpleNamespace(usage={"input_tokens": 512, "output_tokens": 4.5}, cost=0.02)
    assert al._clean(reply) == str(reply)
    unset = types.SimpleNamespace(env={"API_KEY": None, "TOKEN": "", "HOST": "h"}, port=80)
    assert al._clean(unset) == str(unset)
    assert al._clean(Shown('{"token": null, "secret": true}')) == '{"token": null, "secret": true}'
    for text in ("input_tokens=12 output_tokens=5 tier='x'", "host='h' password=None port=5432"):
        assert al._clean(Shown(text)) == text  # as pydantic prints a model
    assert al._clean(Shown("token: None\nhost: h")) == "token: None\nhost: h"
    assert al._clean(Shown("{'token': 1234, 'n': 1}")) == "{'token': [masked]"
    assert al._clean(Shown("tokens: 512x, n")) == "tokens: [masked]"
    assert al._clean(Login("ann", None)) == "Login(user='ann', password=None)"
    assert al._clean(Login("ann", "x")) == "Login(user='ann', password=[masked])"
    seen = types.SimpleNamespace(tokens=512, token_count=3, raw="a=b")
    assert al._clean(seen) == "namespace(tokens=512, token_count=3, raw='a=b')"
    assert al._clean(Pair("ann", "")) == {"user": "ann", "token": ""}
    assert al._clean(["password", "user"]) == ["password", "user"]  # names, not a pair
    assert al._clean([("size", 3), (1, 2)]) == [["size", 3], [1, 2]]
    mixed = types.SimpleNamespace(tokens="x", at=(1, 2), secret=None, n=3)
    assert al._clean(mixed) == "namespace(tokens=[masked], at=(1, 2), secret=None, n=3)"
    long = types.SimpleNamespace(a="b" * 5000)
    assert al._clean(long).endswith("[cut, 4096 of 5015 characters]")


@pytest.mark.serial
def test_a_long_text_is_read_in_linear_time(al) -> None:
    class Text:
        def __init__(self, text: str) -> None:
            self.text = text

        def __str__(self) -> str:
            return self.text

    began = time.monotonic()
    for text in (
        "a" * 10**6,
        "a=" * 10**6,
        "password='" * 10**5,
        "password=(" * 10**5,
        " " * 10**6,
        "password='" + "\\" * 10**6,
        "\\" * 10**6,
        "\\n" * 10**6,
        "a\\n" * 10**6,
        "[\\n" * 10**6,
        "'" + "a " * 10**6,
    ):
        al._clean(Text(text))
    assert time.monotonic() - began < 1


@pytest.mark.serial
@pytest.mark.parametrize(
    "text",
    [
        "password='" + "\\" * 4086,
        'token="' + "\\" * 4089,
        "\\n" * 2048,
        "a=\\n" * 1024,
        "a:" + "\\n " * 1364,
    ],
)
def test_an_event_with_a_hundred_awkward_objects_is_quick(al, tmp_path: Path, text: str) -> None:
    """Each was slow with the square of its length: 0.05 s for one, 18 s for the event."""
    al.setup("demo", "1", file=tmp_path / "q.log", stderr=False)
    began = time.process_time()
    al.event(logging.getLogger("demo"), "INFO", "x", many=[Shown(text) for _ in range(100)])
    assert time.process_time() - began < 1
    assert len(read(tmp_path / "q.log")) == 2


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


def test_an_oversized_line_keeps_the_error(al, tmp_path: Path) -> None:
    path = tmp_path / "o.log"
    al.setup("demo", "1", file=path, stderr=False)
    log = logging.getLogger("demo")
    for fill in ("y", "\U0001f600"):
        try:
            raise ValueError("the cause")
        except ValueError:
            log.exception(fill * 4096, extra={"big": [fill * 4000] * 90, "trace_note": 1})
        row = read(path)[-1]
        assert path.read_bytes().splitlines()[-1].__len__() < al.MAX_LINE
        assert (row["exception.type"], row["exception.message"]) == ("ValueError", "the cause")
        assert row["exception.stacktrace"].endswith("ValueError: the cause\n")
        assert "big" not in row and "bytes, over 131072" in row["log_error"]
    huge = "\U0001f600" * 5000
    try:
        raise ValueError(huge)
    except ValueError:
        log.exception(huge)
    row = read(path)[-1]
    assert row["message"] == huge[:1000] + "[cut, 1000 of 4126 characters]"
    assert row["exception.stacktrace"].startswith("[cut, last 1000 of ")
    assert "texts cut to 1000" in row["log_error"]


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("outcome", "allow"),
        ("outcome", ["success"]),
        ("duration_ms", "3s"),
        ("duration_ms", True),
        ("duration_ms", -1),
        ("duration_ms", float("nan")),
        ("span_id", "b7ad6b7169203331"),
        ("trace_id", "xyz"),
        ("exception.type", ""),
        ("exception.message", 3),
        ("exception.stacktrace", None),
    ],
)
def test_a_value_of_the_wrong_type_never_takes_a_reserved_name(
    al, tmp_path: Path, name: str, value: object
) -> None:
    path = tmp_path / "r.log"
    al.setup("demo", "1", file=path, stderr=False)
    al.event(logging.getLogger("demo"), logging.INFO, "a.b", **{name: value})
    row = read(path)[-1]  # valid against the schema
    assert name not in row and f"field.{name}" in row


def test_what_a_queue_leaves_of_an_exception_is_kept(al) -> None:
    record = logging.makeLogRecord({"exc_text": "Traceback\nValueError: x"})
    assert al._exception(record) == {"exception.stacktrace": "Traceback\nValueError: x"}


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
    done, rows = program(
        tmp_path, "log.info('working')\nimport signal\nos.kill(os.getpid(), signal.SIGKILL)"
    )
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
        "for i in range(3): log.warning('token expired for %d', i)\n"
        "log.error('x', extra={'event': 'a.b'})\nlog.info('no')"
    )
    _, rows = program(tmp_path, body, "level=logging.WARNING")
    assert [r["event"] for r in rows] == ["process.start", None, None, None, "a.b", "process.stop"]
    assert rows[-1]["warned_about"] == [
        {"what": "token expired for %d", "count": 3},
        {"what": "a.b", "count": 1},
    ]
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
@pytest.mark.serial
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


@pytest.mark.parametrize("target", ["/dev/full", "gone"])
def test_a_stderr_that_cannot_be_written_leaves_the_exit_code_alone(
    tmp_path: Path, target: str
) -> None:
    if target == "/dev/full" and not os.path.exists(target):
        pytest.skip("no /dev/full")
    source = (
        "import sys, logging, applog\n"
        "sys.stdin.read()\n"
        f"applog.setup('demo', '1', file={str(tmp_path / 'c.log')!r})\n"
        "logging.getLogger('demo').info('x')\n"
    )
    for code in ("", "sys.exit(3)"):
        if target == "gone":
            read_end, write_end = os.pipe()
        else:
            read_end, write_end = os.open(os.devnull, os.O_RDONLY), os.open(target, os.O_WRONLY)
        running = subprocess.Popen(
            [PY, "-c", source + code], stdin=subprocess.PIPE, stderr=write_end, env=child_env()
        )
        os.close(write_end)
        os.close(read_end)
        running.communicate(b"", timeout=60)
        assert running.returncode == (3 if code else 0)
    assert len(lines_of(read(tmp_path / "c.log"))) == 2


def test_a_redirect_in_a_narrower_encoding_loses_nothing(al, tmp_path: Path) -> None:
    out = tmp_path / "err.txt"
    al.setup("demo", "1", file=False)
    with out.open("w", encoding="cp1252") as f, contextlib.redirect_stderr(f):
        print("the program's own text", file=sys.stderr)
        logging.getLogger("demo").info("done \u2713")
    text = out.read_text(encoding="cp1252")
    assert text.startswith("the program's own text\n") and "demo: done \\u2713" in text


def test_an_empty_service_or_version_still_fits_the_schema(al, tmp_path: Path) -> None:
    al.setup("", "", file=tmp_path / "e.log", stderr=False)
    assert read(tmp_path / "e.log")[0]["version"] == "unknown"


def test_a_program_that_logs_to_a_broken_stderr_can_still_use_it_later(al, tmp_path, capfd) -> None:
    class Once(io.TextIOWrapper):
        broken = True

        def flush(self) -> None:
            if self.broken:
                raise OSError(errno.ENOSPC, "full")
            super().flush()

    al.setup("demo", "1", file=False)
    kept, sys.stderr = sys.stderr, Once(open(os.dup(2), "wb"), "utf-8")
    try:
        logging.getLogger("demo").info("lost")
        sys.stderr.broken = False
        sys.stderr.write("still here")
        sys.stderr.flush()
    finally:
        sys.stderr.close()
        sys.stderr = kept
    assert "still here" in capfd.readouterr().err


@pytest.mark.parametrize(
    ("asked", "level", "bad"),
    [
        ({"level": "debug"}, logging.DEBUG, []),
        ({"level": "WARN"}, logging.WARNING, []),
        ({"level": "loud"}, logging.INFO, ["loud"]),
        ({"level": None}, logging.INFO, [None]),
        ({"stderr": "error"}, logging.INFO, []),
        ({"stderr": None}, logging.INFO, [None]),
    ],
)
def test_a_level_may_be_a_name_and_a_wrong_one_is_said(
    al, tmp_path: Path, asked: dict, level: int, bad: list
) -> None:
    path = tmp_path / "l.log"
    al.setup("demo", "1", file=path, **{"stderr": False, **asked})
    assert logging.getLogger().level == level
    assert [r["value"] for r in read(path) if r["event"] == "log.bad_level"] == bad


@pytest.mark.parametrize("asked", [{"file": 3.5}, {"max_bytes": "big"}, {"file": "a\0b"}])
def test_a_setup_that_cannot_work_is_said_and_the_program_goes_on(al, capsys, asked: dict) -> None:
    log = al.setup("demo", "1", **asked)
    assert al.setup("demo", "1", **asked) is log
    logging.getLogger("demo").warning("still here")
    err = capsys.readouterr().err
    assert "still here" in err and ("no log file" in err or "not written" in err)


def test_a_setup_that_breaks_half_way_is_said(al, monkeypatch, capsys) -> None:
    monkeypatch.setattr(al.Log, "_watch", lambda self: 1 / 0)
    log = al.setup("demo", "1", file=False)
    assert "not set up in full: ZeroDivisionError" in capsys.readouterr().err
    logging.getLogger("demo").warning("still here")
    assert "still here" in capsys.readouterr().err and al.setup("demo", "1", file=False) is log


@posix
def test_setup_in_a_deleted_folder_does_not_stop_the_program(tmp_path: Path) -> None:
    source = (
        "import os, tempfile, applog, logging\n"
        "os.chdir(tempfile.mkdtemp()); os.rmdir(os.getcwd())\n"
        "applog.setup('demo', '1', file='x.log')\n"
        "logging.getLogger('demo').info('on'); print('done')\n"
    )
    done = subprocess.run(
        [PY, "-c", source], capture_output=True, text=True, env=child_env(), check=False
    )
    assert (done.returncode, done.stdout) == (0, "done\n") and "no log file" in done.stderr


def test_no_home_folder_makes_no_folder_named_tilde(al, tmp_path, monkeypatch, capsys) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(al.os.path, "expanduser", lambda p: p)
    al.setup("demo", "1")
    assert "no home folder" in capsys.readouterr().err and list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("locked", [False, True])
def test_a_line_logged_while_a_line_is_written_waits_its_turn(
    al, tmp_path: Path, monkeypatch, locked: bool
) -> None:
    """What a signal handler does, at each step of a write that a signal can come after."""
    if os.name == "nt" and not locked:
        pytest.skip("Windows always locks")
    path = tmp_path / "sig.log"
    log = al.setup("demo", "1", file=path, stderr=False, lock_writes=locked, max_bytes=900, keep=90)
    name = logging.getLogger("demo")
    fired = []

    def after(owner: object, step: str) -> None:
        real = getattr(owner, step)

        def run(*args: object, **more: object) -> object:
            result = real(*args, **more)
            if not fired:
                fired.append(step)
                name.warning("from the handler at %s", step)
            return result

        monkeypatch.setattr(owner, step, run)

    steps = [(al.os, "open"), (al.os, "write"), (al.os, "replace"), (log._file, "_lock")]
    for owner, step in steps:
        after(owner, step)
        for n in range(12):
            name.info("line %d at %s", n, step)
        assert fired == [step]
        fired.clear()
        monkeypatch.undo()
    rows = [r for p in tmp_path.glob("sig.log*") for r in read(p)]
    said = collections.Counter(r["message"] for r in rows if r["event"] is None)
    assert len(said) == 13 * len(steps) and set(said.values()) == {1} and log.lost == 0


def test_a_line_that_waited_behind_a_failed_one_is_still_written(al, tmp_path, monkeypatch) -> None:
    path = tmp_path / "f.log"
    log = al.setup("demo", "1", file=path, stderr=False)
    real, name = log._file._put, logging.getLogger("demo")

    def fail_once(data: bytes) -> None:
        monkeypatch.setattr(log._file, "_put", real)
        name.info("behind it")  # as a signal handler would
        raise OSError(errno.EIO, "disk")

    monkeypatch.setattr(log._file, "_put", fail_once)
    name.info("lost")
    assert [r["message"] for r in read(path)] == ["started", "behind it"] and log.lost == 1


@posix
def test_a_descriptor_the_program_closed_and_reused_is_not_written_to(al, tmp_path: Path) -> None:
    path, own = tmp_path / "d.log", tmp_path / "data.db"
    log = al.setup("demo", "1", file=path, stderr=False, lock_writes=False)
    number = log._file._fd
    os.close(number)
    mine = os.open(own, os.O_WRONLY | os.O_CREAT)
    assert mine == number
    logging.getLogger("demo").info("x")
    os.write(mine, b"data")  # still open: the logger did not close it either
    os.close(mine)
    assert own.read_bytes() == b"data" and read(path)[-1]["message"] == "x"


@posix
def test_the_log_never_takes_the_number_of_a_closed_stderr(tmp_path: Path) -> None:
    source = (
        "import os; os.close(2)\n"
        f"import applog, logging; applog.setup('demo', '1', file={str(tmp_path / 'n.log')!r}, "
        "lock_writes=False, run_id='r1')\n"  # os.urandom may hold a descriptor of its own
        "logging.getLogger('demo').info('x')\n"
        "try: os.write(2, b'from a C library')\nexcept OSError: pass\n"
    )
    assert subprocess.run([PY, "-c", source], env=child_env(), check=False).returncode == 0
    assert [r["message"] for r in read(tmp_path / "n.log")] == ["started", "x", "stopped"]


@posix
def test_a_linked_log_rotates_in_the_folder_it_is_in(al, tmp_path: Path) -> None:
    (tmp_path / "real").mkdir()
    (tmp_path / "l.log").symlink_to(tmp_path / "real" / "l.log")
    al.setup("demo", "1", file=tmp_path / "l.log", stderr=False, max_bytes=300)
    for n in range(5):
        logging.getLogger("demo").info("line %d", n)
    assert (tmp_path / "l.log").is_symlink() and (tmp_path / "real" / "l.log.1").exists()
    assert sorted(p.name for p in tmp_path.iterdir()) == ["l.log", "real"]


def test_an_adapter_keeps_the_event_and_adds_its_own_fields(al, tmp_path: Path) -> None:
    al.setup("demo", "1", file=tmp_path / "a.log", stderr=False)

    class Prefixed(logging.LoggerAdapter):
        def process(self, msg, kwargs):
            return f"[job] {msg}", {**kwargs, "extra": self.extra}

    other = logging.StreamHandler(shown := io.StringIO())
    other.setFormatter(logging.Formatter("%(request_id)s %(message)s"))
    logger = logging.getLogger("demo.part")
    logger.addHandler(other)
    try:
        inner = Prefixed(logger, {"request_id": "r1", "rows": 1})
        log = logging.LoggerAdapter(inner, {"user": "ann", "name": "a"})
        with pytest.raises(TimeoutError), al.unit(log, "repos.sync", rows=3):
            raise TimeoutError("no answer")
        al.event(logging.LoggerAdapter(logger, None), "INFO", "bare")
    finally:
        logger.removeHandler(other)
    line, bare = read(tmp_path / "a.log")[1:]
    assert (line["event"], line["message"]) == ("repos.sync", "[job] repos.sync")
    assert (line["outcome"], line["exception.type"]) == ("failure", "TimeoutError")
    assert (line["request_id"], line["user"], line["name"], line["rows"]) == ("r1", "ann", "a", 3)
    assert bare["event"] == "bare"
    assert shown.getvalue().startswith("r1 [job] repos.sync\n")


WORKER = """
import logging, multiprocessing as mp, sys, applog
def start(): applog.setup("w", "1", file=sys.argv[1], stderr=False)
def work(own):
    if own: start()
    with applog.unit(logging.getLogger("w"), "part.done", part=7):
        raise ValueError("the worker's own error")
if __name__ == "__main__":
    how, own = sys.argv[2], sys.argv[3] == "own"
    if not own: start()
    p = mp.get_context(how).Process(target=work, args=(own,))
    p.start()
    p.join()
    print(p.exitcode)
"""


@pytest.mark.parametrize(
    ("how", "who"),
    [("spawn", "own")]
    + ([] if os.name == "nt" else [("fork", "own"), ("forkserver", "own"), ("fork", "parent")]),
)
def test_a_unit_tells_how_a_multiprocessing_worker_failed(
    tmp_path: Path, how: str, who: str
) -> None:
    """multiprocessing prints a worker's exception itself, so sys.excepthook never sees it."""
    script, path = tmp_path / "w.py", tmp_path / "w.log"
    script.write_text(WORKER)
    done = subprocess.run(
        [PY, str(script), str(path), how, who], capture_output=True, text=True, env=child_env()
    )
    assert done.stdout.split() == ["1"] and "the worker's own error" in done.stderr
    rows = read(path)
    assert [r["event"] for r in rows[:2]] == ["process.start", "part.done"]
    assert (rows[1]["outcome"], rows[1]["part"]) == ("failure", 7)
    assert rows[1]["exception.message"] == "the worker's own error"
    if who == "parent":
        assert rows[-1]["event"] == "process.stop" and rows[-1]["uncaught"] is False
    else:  # Python 3.14 runs a forked worker's exit handlers, older ones do not
        assert all("uncaught" not in r for r in rows)
        assert how != "spawn" or rows[-1]["event"] == "process.stop"


@posix
def test_a_forked_child_that_closed_every_descriptor_can_still_log(
    al, tmp_path: Path, monkeypatch
) -> None:
    path = tmp_path / "f.log"
    file = al.setup("demo", "1", file=path, stderr=False)._file
    pid = os.getpid()
    for reused in (False, True):
        file._lock(0)
        os.close(file._held)
        own = os.open(os.devnull, os.O_RDONLY) if reused else None  # given the same number
        assert own in (None, file._held)
        file._pid = pid
        monkeypatch.setattr(al.os, "getpid", lambda: pid + 1)
        logging.getLogger("demo").info("from the child")
        if own is not None:
            os.close(own)  # raises when the logger closed the program's file
    assert len(read(path)) == 3


def test_a_run_id_that_is_true_is_no_id(al, tmp_path: Path) -> None:
    log = al.setup("demo", "1", file=tmp_path / "r.log", stderr=False)
    al.event(logging.getLogger("demo"), "INFO", "x", run_id=True)
    row = read(tmp_path / "r.log")[-1]
    assert (row["run_id"], row["field.run_id"]) == (log.run_id, True)


def test_an_event_named_by_a_str_enum_is_its_value(al, tmp_path: Path) -> None:
    al.setup("demo", "1", file=tmp_path / "n.log", stderr=False)
    log = logging.getLogger("demo")
    al.event(log, "INFO", Color.RED, run_id=Color.RED)
    with al.unit(log, Color.RED):
        pass
    log.info("m", extra={"event": Color.RED})
    rows = read(tmp_path / "n.log")[1:]
    assert [r["event"] for r in rows] == ["red"] * 3
    assert [r["message"] for r in rows] == ["red", "red", "m"] and rows[0]["run_id"] == "red"


def another(al, log):
    """The same file as a second process has it."""
    return al._File(log, log.path, log._file.max_bytes, 4, log._file.lock_writes)


def test_an_interrupt_never_leaves_the_lock_held(al, tmp_path: Path, monkeypatch) -> None:
    log = al.setup("demo", "1", file=tmp_path / "i.log", stderr=False, lock_writes=True)
    file, other = log._file, another(al, log)
    for step in ("_lock_file", "_lock", "_open", "_write"):
        real = getattr(file, step)

        def interrupted(*args: object, real=real) -> None:
            real(*args)
            raise KeyboardInterrupt

        monkeypatch.setattr(file, step, interrupted)
        with pytest.raises(KeyboardInterrupt):
            logging.getLogger("demo").info("x")
        monkeypatch.setattr(file, step, real)
        assert other._lock(0), step
        other._release()


@posix
def test_a_forked_child_starts_its_own_queue_and_leaves_the_parents_lock(
    al, tmp_path: Path, monkeypatch
) -> None:
    """As fork leaves it when another thread is writing, whose number the child may reuse."""
    path = tmp_path / "f.log"
    log = al.setup("demo", "1", file=path, stderr=False, lock_writes=False)
    file = log._file
    file._lock(0)
    parents = os.dup(file._held)
    file._writer = threading.get_ident()
    file._waiting.append(b"the parent writes this one\n")
    pid = os.getpid()
    monkeypatch.setattr(al.os, "getpid", lambda: pid + 1)
    logging.getLogger("demo").info("from the child")
    assert [r["message"] for r in read(path)] == ["started", "from the child"]
    with pytest.raises(al._Busy):
        another(al, log)._lock(0)
    os.close(parents)


@posix
@pytest.mark.parametrize("locked", [False, True])
def test_forks_beside_writing_threads_lose_and_repeat_nothing(tmp_path: Path, locked: bool) -> None:
    done, rows = program(
        tmp_path,
        "import time\n"
        "stop = False\n"
        "def busy(t):\n"
        "    n = 0\n"
        "    while not stop: log.info('p%d-%d', t, n); n += 1\n"
        "    print(n)\n"
        "ask = [threading.Thread(target=busy, args=(t,)) for t in range(3)]\n"
        "for t in ask: t.start()\n"
        "for c in range(40):\n"
        "    pid = os.fork()\n"
        "    if not pid:\n"
        "        t = threading.Thread(target=lambda: log.info('c%d', c)); t.start(); t.join()\n"
        "        log.info('d%d', c); os._exit(0)\n"
        "    os.waitpid(pid, 0)\n"
        "stop = True\n"
        "for t in ask: t.join()\n",
        setup=f"stderr=False, lock_writes={locked}, max_bytes=1 << 30",
    )
    assert done.returncode == 0, done.stderr
    said = collections.Counter(r["message"] for r in lines_of(rows))
    assert set(said.values()) == {1}
    assert len(said) == sum(map(int, done.stdout.split())) + 80


@posix
@pytest.mark.parametrize("ago", [6, -3600])  # a time to come: the clock was set back
def test_a_log_far_past_its_limit_says_so_once(al, tmp_path: Path, capsys, ago: int) -> None:
    log = al.setup("demo", "1", file=tmp_path / "g.log", stderr=False, max_bytes=200)
    holder = another(al, log)
    assert holder._lock(0)
    began = time.time() - ago
    os.utime(holder.lock_path, (began, began))
    for _ in range(100):
        if (tmp_path / "g.log").stat().st_size > 10 * 200:
            break
        logging.getLogger("demo").info("x")
    else:
        pytest.fail("a hundred lines did not fill the file")
    assert capsys.readouterr().err == ""  # each found it within ten times
    for _ in range(3):
        logging.getLogger("demo").info("x")
    holder._release()
    assert capsys.readouterr().err.count("past ten times its size limit") == 1 and log.lost == 0


@posix
def test_a_rotation_that_is_only_slow_is_no_complaint(
    al, tmp_path: Path, monkeypatch, capsys
) -> None:
    """The others write on while one renames, here past ten times the limit (techne#717)."""
    path = tmp_path / "g.log"
    log = al.setup("demo", "1", file=path, stderr=False, max_bytes=200, lock_writes=False)
    logging.getLogger("demo").info("full")
    rotating, shift, sizes = another(al, log), al._File._shift, []
    rotating._ready(1)  # it has the file open, as a process that wrote before
    long_ago = time.time() - 60
    os.utime(rotating.lock_path, (long_ago, long_ago))  # the rotation before this one

    def slowly(self) -> None:
        if self is rotating:
            for _ in range(30):
                logging.getLogger("demo").info("x")
            sizes.append(path.stat().st_size)
        shift(self)

    monkeypatch.setattr(al._File, "_shift", slowly)
    assert rotating._rotate() and sizes[0] > 10 * 200
    assert capsys.readouterr().err == "" and log.lost == 0
    assert (tmp_path / "g.log.1").stat().st_size == sizes[0]


@posix
def test_a_lock_file_that_is_gone_or_cannot_be_stamped_still_rotates(
    al, tmp_path: Path, monkeypatch, capsys
) -> None:
    path = tmp_path / "g.log"
    log = al.setup("demo", "1", file=path, stderr=False, max_bytes=200, lock_writes=False)

    def refuse(*_: object, **__: object) -> None:
        raise PermissionError

    monkeypatch.setattr(al.os, "utime", refuse)
    logging.getLogger("demo").info("x")
    logging.getLogger("demo").info("y")
    assert (tmp_path / "g.log.1").exists() and capsys.readouterr().err == ""
    os.unlink(log._file.lock_path)
    assert log._file._hung()


@posix
def test_only_a_held_lock_reads_as_one(al, tmp_path: Path, monkeypatch) -> None:
    """EALREADY is a BlockingIOError to Python too, and means nothing about our lock."""

    def refuse(*_: object) -> None:
        raise OSError(errno.EALREADY, "already")

    monkeypatch.setattr(al.fcntl, "flock", refuse)
    path = tmp_path / "e.log"
    log = al.setup("demo", "1", file=path, stderr=False, lock_writes=True)
    logging.getLogger("demo").info("kept")
    assert read(path)[-1]["message"] == "kept" and log.lost == 0


class Awkward:
    def __bool__(self) -> bool:
        raise RuntimeError("no truth in it")

    __eq__ = __hash__ = None  # type: ignore[assignment]


def test_nothing_a_caller_passes_raises_into_it(al, tmp_path: Path, monkeypatch) -> None:
    class Bad:
        def write(self, text: str) -> None:
            raise RuntimeError("no")

    al.setup("demo", "1", file=tmp_path / "n.log")
    monkeypatch.setattr(sys, "stderr", Bad())
    log = logging.getLogger("demo")
    log.warning("x", extra={"event": Awkward(), "run_id": Awkward(), "n": Awkward()})
    al.event(log, "info", "a.named_level")
    al.event(log, "nonsense", "a.wrong_level")
    al.event(log, logging.INFO, "a.bad_exc", exc_info="yes")
    al.event(object(), logging.INFO, "a.no_logger")  # type: ignore[arg-type]
    rows = {r["event"]: r["level"] for r in read(tmp_path / "n.log")}
    assert (rows["a.named_level"], rows["a.wrong_level"]) == ("INFO", "ERROR")


def test_two_threads_that_set_up_at_once_get_one_setup(al, tmp_path: Path, monkeypatch) -> None:
    class Slow(al.Log):
        def __init__(self, *args: object) -> None:
            time.sleep(0.05)
            super().__init__(*args)

    monkeypatch.setattr(al, "Log", Slow)
    got: list = []
    ask = [
        threading.Thread(target=lambda: got.append(al.setup("demo", "1", file=tmp_path / "t.log")))
        for _ in range(4)
    ]
    for t in ask:
        t.start()
    for t in ask:
        t.join()
    assert len({id(g) for g in got}) == 1 and len(read(tmp_path / "t.log")) == 1


def test_a_keyboard_interrupt_is_no_crash(tmp_path: Path) -> None:
    done, rows = program(tmp_path, "raise KeyboardInterrupt")
    assert [(r["event"], r["level"]) for r in lines_of(rows)] == [("process.interrupted", "WARN")]
    assert "KeyboardInterrupt" in done.stderr


def test_a_key_cannot_drive_the_terminal(al, tmp_path: Path, capsys) -> None:
    al.setup("demo", "1", file=False)
    logging.getLogger("demo").info("m", extra={"a\x1b[2J\nb": 1})
    assert capsys.readouterr().err.endswith("demo: m a\\x1b[2J\\nb=1\n")


def test_the_goodbye_counts_a_bounded_number_of_texts(al) -> None:
    tally = al._Tally()
    for n in range(1200):
        tally.handle(logging.makeLogRecord({"msg": f"m{n}", "levelno": logging.WARNING}))
    assert len(tally.about) == 1001 and tally.about["[other]"] == 200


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
    logging.getLogger("demo").info("two")
    assert "two" in path.read_text() and "two" not in (tmp_path / "t.log.1").read_text()


@pytest.mark.serial
def test_a_line_that_cannot_have_the_lock_is_counted_never_written_over(
    al, tmp_path: Path, monkeypatch, capsys
) -> None:
    path = tmp_path / "w.log"
    log = al.setup("demo", "1", file=path, stderr=False, lock_writes=True)
    monkeypatch.setattr(log._file, "_patience", 0.6)
    holder = another(al, log)
    assert holder._lock(0)
    began = time.monotonic()
    for _ in range(5):
        logging.getLogger("demo").info("no")
    assert 0.6 <= time.monotonic() - began < 2  # the first waits, the rest hardly
    assert len(read(path)) == 1 and log.lost == 5
    holder._release()
    logging.getLogger("demo").info("yes")
    assert read(path)[-1]["message"] == "yes" and log._file._patience == al.LOCK_WAIT
    assert capsys.readouterr().err.count("keeps the log's lock") == 1


@posix
def test_the_lock_is_given_back_though_a_forked_child_still_holds_a_copy(al, tmp_path) -> None:
    log = al.setup("demo", "1", file=tmp_path / "u.log", stderr=False)
    log._file._lock(0)
    childs = os.dup(log._file._held)
    log._file._release()
    assert another(al, log)._lock(0)
    os.close(childs)


@posix
def test_a_file_system_without_locks_still_takes_lines(al, tmp_path: Path, monkeypatch) -> None:
    def refuse(*_: object) -> None:
        raise OSError(errno.ENOLCK, "No locks available")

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
    or written twice, then that none of them complained, and returns how many files the rotation
    made. The lines come first, so a complaint fails with its answer: were they all there?"""
    path = folder / "many.log"
    args = [str(count), str(path), str(size), "1" if locked else "0"]
    running = [
        subprocess.Popen([PY, "-c", WRITER, str(n), *args], env=child_env(), stderr=subprocess.PIPE)
        for n in range(processes)
    ]
    said = [(one.communicate(timeout=300)[1].decode(), one.returncode) for one in running]
    files = [p for p in folder.iterdir() if p.name.startswith("many.log")]
    rows = [r for p in files for r in read(p)]
    seen = Counter((r["who"], r["part"], r["i"]) for r in rows if r["event"] is None)
    wanted = {(str(n), p, i) for n in range(processes) for p in range(2) for i in range(count // 2)}
    assert set(seen) == wanted and set(seen.values()) == {1}, said
    assert Counter(r["event"] for r in rows if r["event"]) == {
        "process.start": processes, "process.stop": processes,
    }, said  # fmt: skip
    assert said == [("", 0)] * processes, "every line is there, once and whole"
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
