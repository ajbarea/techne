#!/usr/bin/env python3
"""The secret scan of what foldback.sh is about to publish: one commit, and the text on stdin
that goes with it (the branch name, the commit message, the PR's title and body).

The scan is phylax's own (secret_scan.py in the folder --hooks names), which the job reads from
the techne checkout it publishes from. Exit 0: scanned and clean. Exit 1 with a line for each
finding, never its value: refused. Anything else: no verdict, so nothing may be published.
Runs on the system python3, so it stays compatible with 3.9.
"""

from __future__ import annotations

import argparse
import importlib
import os
import subprocess
import sys
import tempfile
from pathlib import Path

GIT_SECONDS = 20
# A line with this mark is one gitleaks does not report, and a session could write it.
ALLOW = "gitleaks:allow"
WHO = {f"GIT_{who}_{what}": "elenchus-foldback" for who in ("AUTHOR", "COMMITTER")
       for what in ("NAME", "EMAIL")}  # fmt: skip


def git(top: Path, *args: str, text: str | None = None) -> str:
    return subprocess.run(
        ["git", "-C", str(top), *args],
        input=text,
        capture_output=True,
        text=True,
        check=True,
        timeout=GIT_SECONDS,
        env={**os.environ, **WHO},
    ).stdout.strip()


def commit_of(top: Path, text: str) -> tuple[str, str]:
    """A repo made in TOP whose second commit adds TEXT, since the scan reads commits."""
    git(top, "init", "-q")
    empty = git(top, "commit-tree", git(top, "mktree", text=""), "-m", "empty")
    blob = git(top, "hash-object", "-w", "--stdin", text=text)
    tree = git(top, "mktree", text=f"100644 blob {blob}\tbranch, message, title and body\n")
    return empty, git(top, "commit-tree", tree, "-p", empty, "-m", "text")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hooks", required=True, help="the folder of phylax's secret_scan.py")
    parser.add_argument("--repo", required=True, type=Path)
    parser.add_argument("--base", required=True, help="the commit the published one is made on")
    parser.add_argument("--commit", required=True)
    args = parser.parse_args()
    sys.path.insert(0, args.hooks)
    secret_scan = importlib.import_module("secret_scan")

    text = sys.stdin.read()
    if not text.strip():
        raise ValueError("no text to scan came on stdin")
    # An empty range scans clean, so the range must be the one commit.
    if git(args.repo, "rev-list", "--parents", "-n", "1", args.commit).split()[1:] != [args.base]:
        raise ValueError(f"{args.commit} is not one commit on {args.base}")
    said = []
    if ALLOW in text or ALLOW in git(args.repo, "show", "--format=", "-U0", args.commit):
        said.append(f"a `{ALLOW}` mark, which hides its line from the scan")
    with tempfile.TemporaryDirectory(prefix="elenchus-secrets-") as folder:
        tmp = Path(folder)
        for top, base, commit in (
            (args.repo, args.base, args.commit),
            (tmp, *commit_of(tmp, text)),
        ):
            # "push" is the kind that reads commits, and always with gitleaks.
            found = secret_scan.scan("push", top, {}, f"{base}..{commit} --", tmp)[1]
            said += [f.where() for f in found]
    print("\n".join(said))
    return 1 if said else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:  # 1 is a refusal, so a crash must not end with it
        print(f"no verdict: {exc}", file=sys.stderr)
        sys.exit(2)
