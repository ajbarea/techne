"""Append one JSON line to a local log under a size cap, shared by the phylax hooks' logs.

The line has the keys of the shared log schema (the logging skill's log_schema.json). It is
written here, not by that skill's applog.py, because a hook logs one line in its life: applog
would add a start and a stop line to each, and import `logging` in a guard.

Runs on the system python3, so it stays compatible with 3.9 (macOS's).
"""

from __future__ import annotations

import json
import os
import re
import time

try:
    import fcntl
except ImportError:  # Windows: two processes may then rotate one full log
    fcntl = None  # type: ignore[assignment]

LOG_MAX = 1024 * 1024
# This process. As in applog, the first digit is a letter, so no reader takes it for a number.
RUN_ID = "abcdef"[os.urandom(1)[0] % 6] + os.urandom(6).hex()[1:]
# W3C trace context, as OpenTelemetry's environment carrier passes it to a child process.
TRACEPARENT = re.compile(r"00-([0-9a-f]{32})-([0-9a-f]{16})-[0-9a-f]{2}")


def trace_fields() -> dict:
    """The trace and span the session runs under (TRACEPARENT, set by whatever launched it),
    so a hook's line joins the unit of work that made the call. Empty without a valid one."""
    tp = os.environ.get("TRACEPARENT")
    if not tp:
        return {}
    m = TRACEPARENT.fullmatch(tp)
    if not m or m.group(1) == "0" * 32 or m.group(2) == "0" * 16:
        return {}
    return {"trace_id": m.group(1), "span_id": m.group(2)}


def utc_now() -> str:
    """UTC with milliseconds, as every other fleet log writes its `ts`."""
    now = time.time()
    ms = int(now * 1000) % 1000
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(now)) + f".{ms:03d}Z"


def version() -> str:
    """The folder Claude Code installed this plugin in, which it names by version."""
    name = os.path.basename(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return "checkout" if name == "phylax" else name


def rotate(path: str, max_bytes: int) -> None:
    """Move a full PATH aside once, however many processes found it full. Only the holder of
    its lock moves it, and only while PATH is still that full file: a second rename would put
    the new log over the one just kept. A process that finds the lock taken goes on. Where there
    is no lock to take (some network drives), PATH moves without one, so the cap still holds."""
    kept = os.path.splitext(path)[0] + ".jsonl.1"
    if fcntl is None:  # Windows renames no file that is open, by this process either
        os.replace(path, kept)
        return
    fd = os.open(path, os.O_WRONLY)  # NFS gives an exclusive lock only to a writer
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        except OSError:
            pass
        full, now = os.fstat(fd), os.stat(path)
        if os.path.samestat(full, now) and now.st_size > max_bytes:
            os.replace(path, kept)
    finally:
        os.close(fd)


def append(
    path: str,
    target: str,
    level: str,
    event: str,
    message: str,
    row: dict,
    max_bytes: int = LOG_MAX,
) -> None:
    """Append one line to PATH (mode 0600): the schema's keys, the trace context, then ROW. A
    file past MAX_BYTES first moves to PATH with `.1` after its suffix; if it cannot move, it
    grows. A log that cannot be written is skipped silently."""
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        try:
            if os.stat(path).st_size > max_bytes:
                rotate(path, max_bytes)
        except OSError:
            pass  # no log yet, or it cannot be moved
        head = {
            "ts": utc_now(),
            "level": level,
            "target": target,
            "event": event,
            "message": message,
            "service": "phylax",
            "version": version(),
            "run_id": RUN_ID,
        }
        line = json.dumps({**head, **trace_fields(), **row})
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            os.write(fd, (line + "\n").encode())  # one write: concurrent appends never interleave
        finally:
            os.close(fd)
    except OSError:
        pass
