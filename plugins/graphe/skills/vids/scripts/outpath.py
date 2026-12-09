"""The one rule for every graphe:vids script that writes a file: never over one of its inputs."""

from __future__ import annotations

import pathlib


def overwrites(out: pathlib.Path, inputs: list[pathlib.Path]) -> bool:
    """True when OUT is an input, sits inside an input folder, or is the same file under another
    name (a hard link, a symlink, a case-folded name)."""
    target = out.resolve()
    for p in inputs:
        src = p.resolve()
        if target == src or target.is_relative_to(src):
            return True
        if target.exists() and src.exists() and target.samefile(src):
            return True
    return False


#: The skill's own scripts: no writer may put a file among them.
SCRIPTS = pathlib.Path(__file__).resolve().parent


def refusal(out: pathlib.Path, inputs: list[pathlib.Path]) -> str | None:
    """Why OUT cannot be written, checked before any work starts, or None when it can. The
    skill's own scripts folder counts as an input of every writer."""
    if out.is_dir():
        return "is a folder; give a file name"
    if overwrites(out, [*inputs, SCRIPTS]):
        return "must not overwrite or sit inside an input"
    return None
