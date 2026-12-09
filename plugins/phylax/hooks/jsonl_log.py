"""Append one JSON line to a local log under a size cap, shared by the phylax hooks' logs.

Runs on the system python3, so it stays compatible with 3.9 (macOS's).
"""

from __future__ import annotations

import json
import os
import re
import time

LOG_MAX = 256 * 1024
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


def append(path: str, row: dict, max_bytes: int = LOG_MAX) -> None:
    """Append ROW with a `ts` field (UTC) and the trace context to PATH (mode 0600). A file
    past MAX_BYTES first moves to PATH with `.1` before its suffix. A log that cannot be
    written is skipped silently."""
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        try:
            if os.stat(path).st_size > max_bytes:
                os.replace(path, os.path.splitext(path)[0] + ".jsonl.1")
        except FileNotFoundError:
            pass  # no log yet, or another agent rotated it first
        line = json.dumps({"ts": utc_now(), **trace_fields(), **row})
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            os.write(fd, (line + "\n").encode())  # one write: concurrent appends never interleave
        finally:
            os.close(fd)
    except OSError:
        pass
