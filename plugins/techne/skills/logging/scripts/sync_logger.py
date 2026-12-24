"""Copy techne's shared logger into a repo, or check that a repo's copies still match.

    python3 sync_logger.py --add src/keryx/applog.py <repo>   # place a copy where there is none
    python3 sync_logger.py <repo> [<repo> ...]                # bring every copy up to date
    python3 sync_logger.py --check <repo> [<repo> ...]        # report drift, exit 1

Standard library only, so it runs with any python3 >= 3.10 without the repo's environment.
The canonical files live in ../templates/shared/: applog.py, the logger; log_schema.json and
log_samples.jsonl, what a line must look like, for a repo that writes the same lines from Rust or
shell and tests them. A copy keeps its file's name and may sit in any folder, so --check finds
each one by name among the files git tracks or would add. A repo with no copy at all, a tracked copy
that is gone from the folder, and a copy under another name all fail --check. A sync replaces only a
file that names techne as its canonical home, unless --force is given, and never techne's own.

Exit status: 0 every copy matches, 1 drift, a refusal or no copy, 2 a usage error.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

sys.dont_write_bytecode = True  # the plugin cache stays as installed
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "_shared"))
from git_env import without_repo_overrides  # noqa: E402  # ty: ignore[import-not-found]
from synced_copy import sync_file  # noqa: E402  # ty: ignore[import-not-found]

SHARED = Path(__file__).resolve().parents[1] / "templates" / "shared"
FILES = ("applog.py", "log_schema.json", "log_samples.jsonl")


# What every copy says; a file that only cites the folder does not say it is one.
HOME = "canonical copy is in techne (plugins/techne/skills/logging/templates/shared/); edit it"


class NoRepo(Exception):
    """The path is not in a git repository."""


def git_files(repo: Path, *how: str) -> list[str]:
    # GIT_LITERAL_PATHSPECS and its kin would read the file types below another way.
    env = {k: v for k, v in without_repo_overrides().items() if not k.endswith("_PATHSPECS")}
    done = subprocess.run(
        ["git", "-C", str(repo), *how],
        capture_output=True,
        env=env,
        check=False,
    )
    if done.returncode > 1:  # git grep exits 1 when it finds nothing
        said = done.stderr.decode(errors="replace").strip().splitlines()
        raise NoRepo(f"{repo}: {said[0] if said else f'git {how[0]} failed'}")
    return [n for n in done.stdout.decode("utf-8", errors="surrogateescape").split("\0") if n]


def canonical(repo: Path, name: str) -> bool:
    """techne's own file, in whichever checkout of it this is: the source, never a copy."""
    return (repo / name).resolve().parent.parts[-4:] == ("skills", "logging", "templates", "shared")


def copies(repo: Path) -> tuple[list[Path], list[str]]:
    """The repo's files named as a shared one, one deleted but still tracked included, and the
    files that are copies by their own text under another name."""
    names = git_files(repo, "ls-files", "-coz", "--exclude-standard")
    found = {n for n in names if n.rsplit("/", 1)[-1] in FILES and not canonical(repo, n)}
    # The user's own git settings must not change the answer: --untracked fails with
    # submodule.recurse, color.ui colors the names and grep.fullName changes them. Only the
    # copies' kinds of file are read, also one that .gitattributes calls binary.
    how = ("--no-color", "--no-full-name", "--no-recurse-submodules", "-lzF", "--untracked")
    how += ("-e", HOME)
    marked = git_files(repo, "grep", *how, "--", *(f"*{Path(n).suffix}" for n in FILES))
    renamed = [
        n
        for n in marked
        if n not in found
        and not canonical(repo, n)
        and HOME in (repo / n).read_text(encoding="utf-8", errors="replace")[:1000]
    ]
    return [repo / n for n in sorted(found)], sorted(renamed)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("repos", nargs="+", type=Path, metavar="repo")
    how = parser.add_mutually_exclusive_group()
    how.add_argument("--check", action="store_true", help="report drift, write nothing")
    how.add_argument("--add", type=Path, metavar="PATH", help="place one copy at PATH in repo")
    parser.add_argument("--force", action="store_true", help="also replace a repo's own version")
    args = parser.parse_args()
    if args.add and (args.add.is_absolute() or ".." in args.add.parts):
        parser.error(f"--add takes a path inside the repo, not {args.add}")
    if args.add and args.add.name not in FILES:
        parser.error(f"--add {args.add}: a copy keeps its name, one of {', '.join(FILES)}")

    wrong = False
    for repo in (r.resolve() for r in args.repos):
        try:
            found, renamed = copies(repo)
        except NoRepo as e:
            wrong = True
            print(e, file=sys.stderr)
            continue
        if args.add:
            found, renamed = [repo / args.add], []
        for name in renamed:
            wrong = True
            print(
                f"{repo.name}: {name} is a copy under another name, which no sync keeps up to date"
            )
        if not found and not renamed:
            wrong = True
            print(f"{repo.name}: no copy of the shared logger (place one with --add PATH)")
        for dest in found:
            wrong |= sync_file(repo, SHARED / dest.name, dest, check=args.check, force=args.force)
    if args.check and not wrong:
        print("shared logger copies match")
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main())
