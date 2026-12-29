"""Write or check one file that techne keeps the canonical copy of, for the sync scripts.

A synced file names techne as its canonical home in its own text (MARKER), and a sync only
replaces a file that does, so a repo's hand-written file of the same name is never lost.
"""

from __future__ import annotations

import filecmp
import shutil
from collections.abc import Callable
from pathlib import Path

MARKER = "canonical copy is in techne"


def names_techne(path: Path) -> bool:
    """path's text says its canonical copy is in techne, however its comment is wrapped."""
    return MARKER in " ".join(path.read_text(errors="replace").lower().split())


def sync_file(
    repo: Path,
    src: Path,
    dest: Path,
    *,
    check: bool,
    force: bool = False,
    is_copy: Callable[[Path], bool] = names_techne,
    own: str = "the repo's own version",
) -> bool:
    """Bring dest, inside repo, in line with src, printing what differs or was done. True when
    dest is still not src's copy: any difference under check, and a refusal otherwise."""
    rel = dest.relative_to(repo)
    if dest.is_symlink():
        print(f"{repo.name}: {rel} is a symlink, refused")
        return True
    if not dest.parent.resolve().is_relative_to(repo.resolve()):
        print(f"{repo.name}: {rel} is outside the repo through a symlinked folder, refused")
        return True
    if dest.is_dir():
        print(f"{repo.name}: {rel} is a folder, refused")
        return True
    if dest.is_file() and filecmp.cmp(src, dest, shallow=False):
        return False
    state = "differs" if dest.is_file() else "missing"
    if check:
        print(f"{repo.name}: {rel} {state}")
        return True
    if state == "differs" and not force and not is_copy(dest):
        print(f"{repo.name}: {rel} is {own}, refused (--force replaces it)")
        return True
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dest)
    print(f"{repo.name}: {rel} {'updated' if state == 'differs' else 'added'}")
    return False
