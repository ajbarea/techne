"""schole's state files: versioned JSON, written private and atomically, one loader for all."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

from schole import config

VERSION = 1


class StateError(RuntimeError):
    """A state file exists but cannot be read as the state it should hold."""


def load(path: Path, field: str, valid: Callable[[object], bool], what: str) -> object | None:
    """The `field` of a version-1 state file; None when the file does not exist. StateError
    when it cannot be read or `valid` rejects it."""
    try:
        raw = path.read_text()
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError) as exc:
        raise StateError(f"cannot read {path}: {exc}") from None
    try:
        data = json.loads(raw)
        value = data[field]
        ok = data.get("version") == VERSION and valid(value)
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        ok = False
    if not ok:
        raise StateError(f"{path} is not {what} state; move it aside to start again.")
    return value


def save(path: Path, **fields: object) -> None:
    """Write a version-1 state file at 0600; a folder it creates is 0700."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    config.write_private(path, json.dumps({"version": VERSION, **fields}, sort_keys=True))


def str_map(value: object) -> bool:
    return isinstance(value, dict) and all(
        isinstance(k, str) and isinstance(v, str) for k, v in value.items()
    )


def map_of_str_maps(value: object) -> bool:
    return isinstance(value, dict) and all(
        isinstance(k, str) and str_map(v) for k, v in value.items()
    )
