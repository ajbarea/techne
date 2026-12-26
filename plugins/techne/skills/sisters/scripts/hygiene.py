#!/usr/bin/env python3
"""Branch, worktree and stash hygiene across the sister repos, with a guarded clean mode.

Usage:
    hygiene.py [--repo NAME ...] [--json] [--plan-out FILE] [--no-fetch]
    hygiene.py --apply FILE
    hygiene.py --auto [--path DIR ...] [--min-interval SECONDS] [--hook]
    hygiene.py --env

Report mode (the default) reads every active sister in ~/.claude/techne.toml, or
the --repo names, and sorts what it finds into three groups per repo:

  remove   provably finished: a PR merged into the default branch whose head is
           the branch tip (or contains it), or a local branch with no PR already
           inside the default branch; a worktree on such a branch that is clean,
           idle and unused. A branch that lives on is never finished: one that a PR was
           opened against, that had two merged PRs, that an alias names, or with a name
           such as `develop` or `release/1.2`
  review   anything a person should decide: unmerged commits, commits added after
           the PR merged, a PR merged elsewhere or closed unmerged, a dirty,
           locked, busy, recently active or ignored-work-holding worktree, git's
           record of a worktree whose folder is gone (it may have been moved), a
           remote branch with no PR or someone else's. A dirty, idle worktree whose
           IMPL.md is unchanged since its branch left the default branch is marked
           not resumable; a worktree whose branch ref another checkout moved while
           its index or files kept older versions is flagged as a stale index, unless
           everything is staged and the index is the tree of a commit inside the
           merged PR (and it holds no submodule), which nothing would lose (it is
           then named and removable); a worktree whose branch ref is gone is named
           orphaned.
  info     branches of open PRs, stashes, uncommitted changes in the main checkout

Squash merges leave a branch's own commits outside main forever, so "ahead of
main" says nothing about whether it shipped. The PR's state does: a branch is
finished when its PR merged and the tip is the head that merged.

--plan-out writes the remove group as JSON. --apply takes that file, collects
every repo in it afresh, and runs only the actions that are still in the remove
group with the same tip. Every deletion is compare-and-delete on that tip, so a
branch that moved after the plan was shown is left alone, and a branch another
worktree still has checked out, rebasing or bisecting is kept. Commits that only the reflogs
of what goes still name (after a reset, an amend or a rebase) are saved first, under one ref in
refs/techne/removed/, which nothing here ever deletes.

The survey asks origin for its branches (`git ls-remote`) and fetches when one is new or moved,
never with a prune, whatever fetch.prune says: that would drop the reflog of a branch GitHub
deleted, and with it the last record of a commit. The ref of such a branch stays here, is not
reported, and keeps no commit; one that moved there and was not fetched keeps none either. One that
keeps git from storing a new branch (`x` and `x/y`) is reported as `old-ref`.

A repo that git cannot read in full (a ref file a crash left empty, a ref whose commit is gone, a
worktree whose HEAD says nothing) is reported as an error with git's own words, and nothing in it
is offered: see Unread.

--no-fetch makes the survey read-only: it only asks origin, and holds whatever rests on a branch
that moved since the last fetch. An origin that does not answer is an error, and so is a partial
clone, since reading one can fetch. All that can change is the date of an object or a shared
index already there, which git renews when it makes or reads the same again, and what a clean
filter of yours stores (Git LFS keeps a copy of a changed file). It goes with the report only,
never with --apply or --auto.

--auto skips the plan: it surveys the roster plus each --path repo, removes the
remove group straight away (execute() checks again at the last moment), and prints
what a merge left behind that will not clear on its own. It prints nothing when
there is nothing to say, and never fails: a missing gh, no network or an old
python3 ends it quietly. A repo that git cannot read is named. --hook is the
SessionStart form: it reads the hook JSON on stdin, adds its cwd, and prints the
report as hook output.

Two kinds are report-only, never removed: `issue` (an open issue that a merged PR
mentions or connects to, with no comment since the merge) and `pr` (an open PR
whose changes are already in the default branch).

Writes the report to stdout; diagnostics to stderr. Needs git and an
authenticated gh.
"""

from __future__ import annotations

import argparse
import contextlib
import difflib
import functools
import hashlib
import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Collection, Generator, Iterable, Mapping
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

sys.dont_write_bytecode = True  # the plugin cache stays as installed
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "_shared"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_output  # noqa: E402
import doctor_lib  # noqa: E402  # ty: ignore[import-not-found]
import techne_config as tc  # noqa: E402  # ty: ignore[import-not-found]
from git_env import batch_ssh, github_slug, without_repo_overrides  # noqa: E402  # ty: ignore[import-not-found]
from resume_state import impl_matches  # noqa: E402  # ty: ignore[import-not-found]

# Stock macOS python3 is 3.9; stop with the fix before the 3.11-only import below.
# A hook run has nobody to read the fix, so it ends quietly instead.
if sys.version_info < (3, 11) and {"--auto", "--hook"} & set(sys.argv):
    sys.exit(0)
doctor_lib.require_python((3, 11), "sisters", "/techne:setup")


TECHNE_TOML = tc.techne_toml()

# A worktree touched this recently may belong to a session that is still working
# in it, even when nothing is uncommitted.
IDLE_SECONDS = 2 * 60 * 60

# Ignored paths that may be output, by name: environments, caches
# and build output, all rebuilt by a command. Any other ignored path (COMMITS.md,
# .env, a nested .claude/worktrees/) holds the worktree for review.
REGENERABLE = {
    ".venv", "venv", "node_modules", "site", "build", "dist", "out", "target", "logs",
    "__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache", ".cache", ".coverage",
    "htmlcov", ".tox", ".nox", ".ipynb_checkpoints", ".DS_Store", "mutants",
}  # fmt: skip
# Generated directories matched only at the repo root, where their tools write them;
# deeper down the same name may be a folder a person made. Astro's types and content
# store, husky's shims (rebuilt on `npm install`), Playwright and Lighthouse CI reports,
# and klepsydra's fleet-suite shards (scripts/split-fleet-suite.sh writes them).
REGENERABLE_PATHS = (
    ".astro", ".husky/_", "test-results", "playwright-report", ".lighthouseci",
    "fleet/tests/shards",
)  # fmt: skip
# chrome-launcher's throwaway Chrome profile (Lighthouse CI): a folder `lighthouse.` plus
# exactly 8 digits. Under WSL its Windows temp path lands in the repo as one folder name,
# which git quotes: "C:\\Users\\...\\lighthouse.80415069/".
LIGHTHOUSE_PROFILE = re.compile(
    r'^lighthouse\.\d{8}/$|^"[A-Za-z]:\\\\(?:[^"/\\]+\\\\)*lighthouse\.\d{8}/"$'
)
REGENERABLE_SUFFIXES = (
    ".egg-info", ".pyc", ".aux", ".bbl", ".blg", ".log", ".out", ".toc", ".fls",
    ".fdb_latexmk", ".synctex.gz", ".bcf", ".run.xml",
)  # fmt: skip


def unquote(entry: str) -> str:
    """A path as `git status` prints it, without git's C quoting of unusual names: octal bytes
    (`caf\\303\\251`) decode as UTF-8, so a name matches the one git's -z output gives."""
    if len(entry) > 1 and entry[0] == entry[-1] == '"':
        raw = entry[1:-1].encode("utf-8", "surrogateescape").decode("unicode_escape")
        return raw.encode("latin-1").decode("utf-8", "surrogateescape")
    return entry


def is_chrome_profile(folder: Path) -> bool:
    """chrome-launcher's profile holds Chrome's own `Local State`; a reports folder does not."""
    return (folder / "Local State").is_file()


def regenerable(ignored: str, root: str | None = None) -> bool:
    """The name says build output. A name proves nothing: hand_made() looks inside."""
    if root and LIGHTHOUSE_PROFILE.match(ignored):
        return is_chrome_profile(Path(root, unquote(ignored)))
    path = ignored.rstrip("/")
    parts = path.split("/")
    # LaTeX output: x.pdf beside a document x.tex in the same worktree is rebuilt by latexmk.
    if (
        root
        and path.endswith(".pdf")
        and build_output.is_latex_main(Path(root, path[:-4] + ".tex"))
    ):
        return True
    return bool(
        REGENERABLE & set(parts)
        or any(path == p or path.startswith(p + "/") for p in REGENERABLE_PATHS)
        or parts[-1].endswith(REGENERABLE_SUFFIXES)
        or any("cache" in part.lower() for part in parts)
    )


def filtered(wpath: str) -> str:
    """The first tracked file under a clean filter of the user's own, such as nbstripout: `status`
    compares what the filter leaves, so what it takes out may exist only in the file. Git LFS
    takes nothing out."""
    said = _git_ok(wpath, "config", "--name-only", "--get-regexp", r"^filter\..*\.(clean|process)$")
    drivers = {key.removeprefix("filter.").rpartition(".")[0] for key in (said or "").splitlines()}
    for driver in sorted(drivers - {"lfs"}):
        # A pathspec can only name a driver of plain letters; a backslash would match nothing.
        look = ("--no-literal-pathspecs", "ls-files", "-z", "--", f":(top,attr:filter={driver})")
        names = _git_ok(wpath, *look) if re.fullmatch(r"[\w-]+", driver) else None
        if names is None:
            return f"files git cannot list (`{printable(driver)}`)"
        if names:
            return f"{printable(names.partition(chr(0))[0])} (`{printable(driver)}`)"
    return ""


def blob_of(path: str, algo: str) -> str:
    """The name git gives the bytes of the file, or of the link, at PATH; "" for anything else."""
    mode = os.lstat(path).st_mode
    if stat.S_ISLNK(mode):
        to = os.fsencode(os.readlink(path))
        return hashlib.new(algo, b"blob %d\0" % len(to) + to).hexdigest()
    if not stat.S_ISREG(mode):
        return ""
    with open(path, "rb") as f:
        size = os.fstat(f.fileno()).st_size
        return hashlib.file_digest(f, lambda: hashlib.new(algo, b"blob %d\0" % size)).hexdigest()


def unlike_index(wpath: str, told: bool = False) -> str:
    """The first tracked file whose content is not the one in the index, whatever `status` says: it
    trusts the file's saved time, so a clean filter that was uninstalled, or that a PR took out of
    `.gitattributes`, or a file watcher that missed an edit, leaves the only copy of something in a
    file it calls clean. Reads every tracked file, so only for a worktree nothing else holds. With
    TOLD, only those git was told not to look at (`update-index --skip-worktree` or
    `--assume-unchanged`), on which `status` is always silent."""
    rows = _git_ok(wpath, "ls-files", "-v", "-s", "-z")
    if rows is None:
        return "git cannot list them"
    other = {}
    for row in filter(None, rows.split("\0")):  # H 100644 <sha> 0<tab>name
        fields, _, name = row.partition("\t")
        tag, mode, sha, _ = fields.split(" ")
        if told and tag != "S" and not tag.islower():
            continue
        path = os.path.join(wpath, name)
        try:
            if mode == "160000":
                if in_the_place_of_a_submodule(path):
                    return printable(name)
                continue
            now = blob_of(path, "sha256" if len(sha) == 64 else "sha1")
        except (FileNotFoundError, NotADirectoryError):
            continue  # not here, as in a sparse checkout, so nothing of it can be lost
        except OSError:
            return printable(name)
        if now != sha:
            if mode == "120000" or not now or os.path.islink(path):
                return printable(name)
            other[name] = sha
    # What git itself changes on the way in, line ends or an LFS pointer, is no difference.
    names = list(other)
    for at in range(0, len(names), 200):
        some = names[at : at + 200]
        here = (_git_ok(wpath, "hash-object", "--", *some) or "").split()
        if len(here) != len(some):
            return f"one of {len(some)}, such as {printable(some[0])}"  # git cannot read one
        for name, sha in zip(some, here, strict=True):
            if sha != other[name]:
                return printable(name)
    return ""


def in_the_place_of_a_submodule(path: str) -> bool:
    """Something of a person's stands at PATH, where a submodule nobody checked out has an empty
    folder: git shows none of it, and deletes it with the worktree. has_submodule() looks for one
    that is checked out."""
    if populated(path) or not os.path.lexists(path):
        return False
    return os.path.islink(path) or not os.path.isdir(path) or bool(os.listdir(path))


def printable(name: str) -> str:
    """NAME for a report: a byte that is not UTF-8 must not stop it, nor a newline forge a line."""
    text = os.fsencode(name).decode("utf-8", "backslashreplace")
    return "".join(c if c.isprintable() else c.encode("unicode_escape").decode() for c in text)


def one_line(exc: Exception) -> str:
    """What EXC says, for a report's line; git may say it in many."""
    text = printable(" ".join(str(exc).split()))
    return text if len(text) <= 300 else f"{text[:300]}..."


def hidden_git(wpath: str, ignored: list[str]) -> str:
    """The first folder in WPATH that has a `.git` of its own although `status` is silent: a
    repository begun inside a tracked folder, whose commits are nowhere else, or a damaged one.
    What is in an IGNORED folder, hand_made() has looked through."""
    skip = {os.path.join(wpath, unquote(e).rstrip("/")) for e in ignored}
    unread: list[OSError] = []
    for at, folders, files in os.walk(wpath, onerror=unread.append):
        if at != wpath and (".git" in folders or ".git" in files):
            return printable(os.path.relpath(at, wpath))
        folders[:] = [f for f in folders if f != ".git" and os.path.join(at, f) not in skip]
    return printable(str(unread[0].filename)) if unread else ""


OUTPUT_UNKNOWN = "cannot tell whether its build folders hold only build output"


def hand_made(wpath: str, ignored: list[str], base: str) -> tuple[str, str]:
    """(the first file among the IGNORED build output that nothing proves a tool wrote, "") or
    ("", why nobody can tell). See build_output.py; BASE's own files count as copies."""
    entries = [unquote(e) for e in ignored]
    try:
        copies = build_output.Copies(wpath, base, git_base_env())
        found = build_output.unproven(wpath, entries, copies)
        return printable(found), ""
    except Exception as exc:  # whatever a damaged file raises, the worktree stays
        return "", printable(f"{OUTPUT_UNKNOWN}: {exc}")


# Enough to cover every branch a working repo still carries. A branch whose PR
# falls past this is judged by ancestry alone, which only ever errs towards review;
# that a PR past it was opened against a branch is not known.
PR_LIMIT = 500

LIVES_ON = "its name is one for a branch that lives on"
# Branches by these names live on after a release PR merges them.
LONG_LIVED = re.compile(
    r"(main|master|trunk|dev|devel|develop|development|next|staging|stable|prod|production"
    r"|gh-pages|pages|release)|releases?[/-].+"
)


@dataclass
class Item:
    # worktree | local-branch | remote-branch | old-ref | prune | stash | dirty-main | issue | pr
    kind: str
    name: str
    group: str  # remove | review | info
    reason: str
    sha: str = ""
    path: str = ""
    branch: str = ""
    # What a merge left behind, for --auto: "held" (a merged branch something blocks),
    # "closed" (its PR closed unmerged), "" (nothing, or a hold that clears by itself).
    left: str = ""
    # --auto removes only this: the branch's PR merged into the default branch at this tip. A
    # branch merely inside the default branch (a fresh `worktree add -b x origin/main`) is
    # removable on request, never unasked.
    auto: bool = False
    # A worktree whose branch's PR merged into the default branch: that PR, for the proof that
    # a staged-only index holds nothing the PR's history lacks (index_commit).
    pr_number: int = 0
    pr_head: str = ""


@dataclass
class Repo:
    name: str
    slug: str
    path: str
    items: list[Item] = field(default_factory=list)
    error: str = ""
    base: str = ""  # set by collect: the default branch as origin has it, for the proof
    # For the run itself; --json leaves these out (INTERNAL).
    heads: set[str] = field(default_factory=set)  # PRs.heads
    at_origin: dict[str, str] = field(default_factory=dict)  # see lasting_names()
    away: bool = False  # the error is that GitHub or origin gave no answer


INTERNAL = ("heads", "at_origin", "away")


RESCUE_TIMEOUT = 15  # seconds for a step that undoes a half-done removal
DELETE_TIMEOUT = 600  # seconds a started worktree delete may take under --auto

# --auto runs unattended inside an async hook, which Claude Code does not kill on its
# timeout: it carries its own deadline, a cap on each call, and git that never prompts.
AUTO_DEADLINE = 240
CALL_TIMEOUT = 90
_deadline: float | None = None
_env: dict[str, str] | None = None


def over_deadline() -> bool:
    return _deadline is not None and time.time() >= _deadline


def own_env() -> dict[str, str]:
    """The user's environment for git, but with every commit as it is stored. A replacement
    (`git replace`) or a graft can make a commit look merged or kept that is neither. The path of
    the grafts file leads nowhere: git warns of one it can open, even an empty one."""
    nowhere = os.path.join(os.devnull, "none")
    return {**without_repo_overrides(), "GIT_NO_REPLACE_OBJECTS": "1", "GIT_GRAFT_FILE": nowhere}


def git_base_env() -> dict[str, str]:
    """The environment every git call runs in: the --auto one when set, else the user's without
    the variables that point git at another repository."""
    return own_env() if _env is None else _env


@contextlib.contextmanager
def git_env(config: dict[str, str], **more: str) -> Generator[None]:
    """Every git call inside also gets the settings CONFIG and the variables MORE."""
    global _env
    was, env = _env, dict(git_base_env())
    n = int(env.get("GIT_CONFIG_COUNT") or 0)  # the user's own stay
    for i, (key, value) in enumerate(config.items(), n):
        env |= {f"GIT_CONFIG_KEY_{i}": key, f"GIT_CONFIG_VALUE_{i}": value}
    _env = env | {"GIT_CONFIG_COUNT": str(n + len(config))} | more
    try:
        yield
    finally:
        _env = was


class Unread(RuntimeError):
    """An answer about a repo leaves something out, so nothing may rest on it."""

    def __init__(self, why: str) -> None:
        super().__init__(f"not fully read: {why}")


# What git says when it leaves a ref out of its answer and goes on, mostly to exit 0: the ref is
# there, but its file is empty, cut short, zeros or unreadable, or its name is not a valid one. No
# other line counts, or a healthy repo would go unread: a dangling symref (an origin/HEAD whose
# branch was renamed) names no commit, and an ambiguous name, a config file git may not open or a
# deprecated setting take no ref out of the answer. Where git says nothing at all: check_refs().
LEFT_OUT = re.compile(r"^warning: ignoring (?:broken ref|ref with broken name) .*$", re.MULTILINE)
# These change a ref, and their exit code says whether they did, whatever else they came across.
WRITES = {"update-ref", "push"}


def left_out(stderr: str) -> str:
    """The lines of git's STDERR that say its answer is not whole, "" when there are none."""
    said = list(dict.fromkeys(printable(line) for line in LEFT_OUT.findall(stderr)))
    more = f"; and {len(said) - 3} more" if len(said) > 3 else ""
    return "; ".join(said[:3]) + more


def sp(
    cmd: list[str],
    cwd: str | None = None,
    raw: bool = False,
    env: dict[str, str] | None = None,
    rescue: bool = False,
    finish: bool = False,
    limit: float | None = None,
) -> subprocess.CompletedProcess:
    """subprocess.run with captured text (bytes when RAW) and ENV added to git's environment;
    it times out after LIMIT seconds, and under --auto obeys the deadline. A RESCUE step (one that
    puts a worktree back) ignores the deadline and has its own short timeout. A FINISH step (a
    delete that must not stop part-way, started only before the deadline) ignores the deadline
    too, with a cap of DELETE_TIMEOUT under --auto so a hung git cannot hold the run's lock for
    good. Every git call goes through here, so here is decided whether its answer is whole: Unread
    when it is not, whatever its exit code."""
    timeout = RESCUE_TIMEOUT if rescue else limit
    if finish and _deadline is not None:
        timeout = DELETE_TIMEOUT
    if _deadline is not None and not rescue and not finish:
        timeout = min(CALL_TIMEOUT, _deadline - time.time())
        if timeout <= 0:
            raise RuntimeError("deadline passed")
    base = {**git_base_env(), **(env or {})}
    is_git = cmd[0] == "git"
    if is_git:  # left_out() reads its words. Not for lsof, which would escape letters in a path
        base["LC_ALL"] = "C"
    try:
        done = subprocess.run(
            cmd, cwd=cwd, capture_output=True, text=not raw, timeout=timeout, env=base
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"{' '.join(cmd[:4])}: timed out") from None
    if is_git and not (rescue or finish or WRITES & set(cmd)):
        if said := left_out(os.fsdecode(done.stderr) if raw else done.stderr):
            lent = ", perhaps of a repo this one borrows objects from" if "fetch" in cmd else ""
            raise Unread(f"git says `{said}`{lent}")
    return done


def run(cmd: list[str], cwd: str | None = None, check: bool = True, finish: bool = False) -> str:
    """A command's stdout; FINISH lets it run to its end, see sp()."""
    proc = sp(cmd, cwd, finish=finish)
    if check and proc.returncode != 0:
        raise RuntimeError(f"{' '.join(cmd)}: {proc.stderr.strip() or proc.returncode}")
    return proc.stdout


def git(path: str, *args: str, check: bool = True, finish: bool = False) -> str:
    # --no-optional-locks: `status` must not refresh the index, or reading a
    # worktree would reset the idle clock this script relies on.
    return run(["git", "--no-optional-locks", "-C", path, *args], check=check, finish=finish)


@functools.lru_cache(maxsize=1024)
def gitdir_of(wpath: str) -> str:
    """WPATH's own git directory (`.git/worktrees/<id>` for a linked worktree), or "". Cached
    for one survey or one removal: collect() and remove_worktree() clear it."""
    return (_git_ok(wpath, "rev-parse", "--absolute-git-dir") or "").strip()


NOT_OWN_GITDIR = "its .git does not lead to its own git directory"
OTHER_CLONE = "another clone's worktree stands at its path now, and only this repo's record is old"


def gitdir_target(gitdir: str) -> str:
    """The worktree folder a linked worktree's git directory names (its gitdir file holds the
    folder's `.git` path, maybe relative to the gitdir under worktree.useRelativePaths), as a
    real path, or "" when it names none."""
    try:
        dot_git = (
            Path(gitdir, "gitdir").read_text(errors="surrogateescape").strip() if gitdir else ""
        )
        return os.path.dirname(os.path.realpath(os.path.join(gitdir, dot_git))) if dot_git else ""
    except (OSError, ValueError):  # ValueError: a crash left it full of NULs
        return ""


def own_gitdir(wpath: str) -> bool:
    """WPATH's git directory is a linked worktree's own (`.git/worktrees/<id>`, whose gitdir
    file names WPATH/.git), not the enclosing checkout's that git finds when the `.git` file
    is gone or the folder was replaced."""
    named = gitdir_target(gitdir_of(wpath))
    return bool(named) and named == os.path.realpath(wpath)


def common_dir(path: str) -> str:
    """The git directory that PATH's repository shares among its worktrees, or ""."""
    said = (_git_ok(path, "rev-parse", "--git-common-dir") or "").strip()
    return os.path.realpath(os.path.join(path, said)) if said else ""


def of_another_clone(wpath: str, main: str) -> bool:
    """WPATH belongs to another repository than the checkout MAIN, or git cannot tell: the folder
    of a worktree deleted by hand, where another clone has since put one of its own."""
    ours = common_dir(main)
    return not ours or common_dir(wpath) != ours


TWO_RECORDS = (
    "two of git's records name its folder, so whose work is in it cannot be told; look before any "
    "`git worktree prune`, which may drop the one in use"
)
LINKED = "its recorded path goes through a link, as after a move, so its sessions cannot be told"


def twice_recorded(trees: list[dict[str, str]], wpath: str) -> bool:
    """`git worktree repair` run on a folder moved to a finished worktree's old place leaves both
    records naming it: one's merged pull request, the other's work."""
    return sum(t["worktree"] == wpath for t in trees) > 1


# A worktree stopped in one of these keeps state only its git directory holds (an edited
# rebase todo, a bisect log), which removing the worktree deletes.
IN_PROGRESS = (
    "rebase-merge", "rebase-apply", "BISECT_START", "MERGE_HEAD", "CHERRY_PICK_HEAD",
    "REVERT_HEAD", "sequencer",
)  # fmt: skip
# The same as refs: in a reftable repo they are no files. The folder of a notes merge stays when it
# has ended, so only its ref tells.
MIDWAY_REFS = ("CHERRY_PICK_HEAD", "REVERT_HEAD", "NOTES_MERGE_PARTIAL")
AUTOSTASH = "MERGE_AUTOSTASH"
IN_PROGRESS_HOLD = "a rebase, merge, cherry-pick, revert or bisect is in progress"


def is_ancestor(path: str, a: str, b: str) -> bool:
    return sp(["git", "-C", path, "merge-base", "--is-ancestor", a, b]).returncode == 0


def has_object(path: str, sha: str) -> bool:
    return sp(["git", "-C", path, "cat-file", "-e", f"{sha}^{{commit}}"]).returncode == 0


class PRs(dict[str, dict]):
    """One same-repo PR per head branch name: an open one if any, else the newest. `based` has the
    newest PR, from anyone, that was opened against each branch, `merges` how many each had, and
    `heads` the head of every PR that is not open: GitHub keeps those (`refs/pull/N/head`), while
    the author of an open one can still force-push its head away."""

    def __init__(self) -> None:
        super().__init__()
        self.based: dict[str, int] = {}
        self.merges: dict[str, int] = {}
        self.heads: set[str] = set()


def fetch_prs(slug: str) -> PRs:
    out = run(
        [
            "gh", "pr", "list", "-R", slug, "--state", "all", "--limit", str(PR_LIMIT),
            "--json", "number,state,headRefName,headRefOid,baseRefName,isCrossRepository,author",
        ]
    )  # fmt: skip
    latest = PRs()
    for pr in json.loads(out):
        base = pr["baseRefName"]
        latest.based[base] = max(pr["number"], latest.based.get(base, 0))
        if pr["state"] != "OPEN":
            latest.heads.add(pr["headRefOid"])
        if pr.get("isCrossRepository"):
            continue
        name, cur = pr["headRefName"], latest.get(pr["headRefName"])
        latest.merges[name] = latest.merges.get(name, 0) + (pr["state"] == "MERGED")
        rank = (pr["state"] == "OPEN", pr["number"])
        if cur is None or rank > (cur["state"] == "OPEN", cur["number"]):
            latest[name] = pr
    return latest


def default_branch(slug: str) -> str:
    """From GitHub, not origin/HEAD, which a clone never updates on its own."""
    out = run(["gh", "repo", "view", slug, "--json", "defaultBranchRef"])
    ref = json.loads(out)["defaultBranchRef"]
    if not ref:
        raise RuntimeError(f"{slug} has no default branch: it is empty on GitHub")
    return ref["name"]


def on_origin(branch: str) -> str:
    """The full name of BRANCH as origin had it. The short `origin/main` is first a tag or a local
    branch of that name, for git, and origin was never asked about those."""
    return f"refs/remotes/origin/{branch}"


def judge_branch(
    path: str, tip: str, default: str, pr: dict | None, me: str, remote: bool
) -> tuple[str, str]:
    """(group, reason) for one branch tip."""
    base = on_origin(default)
    if pr:
        num, state = pr["number"], pr["state"]
        if state == "OPEN":
            return "info", f"PR #{num} is open"
        if remote and pr.get("author", {}).get("login") != me:
            return "review", f"PR #{num} {state.lower()}, but the branch is not yours"
        head = pr["headRefOid"]
        if tip != head and not (has_object(path, head) and is_ancestor(path, tip, head)):
            if has_object(path, head) and is_ancestor(path, head, tip):
                ahead = git(path, "rev-list", "--count", f"{head}..{tip}").strip()
                return "review", f"{ahead} commit(s) added after PR #{num} {state.lower()}"
            return "review", f"tip differs from PR #{num}'s head"
        if state == "MERGED" and pr.get("baseRefName") != default:
            return "review", f"PR #{num} merged into {pr.get('baseRefName')}, not {default}"
        if state == "MERGED":
            return "remove", f"PR #{num} merged"
        return "review", f"PR #{num} closed without merging"
    if remote:  # a branch with no PR of yours may be anyone's: develop, a teammate's
        return "review", "no PR"
    if is_ancestor(path, tip, base):
        return "remove", f"already in {default}"
    ahead = git(path, "rev-list", "--count", f"{base}..{tip}").strip()
    return "review", f"no PR; {ahead} commit(s) not in {default}"


def lines_of(text: str) -> list[str]:
    """TEXT's lines as git ends them. A name may hold what Unicode calls a line end or a space, so
    neither splitlines() nor a bare split() is safe on one."""
    return [line for line in text.split("\n") if line]


def files_under(folder: str) -> list[str]:
    """Every file in FOLDER and below. Raises when one of the folders may not be opened."""

    def stop(exc: OSError) -> None:
        if not isinstance(exc, FileNotFoundError):  # its last file was deleted just now
            raise Unread(f"{exc.strerror}: {printable(str(exc.filename))}")

    return [os.path.join(at, f) for at, _, files in os.walk(folder, onerror=stop) for f in files]


def readable_refs(folder: str) -> None:
    """Raises when git passes over refs in the git directory FOLDER without a word: those in a
    folder it may not open, or in a packed-refs that a crash left empty. (Git writes a header.)"""
    files_under(os.path.join(folder, "refs"))
    packed = os.path.join(folder, "packed-refs")
    with contextlib.suppress(FileNotFoundError):
        if not os.stat(packed).st_size:
            raise Unread(f"{printable(packed)} is empty")


def file_ids(folder: str, names: Iterable[str]) -> set[tuple[int, int]]:
    """Which files the NAMES in FOLDER are, for those that exist."""
    ids = set()
    for name in names:
        with contextlib.suppress(OSError):
            st = os.stat(os.path.join(folder, name))
            ids.add((st.st_dev, st.st_ino))
    return ids


def check_refs(path: str) -> None:
    """Raises unless git can read every ref of PATH's repo and has the object each one names. (In a
    partial clone an object may be on origin only, and asking for it would fetch it.) A packed-refs
    that is gone, or lost whole lines, looks sound; the logs tell, as git deletes a ref's log with
    the ref. They are listed first, so that a branch made meanwhile is not taken for a lost one."""
    common = common_dir(path)
    logs = files_under(os.path.join(common, "logs", "refs"))
    form = "%(refname)" if promisor(path) else "%(refname) %(objecttype)"
    there = {line.split(" ")[0] for line in lines_of(git(path, "for-each-ref", f"--format={form}"))}
    readable_refs(common)
    trees = worktrees(path)
    root = os.path.join(common, "logs")
    unexplained = [log for log in sorted(logs) if os.path.relpath(log, root) not in there]
    if not unexplained:
        return
    # A disk that ignores case puts the log of a new `fix/y` in the folder of an old `Fix/x`. The
    # file tells, whatever the disk; core.ignorecase is stale once a repo moves to another one.
    known = file_ids(root, there)
    in_use = file_ids(root, (tree["branch"] for tree in trees if "branch" in tree))
    for log in unexplained:
        ref = os.path.relpath(log, root)
        if _git_ok(path, "check-ref-format", ref) is None:  # a file of no ref
            continue
        if _git_ok(path, "symbolic-ref", "--quiet", ref) is not None:  # an alias of a gone branch
            continue
        try:
            st = os.stat(log)
        except FileNotFoundError:  # the branch was deleted just now
            continue
        # `git checkout --orphan X -l` makes an empty log before the branch has a commit.
        if (st.st_dev, st.st_ino) in (known if st.st_size else known | in_use):
            continue
        raise Unread(f"{printable(ref)} is gone, but its log is not: {printable(log)}")


def worktrees(path: str) -> list[dict[str, str]]:
    """What `git worktree list` says of each worktree. Raises when it says nothing of one, or not
    what it has checked out, as with a HEAD or a gitdir file that a crash left empty: any branch may
    be the one in use there. A HEAD that is gone reads as detached at no commit; one on a branch
    that has no commit yet still has the branch. So has one cut within the branch's name, but it
    lacks the line end that git writes."""
    out: list[dict[str, str]] = []
    cur: dict[str, str] = {}
    for line in [*git(path, "worktree", "list", "--porcelain").split("\n"), ""]:
        if not line:
            if cur:
                out.append(cur)
            cur = {}
            continue
        key, _, value = line.partition(" ")
        cur[key] = value
    for tree in out:
        at_commit = "detached" in tree and not NULL_SHA.fullmatch(tree.get("HEAD", ""))
        if not (at_commit or {"branch", "bare"} & tree.keys()):
            where = printable(tree["worktree"])
            raise Unread(f"git cannot tell what the worktree {where} has checked out")
    common = common_dir(path)
    gitdirs = [common]
    records = os.path.join(common, "worktrees")
    with contextlib.suppress(FileNotFoundError):  # no linked worktree
        for record in (os.path.join(records, name) for name in os.listdir(records)):
            if not os.path.isdir(record):
                continue
            if not gitdir_target(record):
                raise Unread(f"{printable(record)} does not say where its worktree is")
            gitdirs.append(record)
    no_commit = {
        t["branch"] for t in out if "branch" in t and NULL_SHA.fullmatch(t.get("HEAD", ""))
    }
    for head in (os.path.join(gitdir, "HEAD") for gitdir in gitdirs):
        with contextlib.suppress(FileNotFoundError):  # its worktree was removed just now
            text = Path(head).read_text(encoding="utf-8", errors="surrogateescape")
            if not text.endswith("\n") and text.removeprefix("ref:").strip() in no_commit:
                raise Unread(f"{printable(head)} is cut short")
    return out


def process_paths() -> list[str] | None:
    """Working directories and open files of live processes; None when the platform will not say."""
    proc = Path("/proc")
    if not proc.is_dir():
        try:  # macOS and the BSDs: one lsof for every process's cwd and open files
            out = sp(["lsof", "-Fn"])
        except (OSError, RuntimeError):
            return None
        if out.returncode not in (0, 1):
            return None
        return [line[1:] for line in out.stdout.splitlines() if line.startswith("n/")]
    paths: list[str] = []
    for entry in proc.iterdir():
        if not entry.name.isdigit():
            continue
        targets = [entry / "cwd"]
        try:
            targets += list((entry / "fd").iterdir())
        except OSError:
            pass
        for target in targets:
            try:
                link = os.readlink(target)
            except OSError:
                continue
            if link.startswith("/"):  # sockets, pipes and anon inodes are not paths
                paths.append(link.removesuffix(" (deleted)"))
    return paths


def busy_paths() -> list[str] | None:
    return process_paths()


# Files walked under ignored paths before the search for recent activity gives up. A cap hit
# with nothing recent means the age cannot be told, which holds the worktree for a person.
ACTIVITY_FILE_CAP = 20000

# Installed environments and caches: only the entry itself is stat'ed, never walked. A write
# inside one is an install, not work, and a uv .venv alone holds tens of thousands of files.
ENVIRONMENTS = {".venv", "venv", "node_modules", ".tox", ".nox", "__pycache__"}


def _environment(rel: str) -> bool:
    parts = rel.rstrip("/").split("/")
    return bool(ENVIRONMENTS & set(parts)) or any("cache" in p.lower() for p in parts)


def last_activity(wt: str, ignored: tuple[str, ...] | list[str] = ()) -> float | None:
    """Newest mtime of HEAD, the index and anything ignored (a log, a build tree), or None
    when there are too many ignored files to tell.

    Stops at the first entry newer than the idle window: it only has to tell recent from not.
    Environments and caches are stat'ed but not walked, and come last.
    """
    gitdir = gitdir_of(wt)
    if not gitdir:
        raise RuntimeError(f"{wt}: git cannot find its git directory")
    newest = max(
        (Path(gitdir, f).stat().st_mtime for f in ("HEAD", "index") if Path(gitdir, f).exists()),
        default=0.0,
    )
    cutoff = time.time() - IDLE_SECONDS
    if newest > cutoff:
        return newest
    seen = 0
    for rel in sorted(ignored, key=_environment):
        walk = not _environment(rel)
        stack = [os.path.join(wt, rel.rstrip("/"))]
        while stack:
            cur = stack.pop()
            try:
                st = os.lstat(cur)
            except OSError:
                continue
            newest = max(newest, st.st_mtime)
            if st.st_mtime > cutoff:
                return newest
            if not walk:
                break
            seen += 1
            if seen >= ACTIVITY_FILE_CAP:
                return None
            if stat.S_ISDIR(st.st_mode):
                try:
                    stack.extend(e.path for e in os.scandir(cur))
                except OSError:
                    pass
    return newest


UNREADABLE = "git cannot read it"
BUSY_UNKNOWN = "cannot tell whether a process is using it"
UNCOMMITTED = " uncommitted change(s)"
ACTIVITY_UNKNOWN = "too many ignored files"
BUSY_LIVE = "a live process is using it"
SUBMODULE = "it holds a submodule, whose own commits may be nowhere else"
BY_FORCE = " (once you have looked, git removes it only with --force)"
ACTIVE_PREFIX = "active "
STALE_INDEX = "stale index on branch "
ORPHANED = "orphaned: HEAD names a branch that does not exist, "
SHARED = "; its branch stays while "


def _git_ok(path: str, *args: str) -> str | None:
    """Git's stdout, or None on failure; names that are not UTF-8 survive as the OS's own bytes."""
    proc = sp(["git", "--no-optional-locks", "-C", path, *args], raw=True)
    return os.fsdecode(proc.stdout) if proc.returncode == 0 else None


_SHA = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")


def _head_reflog_tip(wpath: str) -> str:
    """The commit this worktree's own HEAD reflog last moved HEAD to, or "" if absent."""
    gitdir = gitdir_of(wpath)
    if not gitdir:
        return ""
    try:  # only the last line counts; a long-lived reflog can be large
        fh = Path(gitdir, "logs", "HEAD").open("rb")
    except FileNotFoundError:  # reftable keeps the reflog inside its tables
        return _reflog_tip_from_git(wpath)
    except OSError:
        return ""
    try:
        with fh:
            size = fh.seek(0, os.SEEK_END)
            window = 4096
            while True:
                fh.seek(max(0, size - window))
                found = _last_move(fh.read(), whole=window >= size)
                if found is not None or window >= size:
                    return found or ""
                window *= 8  # only no-op entries (or a long line) in the window: look further
    except OSError:
        return ""


REFLOG_READ = 200  # entries `git reflog` is asked for when there is no logs/HEAD file


# Entries that leave HEAD where it is: unstaging and the advised stash, `git checkout B`
# while on B, `git checkout -B B` with no start point.
_NOOP = re.compile(r"reset: moving to HEAD|checkout: moving from (.+) to \1|branch: Reset to HEAD")


def _reflog_tip_from_git(wpath: str) -> str:
    """_head_reflog_tip through `git reflog`, which gives each entry's new commit but not its
    old one: the newest entry that moved HEAD, as the logs/HEAD reader decides. An entry is
    passed over when it names the same commit as the one before it, or when its subject is one
    git writes for a move to where HEAD already is (after another checkout moved the branch,
    that commit differs from the entry before it). A reset to the same commit spelled another
    way (`git reset @`) is not known without the old commit, so it counts as a move."""
    last = ["reflog", "show", "--no-show-signature", f"-n{REFLOG_READ}"]
    raw = _git_ok(wpath, *last, "--format=%H%x00%gs", "HEAD")
    entries = [ln.partition("\0")[::2] for ln in lines_of(raw or "")]
    for n, (tip, subject) in enumerate(entries):
        older = entries[n + 1][0] if n + 1 < len(entries) else None
        if tip != older and not _NOOP.fullmatch(subject):
            return tip if _SHA.fullmatch(tip) else ""
    return ""


def _last_move(chunk: bytes, whole: bool) -> str | None:
    """The newest reflog entry in CHUNK that moved HEAD, "" for a non-SHA, None if none seen.

    `git reset` to the same commit (unstaging, or the advised stash) writes an entry whose old
    and new commits match, which says nothing about where HEAD came from."""
    # Split on LF only: git keeps \f, \x1c, U+2028 and the like inside a reflog message.
    lines = chunk.split(b"\n")
    if not whole:
        lines = lines[1:]  # the first line may be cut by the window
    for line in reversed(lines):
        parts = line.decode(errors="replace").split()
        if len(parts) >= 2 and parts[0] != parts[1]:
            return parts[1] if _SHA.fullmatch(parts[1]) else ""
    return None


def _paths(raw: str | None) -> set[str]:
    return {p for p in (raw or "").split("\0") if p}


UNSURE_CAP = 50  # paths past this many, each changed on top of both versions, count as stale
_REGULAR = ("100644", "100755")


def _versus(wpath: str, rev: str, index: bool, paths: list[str]) -> dict[str, tuple]:
    """Per path, (REV's mode, REV's blob, this version's mode, changed lines or None when
    binary) of the index (INDEX) or the files against commit REV; a missing or unmerged version
    has mode 000000.

    git compares the files after its clean filters and line-ending rules, as `git add` would."""
    cmd = ["diff-index", "--cached"] if index else ["diff"]
    raw = _git_ok(
        wpath, "--literal-pathspecs", *cmd, "--raw", "--numstat", "--no-abbrev",
        "--no-renames", "--no-ext-diff", "--no-textconv", "-z", rev, "--", *paths,
    )  # fmt: skip
    tokens, out, lines = (raw or "").split("\0"), {}, {}
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok.startswith(":") and i + 1 < len(tokens):  # raw: ":old new oldsha newsha S" path
            meta = tok[1:].split()
            if len(meta) == 5:
                out[tokens[i + 1]] = (meta[0], meta[2], meta[1])
            i += 2
            continue
        added, _, rest = tok.partition("\t")
        removed, _, path = rest.partition("\t")
        if path:
            lines[path] = (
                int(added) + int(removed) if added.isdigit() and removed.isdigit() else None
            )
        i += 1
    return {p: (*v, lines.get(p)) for p, v in out.items()}


def _undated(wpath: str, prev: str, head: str, paths: list[str], index: bool) -> set[str]:
    """PATHS whose version (the index's when INDEX, else the file's) matches neither commit and
    is not nearer the new one.

    A version holds the move's change when it differs from HEAD by fewer lines than from the old
    commit, as after a repair and a new edit, wherever that edit sits. A version missing, not a
    regular file, binary, mid-merge, with the move's mode change undone, or as near one commit as
    the other cannot be dated, so it counts as stale; the advised stash loses nothing."""
    if not paths:
        return set()
    before, after = _versus(wpath, prev, index, paths), _versus(wpath, head, index, paths)
    stale = set()
    for p in paths:
        if p not in before or p not in after:
            stale.add(p)  # unmerged, or gone from git's answer: cannot be dated
            continue
        old_mode, old_blob, mine, d_old = before[p]
        new_mode, new_blob, _, d_new = after[p]
        if mine not in _REGULAR:  # missing, unmerged, a link or a submodule
            stale.add(p)
        elif old_mode != new_mode and mine == old_mode:
            stale.add(p)  # the move's mode change is undone
        elif old_blob == new_blob:
            continue  # the move changed only the mode, which this version keeps
        elif d_old is None or d_new is None or d_new >= d_old:
            stale.add(p)
    return stale


BACK_SIMILAR = 0.5  # share of lines a file holds in common with the deleted version
BACK_TEXT_CAP = 1 << 20  # bytes compared line by line; a larger or binary file counts unless equal


def _deleted_back(wpath: str, prev: str, paths: list[str]) -> list[str]:
    """PATHS (untracked, deleted by the move) whose file is the deleted version, or a change made
    on top of it: equal to it, or a text file sharing most of its lines. A directory, or a fresh
    file that only took the name, is the session's own. A binary or large file that differs
    counts, as _undated counts one. Past UNSURE_CAP paths, every one counts."""
    if len(paths) > UNSURE_CAP:
        return paths
    out = []
    for p in paths:
        full = os.path.join(wpath, p)
        cmd = ["git", "--no-optional-locks", "-C", wpath, "cat-file", "blob", f"{prev}:{p}"]
        old = sp(cmd, raw=True)
        if old.returncode != 0:
            out.append(p)  # git cannot show it: count it, as a path git no longer lists
            continue
        try:
            now = (
                os.fsencode(os.readlink(full)) if os.path.islink(full) else Path(full).read_bytes()
            )
        except OSError:  # a directory (or a file gone again) is the session's own
            continue
        was = old.stdout
        if now == was:
            out.append(p)
            continue
        text = b"\0" not in now[:8000] and b"\0" not in was[:8000]
        if not text or max(len(now), len(was)) > BACK_TEXT_CAP:
            out.append(p)
            continue
        a, b = was.splitlines(), now.splitlines()  # no empty last "line" for both to share
        if difflib.SequenceMatcher(None, a, b, autojunk=False).ratio() >= BACK_SIMILAR:
            out.append(p)
    return out


def stale_index(wpath: str, branch: str | None, changes: list[str]) -> tuple[str, set[str]]:
    """Flag a worktree whose index still holds files its branch has moved past: the warning
    and the stale paths that hold no change of this session's (the old version as it was), or
    ("", set()).

    When another checkout updates the shared branch ref, this worktree's HEAD advances while its
    index and files stay at the old commit, so `git status` shows inverse staged diffs and a later
    `git add -A` would revert newer work. A path counts when the move changed it and the index
    or the file still holds the old version, or a change made on top of it (see _undated), or
    a file the move deleted is back on disk untracked (`git add -A` would restore it); edits
    elsewhere, staged or not, do not hide it. With no HEAD
    reflog nothing is flagged (an intended `git revert --no-commit` would look the same). An
    active worktree is flagged too: its session is the one about to run `git add -A`.
    """
    none = ("", set())
    if not changes:  # an untracked file can be one the move deleted
        return none
    if branch is None:
        branch = (_git_ok(wpath, "branch", "--show-current") or "").strip()
    if not branch:
        return none
    head = (_git_ok(wpath, "rev-parse", "--verify", "--quiet", "HEAD") or "").strip()
    prev = _head_reflog_tip(wpath)
    if not head or not prev or prev == head:
        return none
    # Read-only: `diff` renews the index it reads, so the caller lends a copy (index_copy).
    status = _git_ok(wpath, "diff", "--name-status", "--no-renames", "-z", prev, head) or ""
    tokens = status.split("\0")
    moved = {p for p in tokens[1::2] if p}
    if not moved:
        return none
    gone = [p for k, p in zip(tokens[::2], tokens[1::2], strict=False) if k == "D" and p]
    untracked = {unquote(ln[3:]) for ln in changes if ln.startswith("?? ")}
    back = _deleted_back(wpath, prev, [p for p in gone if p in untracked])

    # Whole-tree diffs intersected here: a pathspec per moved path can pass ARG_MAX.
    def differs(*args: str) -> set[str]:
        return moved & _paths(_git_ok(wpath, *args, "--name-only", "--no-renames", "-z"))

    # Old versions in the index, or in the files after the session unstaged them.
    index_head, files_head = differs("diff-index", "--cached", head), differs("diff", head)
    if not index_head and not files_head and not back:
        return none  # every moved path at HEAD, as after a repair: two diffs, not four
    index_prev, files_prev = differs("diff-index", "--cached", prev), differs("diff", prev)
    reverted = (index_head - index_prev) | (files_head - files_prev)
    # A file the move deleted, out of the index and back on disk: untracked, so no diff shows it.
    reverted.update(p for p in back if p in index_prev and p not in index_head)
    # A version that matches neither commit: the session changed the old one, or a repaired one.
    in_index = sorted((index_head & index_prev) - reverted)
    in_files = sorted((files_head & files_prev) - reverted - set(in_index))
    unsure = [(p, True) for p in in_index] + [(p, False) for p in in_files]
    reverted.update(p for p, _ in unsure[UNSURE_CAP:])
    unsure = unsure[:UNSURE_CAP]
    for side in (True, False):
        reverted |= _undated(wpath, prev, head, [p for p, s in unsure if s is side], side)
    if not reverted:
        return none
    tag = f"stale-{branch}-{prev[:12]}"
    # One step that loses nothing: the stash keeps staged, unstaged and untracked files, and
    # leaves the worktree at HEAD. The stash stack is shared by every worktree, so the advice
    # names the entry by its message, not stash@{n}. Getting work back replays only this
    # worktree's own changes (old commit to stash) onto the new files; a checkout from the
    # stash would bring back the old versions of the moved files.
    return (
        f"{STALE_INDEX}`{branch}` ({len(reverted)} file(s) still hold the version before the "
        "branch moved; do not run `git add -A`. Run "
        f"`git stash push -u -m {shlex.quote(tag)}`: it keeps every local change and leaves "
        "the files at HEAD. Its SHA is on the line "
        f"`git stash list --format='%H %gs'` prints for {tag}. Replay your own changes with "
        f'`git diff-tree -p -M --binary {prev[:12]} <sha> | git -C "$(git rev-parse '
        '--show-toplevel)" apply -3` (that replays the files; what was staged is `<sha>^2`), '
        "and compare untracked files with `git show <sha>^3:<path>` before copying any back; "
        "never `git stash pop` or `git checkout <sha> -- <path>`, which restore the old versions)"
    ), reverted - (index_head & index_prev) - (files_head & files_prev)


NULL_SHA = re.compile(r"0{40}|0{64}")


def staged_only(changes: list[str]) -> bool:
    """Every `git status --porcelain` line is a staged change with the file as staged: nothing
    unstaged, untracked or unmerged."""
    return bool(changes) and all(
        len(ln) > 3 and ln[0] in "MADRCT" and ln[1] == " " for ln in changes
    )


def alternate(path: str) -> str:
    """PATH as one entry of GIT_ALTERNATE_OBJECT_DIRECTORIES, whose entries a `:` separates;
    git reads an entry in double quotes with C escapes as one path."""
    if os.pathsep not in path and not path.startswith('"'):
        return path
    return '"' + path.replace("\\", "\\\\").replace('"', '\\"') + '"'


_PROMISOR = r"^(extensions\.partialclone|remote\..*\.(promisor|partialclonefilter))$"


def promisor(wpath: str) -> bool:
    """WPATH's repo may fetch objects on demand: a partial clone, as git tells one (a clone
    with --filter writes remote.<name>.promisor, not extensions.partialClone)."""
    found = _git_ok(wpath, "config", "--get-regexp", _PROMISOR)
    return bool(found and found.strip())


def scratch_objects(path: str, tmp: str) -> dict[str, str] | None:
    """The environment in which git reads PATH's objects and stores any it makes in TMP, a
    throwaway folder; None when git cannot say where PATH's objects are, and nothing to add when
    it does so already (read_only)."""
    if "GIT_OBJECT_DIRECTORY" in git_base_env():
        return {}
    objects = (_git_ok(path, "rev-parse", "--path-format=absolute", "--git-path", "objects")
               or "").strip()  # fmt: skip
    if not objects:
        return None
    own = os.path.join(tmp, "objects")
    os.mkdir(own)  # git will not create its object directory
    return {"GIT_OBJECT_DIRECTORY": own, "GIT_ALTERNATE_OBJECT_DIRECTORIES": alternate(objects)}


@contextlib.contextmanager
def index_copy(wpath: str) -> Generator[str]:
    """Git inside reads and writes a copy of WPATH's index, in the temp folder this yields.
    `write-tree` and `diff` renew the index they read, which would take index.lock and reset the
    idle clock last_activity reads. A split index would put its shared part in the real git
    folder, and could drop the one in use there; a hook could write anywhere. The copy keeps the
    index's own time: git reads a file again that was edited in the second the index was written."""
    with tempfile.TemporaryDirectory(prefix="techne-index-") as tmp:
        copy = os.path.join(tmp, "index")
        with contextlib.suppress(FileNotFoundError):
            shutil.copy2(os.path.join(gitdir_of(wpath), "index"), copy)
        settings = {"core.splitIndex": "false", "core.hooksPath": os.devnull}
        with git_env(settings, GIT_INDEX_FILE=copy):
            yield tmp


def index_tree(wpath: str) -> str:
    """The tree of WPATH's index, or "". Nothing in the repo is written: `write-tree` runs on a
    copy of the index and stores any tree object it makes in a throwaway object directory that
    borrows the repo's objects as an alternate."""
    gitdir = gitdir_of(wpath)
    if promisor(wpath):
        return ""  # write-tree could fetch a missing blob: a partial clone proves nothing
    if not gitdir:
        return ""
    try:
        with index_copy(wpath) as tmp:
            scratch = scratch_objects(wpath, tmp)
            if scratch is None or not os.path.exists(os.path.join(tmp, "index")):
                return ""
            proc = sp(["git", "-C", wpath, "write-tree"], env=scratch)
    except OSError:
        return ""
    tree = proc.stdout.strip()
    return tree if proc.returncode == 0 and _SHA.fullmatch(tree) else ""


HISTORY_CAP = 20000  # commits searched when the PR's own commits cannot be told apart
REFLOG_CAP = 500  # distinct commits an orphan's HEAD reflog may name before it proves nothing


# reflog_lost()'s answers other than a lost commit's name.
REFLOG_UNREAD, REFLOG_EMPTY, REFLOG_MANY, REFLOG_GONE = "?unread", "?empty", "?many", "?gone"
REFLOG_SAYS = {
    REFLOG_UNREAD: "its HEAD reflog, the last record of its deleted branch, cannot be read",
    REFLOG_EMPTY: "its HEAD reflog, the last record of its deleted branch, is empty",
    REFLOG_MANY: f"its HEAD reflog names over {REFLOG_CAP} commits, too many to check",
    REFLOG_GONE: "its HEAD reflog could not be checked against the PR (git rev-list failed: a "
    "commit it names may be pruned)",
}


def reflog_lost(wpath: str, pr_head: str, base: str, at_origin: Mapping[str, str]) -> str:
    """A commit WPATH's own HEAD reflog names that neither PR_HEAD, BASE nor any of
    lasting_names() reaches; "" when there is none;
    else one of REFLOG_SAYS's keys (unreadable, as reftable keeps it in its tables; empty; too
    many). An orphan's branch reflog went with its ref, so removing the worktree (which deletes
    this reflog) would lose such a commit, one reset away for one."""
    try:
        text = Path(gitdir_of(wpath), "logs", "HEAD").read_text(errors="replace")
    except (OSError, ValueError):
        return REFLOG_UNREAD
    shas: set[str] = set()
    for line in text.splitlines():
        shas.update(x for x in line.split()[:2] if _SHA.fullmatch(x) and not NULL_SHA.fullmatch(x))
        if len(shas) > REFLOG_CAP:
            return REFLOG_MANY
    if not shas:
        return REFLOG_EMPTY
    try:
        names = lasting_names(wpath, at_origin)
    except RuntimeError:
        return REFLOG_GONE
    left = _git_ok(
        wpath, "rev-list", "-n1", *sorted(shas), "--not", pr_head, *([base] if base else []), *names
    )
    return REFLOG_GONE if left is None else left.strip()  # rev-list fails on a missing object


KEPT_REFS = "refs/techne/removed/"


NO = {"false", "no", "off", "0", ""}  # what git reads as false


def in_full(name: str) -> str:
    """A ref as a refspec may shorten it, the way git completes it."""
    if name.startswith("refs/"):
        return name
    return f"refs/{'' if name.startswith(('heads/', 'tags/', 'remotes/')) else 'heads/'}{name}"


def written_by(refspec: str) -> str:
    """The ref here, or the pattern of them, that REFSPEC writes to, in full; "" when none."""
    _, colon, to = refspec.rpartition(":")  # `:mine` writes HEAD to `mine`; a `^...` has no colon
    return in_full(to) if colon and to else ""


def lands(refspec: str, ref: str) -> str:
    """The ref here to which REFSPEC writes origin's REF, or ""."""
    source, to = in_full(refspec.removeprefix("+").rpartition(":")[0]), written_by(refspec)
    before, star, after = source.partition("*")
    if not star:
        return to if source == ref else ""
    if len(ref) < len(source) - 1 or not (ref.startswith(before) and ref.endswith(after)):
        return ""
    return to.replace("*", ref[len(before) : len(ref) - len(after)], 1)


def refspecs(path: str, origin: bool) -> list[str]:
    """The fetch refspecs of ORIGIN, or else those of every other remote."""
    said = _git_ok(path, "config", "-z", "--get-regexp", r"^remote\..*\.fetch$") or ""
    entries = (entry.partition("\n") for entry in filter(None, said.split("\0")))
    return [spec for key, _, spec in entries if (key == "remote.origin.fetch") == origin]


def copies_of(branch: str, specs: list[str]) -> set[str]:
    """The refs here, but for refs/remotes/origin/BRANCH, that SPECS would write a BRANCH to."""
    return {lands(spec, f"refs/heads/{branch}") for spec in specs} - {"", on_origin(branch)}


def overwritten(path: str) -> list[str]:
    """The refs here, as patterns such as `refs/tags/*`, that a fetch of the user's own may move or
    drop: whatever a refspec of any remote writes to, and the tags where a prune takes them too."""
    asked = r"^(remote\..*\.(fetch|prunetags)|fetch\.prunetags)$"
    found = []
    for entry in (_git_ok(path, "config", "-z", "--get-regexp", asked) or "").split("\0"):
        key, valued, value = entry.partition("\n")
        if key.endswith("tags"):
            if not valued or value.lower() not in NO:
                found.append("refs/tags/*")
            continue
        if to := written_by(value):
            found.append(to)
    return found


def lasting_names(path: str, at_origin: Mapping[str, str], branch: str = "") -> list[str]:
    """For rev-list: what keeps a commit once BRANCH is gone, here and on origin. The one list of
    it, and only of what lasts through the user's own next `git fetch --prune`: the branches and
    the tags here that no fetch may move or drop, and the tips origin has now (AT_ORIGIN: the
    branches this clone has at the same tip). Those go by commit, not by name: a ref of origin's
    here may be old, an alias, or some other remote's. An alias here does not count, only what it
    leads to."""
    out, taken = [], overwritten(path)
    form = "--format=%(symref) %(refname)"
    for space, every in (("refs/heads/", "--branches"), ("refs/tags/", "--tags")):
        rows = (line.partition(" ") for line in lines_of(git(path, "for-each-ref", form, space)))
        leave = {ref.removeprefix(space) for target, _, ref in rows if target}
        leave |= {branch} if branch and space == "refs/heads/" else set()
        for to in taken:
            if to.startswith(space):
                leave.add(to.removeprefix(space))
            elif "*" in to and space.startswith(to.partition("*")[0]):
                leave.add("*")
        out += [*(f"--exclude={name}" for name in sorted(leave)), every]
    return out + sorted({sha for name, sha in at_origin.items() if name != branch})


def logged(path: str, gitdir: str, ref: str) -> set[str]:
    """Every commit that REF's reflog names. Its file in GITDIR gives the old and the new commit of
    each entry; git, asked when there is no file (reftable), the new ones."""
    name = ref
    if ref == "HEAD" and os.path.basename(os.path.dirname(gitdir)) == "worktrees":
        name = f"worktrees/{os.path.basename(gitdir)}/HEAD"  # as git finds it from PATH
    try:
        text = Path(gitdir, "logs", ref).read_text(errors="replace")
        words = [w for line in text.split("\n") for w in line.split(" ")[:2]]
    except FileNotFoundError:
        words = git(path, "reflog", "show", "--format=%H", name, "--").split()
    return {w for w in words if _SHA.fullmatch(w) and not NULL_SHA.fullmatch(w)}


def reftable(path: str) -> bool:
    """PATH's repo keeps refs and reflogs somewhere else than in files of its git directory."""
    form = _git_ok(path, "config", "--get", "extensions.refStorage") or "files"
    return form.strip().lower() != "files"  # `files://DIR` too: they are in DIR


def in_reflogs(path: str) -> set[str]:
    """Every commit that some reflog of a reftable repo keeps from git's gc: git tells the old
    commit of an entry there, but not which log it is in. Nothing in a repo whose reflogs are
    files, as logged() reads those in full."""
    if not reftable(path):
        return set()
    with git_env({}, GIT_NO_LAZY_FETCH="1"):
        return set(git(path, "rev-list", "--no-walk", "--ignore-missing", "--reflog").split())


def left_behind(path: str) -> set[str]:
    """Those of in_reflogs() that no entry leads to, so that logged() finds them in no log."""
    every = in_reflogs(path)
    return every - set(git(path, "reflog", "show", "--all", "--format=%H").split() if every else ())


def branch_log(path: str, ref: str) -> set[str]:
    """What the reflog of the branch REF names, nothing when there is no such branch."""
    # Not `show-ref --verify`: it fails the same way for no ref and for one whose commit is gone.
    if ref not in lines_of(git(path, "for-each-ref", "--format=%(refname)", ref)):
        return set()
    return logged(path, common_dir(path), ref)


_NAMED = re.compile(rb"[0-9a-f]{64}|[0-9a-f]{40}")  # what is no commit here, git passes over
OF_ONE_WORKTREE = ("refs/bisect/", "refs/rewritten/", "refs/worktree/")


def named_in(folder: str) -> set[str]:
    """Every commit id written in a file under FOLDER, but in its index and in the repositories of
    its submodules. Raises when one cannot be read."""

    def stop(exc: OSError) -> None:
        raise exc

    found = set()
    for at, folders, files in os.walk(folder, onerror=stop):
        if at == folder:
            folders[:] = [f for f in folders if f != "modules"]
            files = [f for f in files if f != "index"]
        for file in (os.path.join(at, f) for f in files):
            if os.path.isfile(file):  # no pipe
                found |= {sha.decode() for sha in _NAMED.findall(Path(file).read_bytes())}
    return found


def of_worktree(path: str, gitdir: str) -> set[str]:
    """Every commit that goes with the worktree record GITDIR of PATH's repo: whatever a file in
    it names, as all of it goes (reflogs, ORIG_HEAD and the like, its own refs, what a merge or a
    rebase set aside); and in a reftable repo, where those are in no file, what git says."""
    found = named_in(gitdir) | logged(path, gitdir, "HEAD")
    if reftable(path):
        form = "--format=%(objectname) %(refname)"
        for line in lines_of(git(gitdir, "for-each-ref", "--include-root-refs", form)):
            sha, _, ref = line.partition(" ")
            if not ref.startswith("refs/") or ref.startswith(OF_ONE_WORKTREE):
                found.add(sha)
    return {sha for sha in found if not NULL_SHA.fullmatch(sha)}


def unnamed(
    path: str, shas: set[str], also: Collection[str], at_origin: Mapping[str, str], branch: str = ""
) -> list[str]:
    """The newest of the commits SHAS that none of lasting_names() reaches, nor one of ALSO. One git
    has already dropped cannot be lost, and one that is not here yet is not fetched (a partial
    clone would ask origin for each pull request head it lacks, one by one)."""
    if not shas:
        return []
    with git_env({}, GIT_NO_LAZY_FETCH="1"):
        out = git(
            path, "rev-list", "--ignore-missing", "--parents", *sorted(shas), "--not",
            *sorted(also), *lasting_names(path, at_origin, branch),
        )  # fmt: skip
    rows = [line.split() for line in out.splitlines()]
    older = {parent for row in rows for parent in row[1:]}
    return [row[0] for row in rows if row[0] not in older]


def only_logged(
    path: str, item: Item, heads: Collection[str], at_origin: Mapping[str, str]
) -> list[str]:
    """The newest of the commits that nothing but what goes with ITEM names: the reflog of its
    branch, and what of_worktree() finds. A reset, an amend or a rebase leaves such commits. A
    commit that one of HEADS reaches is on GitHub too: a plain `git fetch` leaves every branch
    origin had in FETCH_HEAD. Raises when git cannot tell."""
    branch = item.name if item.kind != "worktree" else item.branch
    ref = f"refs/{'remotes/origin' if item.kind == 'remote-branch' else 'heads'}/{branch}"
    found = of_worktree(path, gitdir_of(item.path)) if item.kind == "worktree" else set()
    if branch:
        found |= branch_log(path, ref)
    if item.kind == "remote-branch":
        # Another remote may be the same repository by another URL: its next prune drops these.
        for copy in copies_of(branch, refspecs(path, origin=False)):
            tip = _git_ok(path, "rev-parse", "--verify", "--quiet", f"{copy}^{{commit}}") or ""
            found |= {*tip.split(), *branch_log(path, copy)}
    # Its log may hold any of these, and one too many saved is no harm.
    return unnamed(path, found | in_reflogs(path), heads, at_origin, branch)


def keep_commits(repo: Repo, item: Item) -> str:
    """Before ITEM goes, one ref holds what only_logged() finds: git would otherwise drop it. The
    words for the report say which and how to get it back, "" when there is nothing. ITEM stays
    when that fails."""
    try:
        tips = only_logged(repo.path, item, repo.heads, repo.at_origin)
        for to in overwritten(repo.path) if tips else ():
            if KEPT_REFS.startswith(to.partition("*")[0]) or to.startswith(KEPT_REFS):
                raise RuntimeError(f"a fetch here may drop {KEPT_REFS} too, by the refspec to {to}")
        return save_commits(repo, item, tips) if tips else ""
    except (RuntimeError, OSError, ValueError) as exc:
        if over_deadline():
            raise
        why = "it stays: the commits that no branch or tag names cannot be saved"
        raise NeedsHand(f"{why} ({exc})") from None


def save_commits(repo: Repo, item: Item, tips: list[str]) -> str:
    """Puts TIPS, newest first, under a ref as the parents of one commit that has the first one's
    files, and reads that back. The ref names the repo, the branch and the day, is no branch, and
    nothing here ever deletes it. One that holds them already (from a removal that then failed, or
    of the worktree before its branch) serves again."""
    path = repo.path
    name = (item.branch if item.kind == "worktree" else item.name) or "detached"
    known = git(path, "for-each-ref", "--format=%(refname)", f"--contains={tips[0]}", KEPT_REFS)
    ref = next((r for r in lines_of(known) if not git(path, "rev-list", *tips, "--not", r)), "")
    if not ref:
        said = f"What only the reflogs of {item.kind} {printable(item.name)} named at its removal"
        me = {
            f"GIT_{who}_{what}": "techne"
            for who in ("AUTHOR", "COMMITTER")
            for what in ("NAME", "EMAIL")
        }
        parents = [word for tip in tips for word in ("-p", tip)]
        with git_env({}, **me):
            kept = git(path, "commit-tree", "-m", said, *parents, f"{tips[0]}^{{tree}}").strip()
        where = re.sub(r"[^\w-]+", "-", repo.name).strip("-") or "repo"
        ref = f"{KEPT_REFS}{where}/{name}/{datetime.now():%Y-%m-%d}-{kept[:12]}"
        git(path, "update-ref", ref, kept)
        if git(path, "rev-list", *tips, "--not", ref):
            raise RuntimeError(f"`{ref}` does not hold them")
    # With the commit's id, as two items of one run can have one name, and `back` can be a branch.
    back = f"back-{git(path, 'rev-parse', ref)[:12]}/{name}"
    back = shlex.join(["git", "-C", path, "branch", back, ref])
    said = _git_ok(path, "log", "-1", "--no-show-signature", "--format=%s", tips[0]) or ""
    subject = printable(said.strip()[:60])
    return (
        f"; saved {len(tips)} commit(s) that no branch or tag named, such as {tips[0][:12]} "
        f"({subject}); `{back}` brings them back"
    )


def root_ref(wpath: str, name: str) -> str:
    """The commit that NAME, a ref beside HEAD, names in this worktree, or ""."""
    return (_git_ok(wpath, "rev-parse", "--verify", "--quiet", name) or "").strip()


def in_progress(gitdir: str) -> bool:
    """The worktree of the record GITDIR is stopped in one of IN_PROGRESS."""
    files = any(os.path.exists(os.path.join(gitdir, f)) for f in IN_PROGRESS)
    return files or any(root_ref(gitdir, name) for name in MIDWAY_REFS)


def own_refs(wpath: str) -> str:
    """The first ref that belongs to this worktree alone, or why it is not known."""
    readable_refs(gitdir_of(wpath))
    names = _git_ok(wpath, "for-each-ref", "--format=%(refname)", *OF_ONE_WORKTREE)
    return "git cannot list them" if names is None else printable(names.partition("\n")[0])


def has_submodule(wpath: str) -> bool:
    """WPATH holds what git calls a submodule when it refuses `worktree remove` without --force:
    a `modules/` folder in its git directory, or a gitlink whose folder holds a `.git`. True
    when the index cannot be read (a wrong False would detach HEAD on every run)."""
    if os.path.isdir(os.path.join(gitdir_of(wpath), "modules")):
        return True
    staged = _git_ok(wpath, "ls-files", "--stage", "-z")
    if staged is None:
        return True
    for entry in staged.split("\0"):
        meta, _, path = entry.partition("\t")
        if meta.startswith("160000 ") and populated(os.path.join(wpath, path)):
            return True
    return False


def populated(folder: str) -> bool:
    """FOLDER holds a submodule as git counts one: its `.git` is a git directory, or a file
    whose `gitdir:` line leads to one."""
    dot_git = os.path.join(folder, ".git")
    if os.path.isdir(dot_git):
        return True
    try:
        line = Path(dot_git).read_text(errors="surrogateescape").strip()
    except (OSError, ValueError):
        return False
    target = line.removeprefix("gitdir:").strip() if line.startswith("gitdir:") else ""
    return bool(target) and os.path.isdir(os.path.join(folder, target))


def index_commit(
    wpath: str, head: str, pr_head: str, base: str, at_origin: Mapping[str, str]
) -> str:
    """The commit in the merged PR's history whose tree is this worktree's index, or "". The
    history is PR_HEAD's commits that BASE (the default branch) lacks, plus the commits where
    they leave it; with no BASE, or a PR head BASE already holds, all of PR_HEAD's history.
    HEAD must be in PR_HEAD's history too; when the branch ref is gone (HEAD ""), the commit
    the worktree's HEAD reflog last moved to stands in for it, and every commit that reflog
    names must stay reachable (AT_ORIGIN: see lasting_names), since removing the worktree deletes
    it, the last record of the branch's own commits. With nothing unstaged
    or untracked, such a worktree holds nothing the PR lacks. Reads only: a PR head the clone
    lacks proves nothing."""
    if not pr_head or not has_object(wpath, pr_head):
        return ""
    anchor = head or _head_reflog_tip(wpath)
    if not anchor or not is_ancestor(wpath, anchor, pr_head):
        return ""
    # An orphan's branch reflog went with its ref: its HEAD reflog, which removal deletes, is
    # the last record of the branch's own commits. (Every removal also saves what only the reflogs
    # name, keep_commits(); a commit an orphan's PR lacks is a reason to look first.)
    if not head and reflog_lost(wpath, pr_head, base, at_origin):
        return ""
    if has_submodule(wpath):
        return ""  # git refuses to remove such a worktree without --force
    tree = index_tree(wpath)
    if not tree:
        return ""
    base_sha = (
        (_git_ok(wpath, "rev-parse", "--verify", "--quiet", base) or "").strip() if base else ""
    )
    key = (gitdir_of(wpath).rsplit("/worktrees/", 1)[0], tree, pr_head, base_sha)
    if key in _proofs:
        return _proofs[key]
    span = [pr_head]  # a fast-forward merge: the PR's commits are BASE's own, all of them
    if base and not is_ancestor(wpath, pr_head, base):  # squash or rebase merge
        span = ["--boundary", pr_head, "--not", base]
    elif base:  # a merge commit: the PR's commits are those its first parent lacks
        line = _git_ok(wpath, "rev-list", "--first-parent", "--ancestry-path", f"{pr_head}..{base}")
        merge = (line or "").split()[-1:]
        if (
            merge
            and is_ancestor(wpath, pr_head, f"{merge[0]}^2")
            and not is_ancestor(wpath, pr_head, f"{merge[0]}^1")
        ):
            span = ["--boundary", pr_head, "--not", f"{merge[0]}^1"]
    if span == [pr_head]:  # a whole history: bounded, and a tree past the cap proves nothing
        span = [f"--max-count={HISTORY_CAP}", pr_head]
    log = _git_ok(wpath, "log", "--no-show-signature", "--format=%H %T", *span, "--")
    if log is None:
        return ""  # git failed: decide again next time
    found = next(
        (sha for sha, _, t in (ln.partition(" ") for ln in log.splitlines()) if t == tree), ""
    )
    _proofs[key] = found
    return found


# One survey and its removals search a PR's history once per index tree: the answer depends
# only on the repository, the tree, the PR head and the default branch's commit.
_proofs: dict[tuple[str, str, str, str], str] = {}


UNREADABLE_REPO = "(cannot read the repository)"
IN_USE_UNKNOWN = "cannot read which worktrees use its branch"


def branches_in_use(
    path: str, trees: list[dict[str, str]] | None = None
) -> dict[str, list[str]] | None:
    """Each branch ref that a worktree of PATH's repo, the main checkout included, has checked
    out, is rebasing (`--update-refs` targets too) or bisecting, with those worktrees' paths:
    deleting one would leave them on a branch that is gone. `update-ref -d`, which removal
    needs for its compare-and-delete, checks none of this. None when git cannot say, which
    holds every branch."""
    try:
        trees = worktrees(path) if trees is None else trees
    except RuntimeError:
        return None
    common = (_git_ok(path, "rev-parse", "--git-common-dir") or "").strip()
    if not common or not trees:
        return None
    use: dict[str, list[str]] = {}
    for t in trees:
        if "branch" in t:
            use.setdefault(t["branch"], []).append(t["worktree"])
    # A worktree as `git worktree list` spells it, found from any spelling of its path.
    listed = {os.path.realpath(t["worktree"]): t["worktree"] for t in trees}
    common_dir = Path(path, common)
    for gitdir in (common_dir, *sorted(common_dir.glob("worktrees/*"))):
        if gitdir == common_dir:
            where = trees[0]["worktree"]
        else:
            where = gitdir_target(str(gitdir)) or str(gitdir)
            where = listed.get(where, where)
        refs = []
        for name in ("rebase-merge/head-name", "rebase-apply/head-name"):
            try:
                refs.append(Path(gitdir, name).read_text(errors="replace").rstrip("\n"))
            except OSError:
                pass
        try:  # `git rebase --update-refs`: blocks of ref, old commit, new commit
            todo = Path(gitdir, "rebase-merge", "update-refs").read_text(errors="replace")
            refs += [ln for ln in lines_of(todo) if ln.startswith("refs/")]
        except OSError:
            pass
        try:  # the branch name a bisect started from, or a commit when it was detached
            started = Path(gitdir, "BISECT_START").read_text(errors="surrogateescape")
            refs.append("refs/heads/" + started.rstrip("\n"))
        except OSError:
            pass
        for ref in refs:
            if ref.startswith("refs/heads/") and where not in use.get(ref, []):
                use.setdefault(ref, []).append(where)
    return use


def users_of(use: dict[str, list[str]] | None, ref: str, path: str) -> list[str]:
    """The worktrees in USE (branches_in_use) that hold REF, as paths relative to PATH."""
    if use is None:
        return [UNREADABLE_REPO]
    main = os.path.realpath(path)
    return [
        "the main checkout" if os.path.realpath(u) == main else os.path.relpath(u, path)
        for u in use.get(ref, [])
    ]


@dataclass
class Hold:
    """What worktree_blockers found: the holds, and the commit whose tree a staged-only index
    matches inside the merged PR (proof), which makes those staged changes no hold."""

    blockers: list[str]
    proof: str = ""
    head: str = ""  # the commit HEAD named when the proof was made ("" when it names none)


# Settings under which `status` misses a file: a repo copied from Windows still says that `BASE`
# and `base` are one, and a watcher or a cache may not have seen an edit.
PLAIN = {
    "core.ignoreCase": "false",
    "core.fsmonitor": "false",
    "core.untrackedCache": "false",
}


def worktree_blockers(
    wpath: str,
    others: list[str],
    busy: list[str] | None,
    branch: str | None = None,
    pr_number: int = 0,
    pr_head: str = "",
    base: str = "",
    look: bool = True,
    current: bool = True,
    at_origin: Mapping[str, str] | None = None,
) -> Hold:
    """Why a worktree must not be removed now (empty when nothing holds it), and the proof that
    a staged-only index is a stale one when the merged PR (PR_NUMBER at PR_HEAD) holds it.
    BASE is the default branch. Without LOOK the build folders are not looked through, which is
    for a worktree nobody would remove anyway. Unless BASE is CURRENT, the default branch as
    origin has it now, a copy of one of its files proves nothing: origin may have dropped it.
    AT_ORIGIN is for lasting_names(); without it no branch of origin keeps a commit."""
    at_origin = at_origin or {}
    # Every git call below would read some other repository.
    if not own_gitdir(wpath):
        return Hold([NOT_OWN_GITDIR])
    if others and of_another_clone(wpath, others[0]):
        return Hold([OTHER_CLONE])
    if os.path.realpath(wpath) != os.path.abspath(wpath):
        return Hold([LINKED])
    # Explicit flags: a user's status.showUntrackedFiles=no must not hide work.
    # Quoted paths, whatever the user's core.quotePath: a raw byte would stop the whole repo.
    with git_env(PLAIN):
        status = sp(
            ["git", "--no-optional-locks", "-C", wpath, "-c", "core.quotePath=true",
             "status", "--porcelain", "--untracked-files=all", "--ignored=matching"],
            raw=True,  # a warning names a folder in its own bytes, UTF-8 or not
        )  # fmt: skip
    if status.returncode != 0:
        raise RuntimeError(f"git status in {wpath}: {printable(os.fsdecode(status.stderr))}")
    lines = os.fsdecode(status.stdout).splitlines()
    # A folder it may not read, for one: git says so, goes on and exits 0.
    warned = os.fsdecode(status.stderr).strip().splitlines()[:1]
    changes = [ln for ln in lines if not ln.startswith("!!")]
    kept = []
    for ln in lines:
        if ln.startswith("!!"):
            if not regenerable(ln[3:].strip(), wpath):
                kept.append(ln[3:].strip())
    hidden = unlike_index(wpath, told=True)
    behind = filtered(wpath)
    own = own_refs(wpath)
    nested = [o for o in others if o.startswith(wpath + os.sep)]
    gitdir = gitdir_of(wpath)
    midway = bool(gitdir) and in_progress(gitdir)
    ignored = [ln[3:].strip() for ln in lines if ln.startswith("!!")]
    last = last_activity(wpath, ignored)
    idle = IDLE_SECONDS if last is None else time.time() - last
    proof, differs, head = "", "", ""
    if pr_head and staged_only(changes):
        head = (_git_ok(wpath, "rev-parse", "--verify", "--quiet", "HEAD") or "").strip()
        # HEAD names a branch that resolves to nothing: the ref was deleted under this worktree.
        named = (_git_ok(wpath, "symbolic-ref", "--quiet", "HEAD") or "").strip()
        orphan = not head and bool(named)
        if head or orphan:
            proof = index_commit(wpath, head, pr_head, base, at_origin)
        if not proof and orphan and has_object(wpath, pr_head):
            # Say why: the index shows as all new files, so "N uncommitted" would mislead.
            lost = reflog_lost(wpath, pr_head, base, at_origin)
            names = _paths(_git_ok(wpath, "diff-index", "--cached", "--name-only", "-z", pr_head))
            reasons = []
            if lost in REFLOG_SAYS:
                reasons.append(REFLOG_SAYS[lost])
            elif lost:
                reasons.append(
                    f"its HEAD reflog names commit {lost[:12]}, which neither PR #{pr_number} "
                    "nor the default branch holds; removing it would lose that commit"
                )
            if has_submodule(wpath):
                reasons.append("it holds a submodule, which git will not remove without --force")
            if not reasons:
                reasons.append(
                    "no proof that removing it loses nothing: "
                    + (
                        f"its index differs from PR #{pr_number}'s head in {len(names)} file(s)"
                        if names
                        else "its HEAD reflog or index could not be checked against the PR"
                    )
                )
            differs = "; ".join(reasons)
    stale, counted = "", set[str]()
    if not proof:
        with index_copy(wpath):
            stale, counted = stale_index(wpath, branch, changes)
    if stale:  # the stale paths are counted once, in the warning; the rest is this session's
        changes = [ln for ln in changes if not {unquote(x) for x in ln[3:].split(" -> ")} & counted]
    if proof or differs:
        changes = []  # staged only: proven, or counted against the PR head
    blockers = [
        differs,
        f"{ACTIVITY_UNKNOWN} (over {ACTIVITY_FILE_CAP}) to tell whether it was used recently"
        if last is None
        else "",
        stale,
        f"{len(changes)}{UNCOMMITTED}" if changes else "",
        f"ignored files that are not build output: {', '.join(kept[:3])}" if kept else "",
        f"git status warned: {printable(warned[0])}" if warned else "",
        f"a change git was told to hide: {hidden}" if hidden else "",
        f"a clean filter may hide a change in {behind}" if behind else "",
        f"refs of its own, which go with it: {own}" if own else "",
        f"{len(nested)} worktree(s) inside it" if nested else "",
        IN_PROGRESS_HOLD if midway else "",
        f"a merge set edits aside (`git stash apply {AUTOSTASH}` brings them back)"
        if root_ref(wpath, AUTOSTASH)
        else "",
        BUSY_UNKNOWN if busy is None else "",
        BUSY_LIVE if busy and any(c == wpath or c.startswith(wpath + os.sep) for c in busy) else "",
        f"{ACTIVE_PREFIX}{int(idle // 60)} min ago" if idle < IDLE_SECONDS else "",
    ]
    blockers = [b for b in blockers if b]
    if look and not blockers:  # the slow question, so only when nothing else holds it
        found, unknown = hand_made(wpath, ignored, base if current else "")
        if found or unknown:
            blockers = [f"ignored files that are not build output: {found}" if found else unknown]
    if look and not blockers:
        unlike = unlike_index(wpath)
        blockers = [f"a change that git status does not show: {unlike}"] if unlike else []
    if look and not blockers and has_submodule(wpath):  # its own commits are in no pull request
        blockers = [SUBMODULE + BY_FORCE]
    if look and not blockers:
        inside = hidden_git(wpath, ignored)
        blockers = [f"a `.git` inside it that git status does not show: {inside}"] if inside else []
    return Hold(blockers, proof, head)


def transient(blockers: list[str]) -> bool:
    """True when a hold clears by itself: a session working in it, or no way to tell."""
    return any(b in (BUSY_UNKNOWN, BUSY_LIVE) or b.startswith(ACTIVE_PREFIX) for b in blockers)


UNRESUMABLE = "not resumable from the branch: its IMPL.md is unchanged since it left "


def resume_gap(wpath: str, branch: str, base: str, blockers: list[str], merged: bool) -> str:
    """Uncommitted work in an idle worktree whose IMPL.md never said what the branch is for.

    A fresh session there, after a restart, has only the diff to go on. Empty when nobody
    is or may be at work in it, it is clean, it is detached, its PR merged (the work is
    finished), the repo keeps no IMPL.md, or git cannot tell.
    """
    dirty = any(b.endswith(UNCOMMITTED) or b.startswith(STALE_INDEX) for b in blockers)
    unsure = any(b.startswith(ACTIVITY_UNKNOWN) for b in blockers)
    if not branch or merged or not dirty or unsure or transient(blockers):
        return ""
    shown = base.removeprefix("refs/remotes/")
    return UNRESUMABLE + shown if impl_matches(wpath, base) is True else ""


MOVED = "origin moved since the last fetch"


def on_origin_now(path: str) -> dict[str, str]:
    """Each branch origin has, and its tip. Stores nothing; raises when origin does not answer."""
    asked = sp(["git", "-C", path, "ls-remote", "--heads", "origin"], limit=CALL_TIMEOUT)
    if asked.returncode != 0:
        raise RuntimeError(f"git ls-remote in {path}: {asked.stderr.strip()}")
    rows = (line.split("\t", 1) for line in lines_of(asked.stdout))
    return {ref.removeprefix("refs/heads/"): sha for sha, ref in rows}


def last_fetched(path: str) -> tuple[dict[str, str], dict[str, str]]:
    """Each branch of origin as this clone knows it, and its tip; then the same for the aliases
    (`git symbolic-ref`) that stand among them, but for HEAD."""
    known, aliases = {}, {}
    form = "--format=%(refname:lstrip=3) %(objectname) %(symref)"
    for line in lines_of(git(path, "for-each-ref", form, on_origin(""))):
        branch, sha, alias = line.split(" ")
        (aliases if alias else known)[branch] = sha
    aliases.pop("HEAD", None)
    known.pop("HEAD", None)
    return known, aliases


# A fetch that drops the name of no commit, whatever the user's settings say. No prune, here or in
# a submodule: it would delete the reflog of a branch GitHub deleted, often the last record of a
# commit that was force-pushed away. (With `fetch.pruneTags` git would fetch every tag again, and
# fail on one that differs.) A branch that moves gets a reflog, even where the user keeps none, and
# FETCH_HEAD keeps what a fetch by hand put there. No maintenance: it would drop the record of a
# folder that is gone for three months, merged or not (gc.worktreePruneExpire). And it writes to no
# ref but those of origin's branches: a refspec of the user's may force a tag or a branch here to
# where origin has it, and a tag has no reflog.
FETCH = (
    "-c", "maintenance.auto=false", "-c", "gc.auto=0", "-c", "core.logAllRefUpdates=always",
    "fetch", "--quiet", "--no-prune", "--no-prune-tags", "--no-recurse-submodules",
    "--no-write-fetch-head", "--no-tags", "--refmap=", "origin",
)  # fmt: skip


def fetch_origin(path: str, there: dict[str, str]) -> dict[str, list[str]]:
    """Bring PATH up to THERE, the branches origin has. git cannot store a new `x/y` beside the
    old ref of an `x` that is gone from origin, nor the reverse, and then fails although it stored
    the rest: returned as {x: [x/y]}. Any other failure raises, as Away when origin was too slow or
    does not answer any more."""
    every = (_git_ok(path, "config", "-z", "--get-all", "remote.origin.fetch") or "").split("\0")
    ours = [s for s in every if s.startswith("^") or written_by(s).startswith(on_origin(""))]
    if not any(map(written_by, ours)):
        raise RuntimeError(f"no fetch in {path} writes origin's branches to {on_origin('*')}")
    with asking():
        done = sp(["git", "-C", path, *FETCH, *ours])
    if done.returncode == 0:
        return {}
    known, aliases = last_fetched(path)
    new = sorted(there.keys() - known.keys())
    blocked = {
        old: [n for n in new if n.startswith(f"{old}/") or old.startswith(f"{n}/")]
        for old in sorted((known.keys() | aliases.keys()) - there.keys())
    }
    blocked = {old: names for old, names in blocked.items() if names}
    if not blocked:
        with asking():
            on_origin_now(path)
        raise RuntimeError(f"git fetch in {path}: {done.stderr.strip() or done.returncode}")
    return blocked


def in_the_way(
    path: str,
    old: str,
    names: list[str],
    tip: str,
    prs: PRs,
    at_origin: Mapping[str, str],
    doubt: str,
) -> Item:
    """The report's line for the ref of OLD, at TIP, that keeps the branches NAMES out."""
    ref = on_origin(old)
    also = {*prs.heads, f"--glob={KEPT_REFS}"}
    first = keep_first(
        lambda: unnamed(path, {tip} | branch_log(path, ref) | left_behind(path), also, at_origin),
        "it",
        doubt,
    )
    new = ", ".join(f"`{n}`" for n in names[:3]) + (" and more" if len(names) > 3 else "")
    drop = shlex.join(["git", "-C", path, "update-ref", "--no-deref", "-d", ref, tip])
    reason = f"gone from origin, and its ref here keeps git from fetching {new}"
    reason += f"{first}; `{drop}` drops it"
    return Item("old-ref", f"origin/{old}", "review", reason, sha=tip, left="held")


def keep_first(find: Callable[[], list[str]], what: str, doubt: str) -> str:
    """How to keep the commits that FIND finds, which only WHAT still names; "" when there is
    none. DOUBT is why a branch may have them all the same. A damaged one must not hide the repo."""
    try:
        last = find()
    except (RuntimeError, OSError, ValueError):
        return "; git cannot read every commit it names, so leave it until that is known"
    if not last:
        return ""
    each = " for each" if len(last) > 1 else ""
    shas = ", ".join(sha[:12] for sha in last)
    return f"; only {what} still names {shas}: first `git branch NAME COMMIT`{each}{doubt}"


def doubts(path: str, moved: set[str]) -> str:
    """Why a commit that no lasting name reaches may be on a branch somewhere all the same."""
    why = [f"{MOVED}, so a branch there may have it too"] if moved else []
    if others := [r for r in git(path, "remote").splitlines() if r != "origin"]:
        why.append(f"nobody asked {', '.join(map(printable, others))}")
    if taken := [to for to in overwritten(path) if to.startswith(("refs/*", "refs/h", "refs/t"))]:
        why.append(f"a fetch here may move or drop {', '.join(map(printable, taken))}")
    return f" ({'; '.join(why)})" if why else ""


def hold_moved(items: list[Item], moved: set[str]) -> None:
    """Take back each `remove` that a branch in MOVED could change. A merged PR whose head is
    the tip stands by itself (GitHub was just asked); being inside the default branch does not,
    nor does an orphan's or a stale index's proof, which counts what any remote branch holds.
    A build folder's proof was already made without the default branch if that moved."""
    for item in items:
        if item.group != "remove":
            continue
        if item.kind == "remote-branch":
            rests = item.name in moved
        else:
            by_itself = (
                item.auto and ORPHANED not in item.reason and "stale index" not in item.reason
            )
            rests = bool(moved) and not by_itself
        if rests:
            item.group, item.auto = "review", False
            item.reason += f"; {MOVED}"


def leftover(after: str, pr: dict | None, hold: list[str]) -> str:
    """Item.left for a branch or worktree: `after` is its group with its holds applied.

    A lasting hold (changes, kept ignored files) is reported even when a session is also at
    work in it; only holds that all clear by themselves are left out.
    """
    lasting = [b for b in hold if not transient([b])]
    if hold and not lasting:
        return ""  # only a session at work: a later run decides
    if pr and pr["state"] == "CLOSED":
        return "closed"
    finished = bool(pr and pr["state"] == "MERGED")  # only a merged PR leaves something behind
    return "held" if finished and after == "review" else ""


# Never removed here, whatever its branch says: git calls a record prunable when nothing stands at
# its path, and the folder may have been moved with its work in it, or the whole repo renamed. A
# leftover record costs nothing.
GONE = (
    "directory is gone; if it was moved, `git worktree repair NEW_FOLDER`, run from the repo, "
    "links it again; only if you deleted it, `git worktree remove OLD_FOLDER` drops that one "
    "record"
)
NO_DOT_GIT = (
    "its folder stands without its `.git`; `git worktree repair FOLDER` writes that again, or "
    "delete the folder if nothing in it matters"
)


def records_of(path: str, wpath: str) -> list[str]:
    """The git directories of PATH's repo whose record names the folder WPATH."""
    here = os.path.realpath(wpath)
    dirs = [str(d) for d in sorted(Path(common_dir(path)).glob("worktrees/*"))]
    return [d for d in dirs if gitdir_target(d) == here]


def staged_in(gitdir: str) -> str:
    """What to say of files staged in the record GITDIR of a gone worktree, whose index is the
    last to name what is in them; "" when there are none. They are looked for against the commit
    its HEAD last moved to, and against HEAD, which another checkout may have moved or deleted:
    what is as in either is in a commit."""
    index = ("diff-index", "--cached", "--name-only", "--no-renames", "--diff-filter=d", "-z")
    tips = [tip for tip in (_head_reflog_tip(gitdir), "HEAD") if tip]
    told = [out for tip in tips if (out := _git_ok(gitdir, *index, tip, "--")) is not None]
    if not told:
        return "git cannot tell whether files are staged in it, so leave it until that is known"
    names = sorted(set.intersection(*map(_paths, told)))
    if not names:
        return ""
    out = ["git", f"--git-dir={gitdir}", "--work-tree=EMPTY_FOLDER", "checkout-index", "--all"]
    both = ""
    if _git_ok(gitdir, "ls-files", "--unmerged", "-z") != "":  # those the first command passes over
        both = (
            f", and `{shlex.join([*out, '--stage=all', '--temp'])}` each version of those in "
            "conflict, under the names it prints"
        )
    out.append("--ignore-skip-worktree-bits")  # what a sparse checkout leaves out
    return (
        f"it holds {len(names)} staged file(s), such as {printable(names[0])}, and they go with "
        f"it: first `{shlex.join(out)}` writes its files to a folder you made{both}"
    )


def goes_along(path: str, wpath: str) -> str:
    """What else than commits goes with the record of the gone worktree WPATH, as blockers() asks
    of one that stands: git drops the record without a word of any of it."""
    said = []
    for gitdir in records_of(path, wpath):
        said.append(staged_in(gitdir))
        if os.path.isdir(modules := os.path.join(gitdir, "modules")):
            said.append(f"a submodule's repository goes with it: look in `{modules}` first")
        if in_progress(gitdir):
            said.append(f"{IN_PROGRESS_HOLD}, and its state goes with it")
    return "".join(f"; {s}" for s in said if s)


def only_recorded(
    path: str, wpath: str, head: str, ref: str, heads: Collection[str], at_origin: Mapping[str, str]
) -> list[str]:
    """The newest of the commits only the record of the gone worktree WPATH, at HEAD, names. What
    the reflog of its branch REF has too is not lost with the record, nor what one of HEADS
    reaches, see only_logged()."""
    found = {head} - {""}
    for gitdir in records_of(path, wpath):
        found |= of_worktree(path, gitdir) | left_behind(path)
    also = {*branch_log(path, ref), *heads, f"--glob={KEPT_REFS}"}
    return unnamed(path, found, also, at_origin)


def collect(
    name: str, path: str, slug: str, me: str, prs: PRs, repo: Repo | None = None,
    fetch: bool = True,
) -> list[Item]:  # fmt: skip
    """Survey one repo. REPO, when given, keeps the default branch that execute() uses again.
    Without FETCH nothing in the repo is written, see --no-fetch."""
    items: list[Item] = []
    if not fetch and promisor(path):
        raise RuntimeError("a partial clone cannot be surveyed with --no-fetch: reading may fetch")
    check_refs(path)  # before origin is asked: a damaged repo is no origin that does not answer
    with asking():
        there, default = on_origin_now(path), default_branch(slug)
    (known, aliases), blocked = last_fetched(path), {}
    if both := sorted(aliases.keys() & there.keys()):
        ref = on_origin(both[0])
        drop = shlex.join(["git", "-C", path, "symbolic-ref", "--delete", ref])
        raise RuntimeError(
            f"`{ref}` is an alias here, and origin has a branch of that name: a fetch or a delete "
            f"of it would change what the alias leads to; `{drop}` drops the alias alone"
        )
    if fetch and not there.items() <= known.items():  # else there is nothing to fetch
        blocked = fetch_origin(path, there)
        known, aliases = last_fetched(path)
    # Nothing here prunes, so a branch that is gone from origin keeps its ref. It is nobody's to
    # look at. Nor does it keep a commit, and neither does one that moved (lasting_names).
    at_origin = {b: sha for b, sha in known.items() if there.get(b) == sha}
    moved = (known.keys() - at_origin.keys()) & there.keys()
    if default not in there:
        moved.add(default)
    base = on_origin(default)
    now, busy = time.time(), busy_paths()

    gitdir_of.cache_clear()
    trees = worktrees(path)
    main_tree = trees[0]["worktree"] if trees else path
    if repo is not None:
        repo.base, repo.heads, repo.at_origin = base, prs.heads, at_origin
    doubt = doubts(path, moved)
    items += [
        in_the_way(path, b, new, (known | aliases)[b], prs, at_origin, doubt)
        for b, new in blocked.items()
    ]
    if default in there and default not in known:  # nothing can be judged against it
        if not any(default in names for names in blocked.values()):
            raise RuntimeError(f"this clone has not fetched `{default}`, the default branch, yet")
        for item in items:
            item.reason += f"; until `{default}` is here, nothing else in this repo is judged"
        return items
    # Every worktree holding each branch: a branch two worktrees share goes only with the last.
    in_use = branches_in_use(path, trees)
    gone = {t["worktree"] for t in trees if "prunable" in t}

    locals_, aliases = {}, {}
    form = "--format=%(refname:lstrip=2) %(objectname) %(symref)"
    for line in lines_of(git(path, "for-each-ref", form, "refs/heads/")):
        branch, sha, alias = line.split(" ")
        locals_[branch] = sha
        if alias:
            aliases[branch] = alias.removeprefix("refs/heads/")

    # A merged PR does not finish a branch that others start from (a `develop` whose release was
    # merged), nor one that an alias names, which would then lead nowhere.
    living = {b: LIVES_ON for b in {*prs, *locals_} if LONG_LIVED.fullmatch(b)}
    # Those get commits after a release too. A branch that is living for another reason may be a
    # feature branch under another one, where a commit after the merge is stranded.
    goes_on = set(living)
    living |= {b: f"{n} pull requests of it have merged" for b, n in prs.merges.items() if n > 1}
    living |= {b: f"PR #{n} was opened against it" for b, n in prs.based.items()}
    named: dict[str, str] = {}  # each branch of origin that an alias here leads to
    stays: set[str] = set()  # finished but for that: nothing for a person to clear
    for line in lines_of(git(path, "for-each-ref", "--format=%(symref) %(refname)")):
        of, _, alias = line.partition(" ")
        if of.startswith("refs/heads/"):
            living[of.removeprefix("refs/heads/")] = f"`{alias}` is an alias of it"
        elif of.startswith(on_origin("")) and alias != on_origin("HEAD"):
            named[of.removeprefix(on_origin(""))] = f"`{alias}` here is an alias of it"

    judged: dict[str, tuple[str, str]] = {}
    for branch, sha in locals_.items():
        if branch == default:
            continue
        if branch in aliases:  # nobody's work, and git shows who uses it under the other name only
            judged[branch] = "review", f"an alias (`git symbolic-ref`) of `{aliases[branch]}`"
            continue
        group, reason = judge_branch(path, sha, default, prs.get(branch), me, remote=False)
        if group == "remove" and branch in living:
            group, reason = "review", f"{reason}, but {living[branch]}"
            stays.add(branch)
        elif branch in goes_on and (prs.get(branch) or {}).get("state") == "MERGED":
            # Its commits since the release are on origin too, where it goes on.
            if there.get(branch) == known.get(branch) and is_ancestor(path, sha, on_origin(branch)):
                stays.add(branch)
        judged[branch] = group, reason

    for wt in trees[1:]:
        wpath, head = wt["worktree"], wt.get("HEAD", "")
        label = os.path.relpath(wpath, path)
        if "prunable" in wt:
            reason = NO_DOT_GIT if os.path.lexists(wpath) else GONE
            find = functools.partial(
                only_recorded, path, wpath, head, wt.get("branch", ""), prs.heads, at_origin
            )
            reason += keep_first(find, "this record", doubt) + goes_along(path, wpath)
            items.append(Item("prune", label, "review", reason, sha=head, path=wpath, left="held"))
            continue
        branch = wt.get("branch", "").removeprefix("refs/heads/")
        pr = prs.get(branch) if branch else None
        merged = bool(pr and pr["state"] == "MERGED")
        # The merged PR a staged-only index is proven against (index_commit), when it went
        # into the default branch.
        landed = pr if pr and merged and pr.get("baseRefName") == default else None
        orphan = bool(branch) and branch not in locals_  # deleted under it, or not yet born
        if orphan:
            if landed:
                group, reason = "remove", f"PR #{landed['number']} merged"
            elif pr:
                group, reason = "review", f"PR #{pr['number']} {pr['state'].lower()}"
            else:
                group, reason = "review", "no PR"
            reason = f"{ORPHANED}`{branch}`; {reason}"
        elif branch:  # only the default branch is not judged
            group, reason = judged.get(branch, ("review", f"on {default}"))
        elif is_ancestor(path, head, base):
            group, reason = "remove", f"detached at a commit already in {default}"
        else:
            group, reason = "review", "detached with commits not in " + default
        others = [t["worktree"] for t in trees if t["worktree"] != wpath]
        pr_number, pr_head = (landed["number"], landed["headRefOid"]) if landed else (0, "")
        look = group == "remove" or bool(pr and pr["state"] == "CLOSED")
        try:
            hold = worktree_blockers(
                wpath, others, busy, branch, pr_number, pr_head, base, look,
                default not in moved, at_origin,
            )  # fmt: skip
        except (RuntimeError, OSError, ValueError) as exc:  # one of them must not hide the repo
            if over_deadline():
                raise
            hold = Hold([f"{UNREADABLE}: {one_line(exc)}"])
        blockers = (["locked"] if "locked" in wt else []) + hold.blockers
        if twice_recorded(trees, wpath):
            blockers.append(TWO_RECORDS)
        if branch and in_use is None:
            blockers.append(IN_USE_UNKNOWN)
        if hold.proof:
            what = PROVEN_ORPHAN if orphan else PROVEN_STALE
            reason += "; " + PROVEN.format(what=what, sha=hold.proof[:7], number=pr_number)
        elif orphan and group == "remove" and not blockers:
            # An empty unborn branch has nothing to prove; it is a person's to remove.
            group, reason = "review", reason + f"; no commit in PR #{pr_number} matches its index"
        if blockers:
            group, reason = "review", reason + "; " + ", ".join(blockers)
            gap = resume_gap(wpath, branch, base, blockers, merged)
            reason += f"; {gap}" if gap else ""
        ref = f"refs/heads/{branch}"
        shared = users_of(in_use, ref, path) if branch and in_use is not None else []
        shared = [u for u in shared if u != label]
        if shared and group == "remove":
            reason += f"{SHARED}{', '.join(shared)} still has it"
        left = leftover(group, prs.get(branch), blockers) if group == "review" else ""
        if branch in stays and not blockers:
            left = ""
        items.append(
            Item(
                "worktree", label, group, reason, sha=head, path=wpath, branch=branch,
                left=left, auto=group == "remove" and merged, pr_number=pr_number,
                pr_head=pr_head,
            )
        )  # fmt: skip
    for wt in trees[1:]:  # a branch only the main checkout has stays a local-branch item
        if "prunable" not in wt:  # a gone worktree's branch is judged on its own
            judged.pop(wt.get("branch", "").removeprefix("refs/heads/"), None)

    for branch, (group, reason) in judged.items():
        ref = f"refs/heads/{branch}"
        users = users_of(in_use, ref, path)
        finished = group == "remove"
        if in_use is not None and main_tree in in_use.get(ref, []):
            doing = "checked out" if trees[0].get("branch") == ref else "rebased or bisected"
            group, reason = "review", reason + f"; {doing} in the main checkout"
        elif users:  # a gone worktree's record, a rebase or a bisect: execute() would refuse
            group, reason = "review", reason + f"; in use by {', '.join(users)}"
        left = leftover(group, prs.get(branch), []) if group == "review" else ""
        if finished and in_use and users and gone.issuperset(in_use[ref]):
            left = ""  # only the gone worktrees hold it, and their line says so
        if branch in stays:
            left = ""
        merged = bool(prs.get(branch) and prs[branch]["state"] == "MERGED")
        items.append(
            Item(
                "local-branch", branch, group, reason, sha=locals_[branch],
                left=left, auto=group == "remove" and merged,
            )
        )  # fmt: skip

    # Git drops these when the branch leaves origin: the first at once, the rest at the next prune.
    refs = set(lines_of(git(path, "for-each-ref", "--format=%(refname)")))
    specs, others = refspecs(path, origin=True), refspecs(path, origin=False)
    for branch, sha in known.items():
        if branch == default or branch not in there:
            continue
        pr = prs.get(branch)
        group, reason = judge_branch(path, sha, default, pr, me, remote=True)
        mine = bool(pr and pr.get("author", {}).get("login") == me)
        left = leftover(group, pr, []) if group == "review" and mine else ""
        if branch in goes_on and left == "held":
            left = ""  # it has commits after its release nearly always
        if group == "remove" and (why := living.get(branch) or named.get(branch)):
            group, reason = "review", f"{reason}, but {why}"
        copies = copies_of(branch, specs)
        # Another remote's own refs are its business, and saved; the user's branch or tag is not.
        copies |= {c for c in copies_of(branch, others) if not c.startswith("refs/remotes/")}
        if group == "remove" and (copies := sorted(copies & refs)):
            group, left = "review", "held"
            reason += (
                f", but a fetch setting ties `{copies[0]}` here to it, and git would drop both"
            )
        items.append(
            Item(
                "remote-branch",
                branch,
                group,
                reason,
                sha=sha,
                left=left,
                auto=group == "remove",
            )
        )

    stashes = sp(["git", "-C", path, "stash", "list", "--format=%gd%x09%ct%x09%gs"], raw=True)
    if stashes.returncode != 0:
        raise RuntimeError(f"git stash list in {path}: {os.fsdecode(stashes.stderr).strip()}")
    for line in lines_of(os.fsdecode(stashes.stdout)):
        ref, ts, msg = line.split("\t", 2)
        days = int((now - int(ts)) // 86400)
        items.append(Item("stash", ref, "info", f"{days}d old: {printable(msg)}"))

    try:
        dirty = git(main_tree, "status", "--porcelain").strip()
    except (RuntimeError, OSError, ValueError) as exc:
        if over_deadline():
            raise
        dirty, why = "", f"the main checkout: {UNREADABLE}: {one_line(exc)}"
        items.append(Item("dirty-main", "unknown", "review", why, left="held"))
    if dirty:
        on = git(main_tree, "branch", "--show-current").strip() or "detached"
        items.append(
            Item(
                "dirty-main",
                on,
                "info",
                f"{len(dirty.splitlines())} uncommitted change(s) in the main checkout",
            )
        )
    hold_moved(items, moved)
    if default not in moved:
        items += landed_prs(path, default, prs, me)
    try:
        items += stale_issues(fetch_issue_links(slug), slug, time.time(), me)
    except (RuntimeError, OSError, ValueError, KeyError, TypeError):
        pass  # issues are a courtesy; a GraphQL failure must not hide the branch survey
    return items


# git merge-tree --write-tree arrived in 2.38.
MERGE_TREE_GIT = (2, 38)
ISSUE_AGE_SECONDS = 24 * 60 * 60

ISSUE_QUERY = """
query($owner: String!, $name: String!) {
  repository(owner: $owner, name: $name) {
    issues(states: OPEN, first: 100, orderBy: {field: UPDATED_AT, direction: DESC}) {
      nodes {
        number
        comments(last: 1) { nodes { createdAt } }
        reopened: timelineItems(itemTypes: [REOPENED_EVENT], last: 1) {
          nodes { ... on ReopenedEvent { createdAt } }
        }
        closedByPullRequestsReferences(includeClosedPrs: true, first: 10) {
          nodes {
            number merged mergedAt baseRefName
            author { login }
            baseRepository { nameWithOwner }
          }
        }
      }
    }
  }
}
"""


@functools.lru_cache(maxsize=1)
def git_version() -> tuple[int, int]:
    m = re.search(r"(\d+)\.(\d+)", run(["git", "--version"], check=False))
    return (int(m.group(1)), int(m.group(2))) if m else (0, 0)


def landed_prs(path: str, default: str, prs: dict[str, dict], me: str) -> list[Item]:
    """Open same-repo PRs whose changes the default branch already holds.

    Merging the head into the default branch in memory yields the default branch's own
    tree exactly when the head adds nothing: a squash or rebase merged elsewhere, or a
    cherry-pick. Report-only, and only for the configured user's PRs.
    """
    if git_version() < MERGE_TREE_GIT:
        return []
    base = on_origin(default)
    try:
        base_tree = git(path, "rev-parse", f"{base}^{{tree}}").strip()
    except RuntimeError:
        return []
    items = []
    for branch, pr in sorted(prs.items()):
        if pr["state"] != "OPEN" or pr.get("baseRefName") != default:
            continue
        if (pr.get("author") or {}).get("login") != me:
            continue  # someone else's PR is theirs to close
        tip = _git_ok(path, "rev-parse", "--verify", "--quiet", on_origin(branch))
        if (tip or "").strip() != pr["headRefOid"]:
            continue  # it has commits this clone lacks
        with tempfile.TemporaryDirectory(prefix="techne-merge-") as tmp:  # it stores the tree
            scratch = scratch_objects(path, tmp)
            if scratch is None:
                return items
            merge = ["merge-tree", "--write-tree", base, on_origin(branch)]
            proc = sp(["git", "-C", path, *merge], env=scratch)
        lines = proc.stdout.splitlines()
        if proc.returncode == 0 and lines and lines[0].strip() == base_tree:
            reason = f"open, but its changes are already in {default}; close it"
            items.append(Item("pr", f"#{pr['number']}", "review", reason, branch=branch))
    return items


def fetch_issue_links(slug: str) -> dict:
    owner, name = slug.split("/", 1)
    out = run(
        ["gh", "api", "graphql", "-f", f"query={ISSUE_QUERY}", "-f", f"owner={owner}",
         "-f", f"name={name}"]
    )  # fmt: skip
    return json.loads(out)


def parse_time(stamp: str) -> float:
    return datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()


def stale_issues(payload: dict, slug: str, now: float, me: str) -> list[Item]:
    """Open issues that one of the user's merged same-repo PRs was linked to close.

    GitHub clears `willCloseTarget` once a PR merges, so the link is read from the issue
    (`closedByPullRequestsReferences`: a closing keyword or a manual link; a bare mention is
    not one, and a follow-up issue is often filed from the PR that spawned it). The merge must
    be a day old; a comment or a reopen after it counts as someone having looked.
    Report-only.
    """
    items = []
    for issue in payload["data"]["repository"]["issues"]["nodes"]:
        merges = []
        for pr in issue["closedByPullRequestsReferences"]["nodes"]:
            repo = (pr.get("baseRepository") or {}).get("nameWithOwner", "")
            author = (pr.get("author") or {}).get("login", "")
            if pr.get("merged") and repo.lower() == slug.lower() and author.lower() == me.lower():
                merges.append((parse_time(pr["mergedAt"]), pr["number"], pr["mergedAt"]))
        if not merges:
            continue
        merged_at, number, stamp = max(merges)
        if now - merged_at < ISSUE_AGE_SECONDS:
            continue
        looked = [c["createdAt"] for c in issue["comments"]["nodes"]]
        looked += [e["createdAt"] for e in issue["reopened"]["nodes"] if e.get("createdAt")]
        if any(parse_time(t) > merged_at for t in looked):
            continue
        reason = f"PR #{number} merged {stamp[:10]}; close it, or comment what is left"
        items.append(Item("issue", f"#{issue['number']}", "review", reason))
    return items


def canonical_slug(slug: str) -> str:
    """owner/name as GitHub now knows it, so a transferred repo matches; SLUG when it cannot say."""
    try:
        return json.loads(run(["gh", "repo", "view", slug, "--json", "nameWithOwner"]))[
            "nameWithOwner"
        ]
    except (RuntimeError, OSError, ValueError, KeyError):
        return slug


def read_config() -> tuple[dict, Path, str, list[dict]]:
    """(techne.toml, workspace_root, github_user, [[sisters]] tables), or exit with a message."""
    where = f"Run /techne:setup, or see {doctor_lib.CONFIG_DOCS}"
    try:
        cfg = tc.load(TECHNE_TOML)
        if cfg is None:
            sys.exit(f"sisters: {TECHNE_TOML} not found. {where}")
        return (cfg, *tc.required(cfg, TECHNE_TOML))
    except tc.ConfigError as exc:
        sys.exit(f"sisters: {exc}. {where}")


def canonical_pair(pair: tuple[str, str]) -> tuple[str, str]:
    owner, _, name = canonical_slug("/".join(pair)).partition("/")
    return owner, name


# A target is (name, slug, path) or (name, slug, path, refusal): a refused one is reported, never
# surveyed, so nothing in it is removed.
Target = tuple[str, ...]


def load_sisters(names: list[str]) -> tuple[list[Target], str]:
    """The active roster, or the NAMES, as targets. Each checkout and slug comes from techne_config
    (a `path` or `repo` in the entry, else workspace_root/<name> and github_user/<name>), and each
    carries checkout_refusal's reason when there is one, so --apply and --auto skip it too."""
    cfg, ws, me, sisters = read_config()
    chosen = names or [s["name"] for s in sisters if tc.is_active(s)]
    bad = [n for n in chosen if not tc.folder_name(n)]
    if bad:
        sys.exit(f"sisters: {bad[0]!r} is not a repo folder name under {ws}")
    by_name = {s["name"]: s for s in sisters}
    canonical = functools.lru_cache(maxsize=None)(canonical_pair)  # one gh call per slug
    targets: list[Target] = []
    for name in chosen:
        sister = by_name.get(name) or {"name": name}
        try:
            refusal = tc.checkout_refusal(cfg, sister, sisters, canonical)
            slug, path = tc.slug(cfg, sister), tc.checkout(cfg, sister)
        except tc.ConfigError as exc:  # sisters() checked the roster, so a --repo name only
            sys.exit(f"sisters: {exc}")
        assert slug is not None and path is not None  # tc.required() checked both
        target = (name, "/".join(slug), str(path))
        targets.append((*target, refusal) if refusal else target)
    return targets, me


def sh_function(name: str, values: dict[str, str]) -> str:
    """A POSIX shell function that prints VALUES[$1] and fails for any other argument, so a check
    that names a sister wrongly stops instead of reading another folder."""
    arm = " {}) printf '%s\\n' {} ;;"
    arms = "".join(arm.format(shlex.quote(k), shlex.quote(v)) for k, v in values.items())
    return f"{name}() {{ case $1 in{arms} *) return 1 ;; esac; }}"


def print_env() -> None:
    """The audit preamble's shell variables and its two lookups, quoted for eval: sister_path NAME
    and sister_slug NAME print the checkout and the owner/name techne_config resolves."""
    cfg, ws, me, sisters = read_config()
    active = [s for s in sisters if tc.is_active(s)]
    if not active:
        sys.exit(f"sisters: no active sisters in {TECHNE_TOML}. Run /techne:setup.")
    team = [s["name"] for s in active if tc.is_team(s)]
    paths = {s["name"]: str(tc.checkout(cfg, s)) for s in active}
    slugs = {s["name"]: "/".join(tc.slug(cfg, s) or ()) for s in active}
    print(f"SISTERS={shlex.quote(' '.join(s['name'] for s in active))}")
    print(f"TEAM_SISTERS={shlex.quote(' '.join(team))}")
    print(f"WORKSPACE={shlex.quote(str(ws))}")
    print(f"GITHUB_USER={shlex.quote(me)}")
    print(sh_function("sister_path", paths))
    print(sh_function("sister_slug", slugs))


class Away(RuntimeError):
    """GitHub or origin gave no answer: offline, logged out. A later run asks again."""


@contextlib.contextmanager
def asking() -> Generator[None]:
    """A failure inside is Away, but for an answer that is not whole."""
    try:
        yield
    except Unread:
        raise
    except (RuntimeError, OSError) as exc:
        raise Away(str(exc)) from exc


@contextlib.contextmanager
def read_only(path: str) -> Generator[None]:
    """Git here starts no file watcher, which writes in `.git` and stays running, fetches no
    object that a partly cloned submodule lacks, and stores what it makes of PATH's (a merge, an
    index, the folders of a sparse one) in a throwaway folder."""
    with tempfile.TemporaryDirectory(prefix="techne-survey-") as tmp:
        scratch = scratch_objects(path, tmp)
        if scratch is None:
            raise RuntimeError(f"git cannot say where the objects of {path} are")
        with git_env({"core.fsmonitor": "false"}, GIT_NO_LAZY_FETCH="1", **scratch):
            yield


def survey(targets: list[Target], me: str, fetch: bool = True) -> list[Repo]:
    repos = []
    for name, slug, path, *refused in targets:
        repo = Repo(name, slug, path)
        if refused:
            repo.error = f"refused: {refused[0]}"
            repos.append(repo)
            continue
        try:
            with contextlib.nullcontext() if fetch else read_only(path):
                with asking():
                    prs = fetch_prs(slug)
                repo.items = collect(name, path, slug, me, prs, repo, fetch)
        except (RuntimeError, OSError, ValueError) as exc:  # one broken repo never stops the rest
            repo.error, repo.away = str(exc) or repr(exc), isinstance(exc, Away)
        repos.append(repo)
    return repos


def report(repos: list[Repo]) -> str:
    lines = []
    for repo in repos:
        lines.append(f"### {repo.name}")
        if repo.error:
            lines.append(f"- error: {repo.error}")
            continue
        if not repo.items:
            lines.append("- Clean. ✓")
        for group, title in (
            ("remove", "Safe to remove"),
            ("review", "Needs a look"),
            ("info", "Info"),
        ):
            chosen = [i for i in repo.items if i.group == group]
            if chosen:
                lines.append(f"{title}:")
                lines += [f"- {i.kind} `{i.name}`: {i.reason}" for i in chosen]
        lines.append("")
    total = sum(1 for r in repos for i in r.items if i.group == "remove")
    lines.append(f"{total} item(s) safe to remove.")
    return "\n".join(lines)


def key(repo: str, item: Item) -> tuple:
    return (repo, item.kind, item.name, item.sha)


def execute(repo: Repo, item: Item) -> str:
    if item.kind == "worktree":
        return remove_worktree(repo, item)
    elif item.kind == "local-branch":
        ref = f"refs/heads/{item.name}"
        # A worktree may have taken the branch since the survey (the main checkout included).
        use = branches_in_use(repo.path)
        if use is None:
            raise RuntimeError(IN_USE_UNKNOWN)
        users = users_of(use, ref, repo.path)
        if users:
            raise RuntimeError(f"checked out, rebased or bisected in {', '.join(users)}")
        saved = keep_commits(repo, item)
        # --no-deref: a branch can be an alias (`git symbolic-ref`), and only it is meant.
        git(repo.path, "update-ref", "--no-deref", "-d", ref, item.sha)
    elif item.kind == "remote-branch":
        ref = f"refs/heads/{item.name}"
        saved = keep_commits(repo, item)
        # --no-verify: a pre-push hook has nothing to check on a delete.
        # Git deletes its ref here too: only the one of origin's, as collect() held it otherwise.
        git(
            repo.path,
            "push",
            "--quiet",
            "--no-verify",
            "--no-follow-tags",  # the user's push.followTags would publish their local tags
            f"--force-with-lease={ref}:{item.sha}",
            "origin",
            f":{ref}",
        )
    else:
        raise ValueError(f"not removable: {item.kind}")
    return f"removed {item.kind} `{item.name}`{saved}"


def rescue(cmd: list[str]) -> bool:
    """Run a git step that puts a worktree back as it was, whatever stopped the removal: past
    the --auto deadline (which sp() enforces), after a timeout or an interrupt."""
    return rescue_out(cmd) is not None


def rescue_out(cmd: list[str]) -> str | None:
    """rescue() with git's output: stdout on success, None on any failure."""
    try:
        done = sp(cmd, rescue=True)
    except (OSError, RuntimeError):
        return None
    return done.stdout.strip() if done.returncode == 0 else None


def put_back(own: list[str], was_ref: str, proof: str) -> bool | None:
    """Undo our detach: point HEAD at WAS_REF again only while it is still detached at PROOF,
    so a checkout or commit a session made since is never overwritten. True when put back,
    False when that failed, None when HEAD is no longer ours to touch. (git before 2.46 has no
    write-time check on a symbolic HEAD, so the write rests on the read just before it.)"""
    seen = rescue_out([*own, "rev-parse", "HEAD", "--symbolic-full-name", "HEAD"])
    if seen is None or len(seen.split()) != 2:
        # An orphan's HEAD resolves to nothing: still on its branch means no detach happened.
        if (rescue_out([*own, "symbolic-ref", "--quiet", "HEAD"]) or "") == was_ref:
            return None
        return False  # cannot tell: say so rather than guess
    at, name = seen.split()
    if name != "HEAD" or at != proof:
        return None  # on a branch again, or detached elsewhere: a session's, not ours
    return rescue([*own, "symbolic-ref", "-m", "techne sisters: put back", "HEAD", was_ref])


class NeedsHand(RuntimeError):
    """A removal that stopped part-way and left something for a person: the message says
    what, and the command that finishes or undoes it. --auto reports it as held."""


PROVEN = "{what} match commit {sha}, which merged PR #{number}'s head contains"
PROVEN_STALE, PROVEN_ORPHAN = "stale index: files", "its files"
HALF_REMOVED = "removal stopped with {path} half-removed"


def stopped_removal(stopped: BaseException, wpath: str, gitdir: str, undo) -> None:
    """Decide what a removal stopped by STOPPED left, and raise accordingly. The folder gone
    counts as removed (a git directory left behind is listed as held). A folder left without its
    `.git` or its git directory is half-removed and needs a person (NeedsHand). Otherwise UNDO()
    runs, returning what it could not put back. An interrupt always stays an interrupt, after
    any message is printed. Nothing here raises before that decision is made."""
    try:
        finished = not os.path.exists(wpath)
        half = not finished and (
            not os.path.isdir(gitdir) or not os.path.exists(os.path.join(wpath, ".git"))
        )
        why = (
            f"{HALF_REMOVED.format(path=wpath)}: git deleted part of it ({stopped}); check what "
            "is left, delete the folder, then `git worktree remove` it"
            if half
            else (undo() if undo is not None and not finished else "")
        )
    except Exception as exc:  # the sorter itself failed: a person must look
        finished, why = (
            False,
            f"removal of {wpath} stopped ({stopped}) and cannot be checked: {exc}",
        )
    if not isinstance(stopped, Exception):
        if why:
            print(why, file=sys.stderr)
        raise stopped
    if finished:
        return  # git finished the removal before it was stopped
    if why:
        raise NeedsHand(why) from None
    raise stopped


def remove_folder(repo_path: str, wpath: str, gitdir: str, undo=None) -> None:
    """`git worktree remove WPATH`, never --force, free of the --auto deadline once started
    (the caller checks it before any write; DELETE_TIMEOUT caps it there); a stop part-way goes
    to stopped_removal(), with UNDO for what the caller changed first."""
    try:
        with git_env(PLAIN):
            git(repo_path, "worktree", "remove", wpath, finish=True)
    except BaseException as exc:
        stopped_removal(exc, wpath, gitdir, undo)


def remove_proven(
    repo_path: str, wpath: str, gitdir: str, proof: str, proved: str, branch: str
) -> None:
    """Remove a worktree whose index is commit PROOF's tree: detach HEAD there (index = HEAD =
    files, so git's own clean check passes and still refuses anything that landed since), then
    `git worktree remove`. PROVED is the commit HEAD named when the proof was made ("" when it
    named none). A proof needs the branch's merged PR, so HEAD names a branch here.

    Every step on the worktree's HEAD names its own git directory (`--git-dir`), never the
    folder: a removal cut short may already have deleted the folder's `.git` file, and git
    would then find the enclosing main checkout. From the detach to the delete is one block:
    whatever stops it, stopped_removal() decides, and put_back() undoes the detach only while
    HEAD is still ours."""
    own = ["git", "--no-optional-locks", f"--git-dir={gitdir}"]
    seen = sp([*own, "rev-parse", "HEAD", "--symbolic-full-name", "HEAD"]).stdout.split()
    named = sp([*own, "symbolic-ref", "--quiet", "HEAD"]).stdout.strip()
    was_sha = seen[0] if len(seen) == 2 else ""
    if was_sha != proved or named != f"refs/heads/{branch}":
        raise RuntimeError("HEAD moved since the check")
    by_hand = f"git --git-dir={shlex.quote(gitdir)} symbolic-ref HEAD {shlex.quote(named)}"
    still_detached = f"HEAD may still be detached at {proof[:12]}: run `{by_hand}`"

    def undo() -> str:
        return "" if put_back(own, named, proof) is not False else still_detached

    # Compare-and-swap on the proved commit. A HEAD naming no commit (an orphan) has none to
    # compare, and git refuses an all-zero old value on a dangling symref.
    detach = [*own, "update-ref", "--no-deref", "HEAD", proof, *([was_sha] if was_sha else [])]
    try:
        done = sp(detach, rescue=True)
        detached, said = done.returncode == 0, done.stderr.strip()
    except (RuntimeError, OSError) as exc:  # timed out (git may have written HEAD), or no git
        detached, said = False, str(exc)
    except BaseException as exc:
        stopped_removal(exc, wpath, gitdir, undo)  # undoes a detach git wrote before the stop
        raise
    if not detached:  # refused (HEAD moved, a hook) or failed: undo only what is ours
        left = undo()
        if left:
            raise NeedsHand(f"git could not detach HEAD cleanly ({said}); {left}")
        raise RuntimeError(f"git would not detach HEAD: {said or 'HEAD moved since the check'}")
    remove_folder(repo_path, wpath, gitdir, undo)


def remove_worktree(repo: Repo, item: Item) -> str:
    """Remove ITEM's worktree, then its branch unless another worktree still uses it."""
    gitdir_of.cache_clear()
    # Checked again at the last moment: a session may have started in it since
    # the survey. No --force, so git refuses on its own if a file lands after this.
    trees = worktrees(repo.path)
    if twice_recorded(trees, item.path):
        raise RuntimeError(f"held: {TWO_RECORDS}")
    # Since the survey another worktree can have taken the place, or a detached one a commit of
    # its own. (A branch that moved is only kept, below.)
    now = next((t for t in trees if t["worktree"] == item.path), {})
    branch = now.get("branch", "").removeprefix("refs/heads/")
    if branch != item.branch or (not branch and now.get("HEAD", "") != item.sha):
        raise RuntimeError("held: it is not on the branch or commit it was on at the survey")
    others = [t["worktree"] for t in trees if t["worktree"] != item.path]

    def check(look: bool) -> Hold:
        return worktree_blockers(
            item.path, others, busy_paths(), item.branch, item.pr_number, item.pr_head,
            repo.base, look=look, at_origin=repo.at_origin,
        )  # fmt: skip

    hold = check(look=True)
    if hold.blockers:
        raise RuntimeError("held: " + ", ".join(hold.blockers))
    # Looking through the build folders takes seconds, in which a session may have started here or
    # somebody saved a file. Everything but that look is asked once more.
    again = check(look=False)
    if again.blockers or again.proof != hold.proof:
        raise RuntimeError("held: " + (", ".join(again.blockers) or "it changed just now"))
    if over_deadline():
        raise RuntimeError("deadline passed")  # never start a removal the run cannot finish
    gitdir = gitdir_of(item.path)
    saved = keep_commits(repo, item)
    if hold.proof:
        remove_proven(repo.path, item.path, gitdir, hold.proof, hold.head, item.branch)
    else:
        remove_folder(repo.path, item.path, gitdir)
    done = f"removed worktree `{item.name}`{saved}"
    if not item.branch or NULL_SHA.fullmatch(item.sha):
        return done  # detached, or the branch ref was already gone
    # The worktree is gone: what follows only decides the branch, and reports, never raises.
    ref = f"refs/heads/{item.branch}"
    try:
        use = branches_in_use(repo.path)
        if use is None:
            return f"{done}; kept branch `{item.branch}`: cannot read which worktrees use it"
        users = users_of(use, ref, repo.path)
        if users:
            return f"{done}; kept branch `{item.branch}`, which {', '.join(users)} still uses"
        deleted = sp(["git", "-C", repo.path, "update-ref", "--no-deref", "-d", ref, item.sha])
        if deleted.returncode != 0:
            said = deleted.stderr.strip()
            why = "which moved since the survey" if "but expected" in said or not said else said
            return f"{done}; kept branch `{item.branch}`, {why}"
    except (RuntimeError, OSError) as exc:  # the --auto deadline, or git gone
        return f"{done}; kept branch `{item.branch}`: {exc}"
    return done


def apply(plan_file: Path) -> int:
    plan = json.loads(plan_file.read_text())
    approved = {(p["repo"], p["kind"], p["name"], p["sha"]) for p in plan["remove"]}
    names = sorted({p["repo"] for p in plan["remove"]})
    targets, me = load_sisters(names)
    failures = 0
    for repo in survey(targets, me):
        if repo.error:
            print(f"{repo.name}: skipped, {repo.error}")
            failures += 1
            continue
        still = {key(repo.name, i): i for i in repo.items if i.group == "remove"}
        # Worktrees, then branches: a worktree held at the last moment keeps its branches.
        order = {"worktree": 1, "local-branch": 2, "remote-branch": 3}
        for k in sorted(
            (a for a in approved if a[0] == repo.name), key=lambda a: (order.get(a[1], 4), a)
        ):
            item = still.get(k)
            if not item:
                print(f"{repo.name}: kept {k[1]} `{k[2]}`, no longer safe or it moved")
                continue
            try:
                print(f"{repo.name}: {execute(repo, item)}")
            except (RuntimeError, OSError, ValueError) as exc:
                print(f"{repo.name}: failed {k[1]} `{k[2]}`: {exc}")
                failures += 1
    return 1 if failures else 0


AUTO_INTERVAL = 30 * 60


def cache_dir() -> Path:
    base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "techne"


def main_of(directory: str) -> str | None:
    """The main worktree of the repo holding DIRECTORY (resolved), or None when there is none."""
    try:
        common = git(directory, "rev-parse", "--git-common-dir").strip()
    except (RuntimeError, OSError):
        return None
    common = os.path.realpath(os.path.join(directory, common))
    return os.path.dirname(common) if os.path.basename(common) == ".git" else None


def repo_for_path(
    directory: str, me: str, roster: dict[str, str], slugs: frozenset[str] = frozenset()
) -> tuple[str, str, str] | None:
    """(name, canonical slug, main worktree) for the repo holding DIRECTORY, or None to skip it.

    A repo counts when its owner is the configured user, its path is in the roster, or its
    GitHub name is a roster repo's (SLUGS, lowercase), whichever name the clone's remote has.
    """
    main = main_of(directory)
    if main is None:
        return None
    try:
        remote = git(main, "remote", "get-url", "origin").strip()
    except (RuntimeError, OSError):
        return None
    found = github_slug(remote)
    if not found:
        return None
    slug = canonical_slug("/".join(found))
    owner, repo = slug.split("/", 1)
    if owner.lower() != me.lower() and main not in roster and slug.lower() not in slugs:
        return None
    return repo, slug, main


def auto_targets(paths: list[str], names: list[str], sweep: bool) -> tuple[list[Target], str]:
    """The roster (when SWEEP) plus the repo of each path. The hook's own repo always counts."""
    roster_targets, me = load_sisters(names)
    roster = {os.path.realpath(t[2]): t[0] for t in roster_targets}
    slugs = (
        frozenset(canonical_slug(t[1]).lower() for t in roster_targets) if paths else frozenset()
    )
    targets: list[Target] = (
        [(t[0], canonical_slug(t[1]), *t[2:]) for t in roster_targets] if sweep else []
    )
    # A refused roster checkout stays refused when a session starts in it, or in the repo it is a
    # subfolder or linked worktree of (both its path and that repo's main worktree are seen),
    # unless that repo is itself a sound roster sister, which is cleaned as it would be anyway.
    # Judged over the whole roster: --repo narrows what is swept, never what stays refused.
    whole = [*load_sisters([])[0], *roster_targets] if names else roster_targets  # + inactive named
    refused = [os.path.realpath(t[2]) for t in whole if len(t) > 3]
    sound = {os.path.realpath(t[2]) for t in whole if len(t) == 3}
    seen = {*refused, *(m for m in map(main_of, refused) if m and m not in sound)}
    seen |= {os.path.realpath(t[2]) for t in targets}
    for directory in paths:
        found = repo_for_path(directory, me, roster, slugs)
        if found and found[2] not in seen:
            seen.add(found[2])
            targets.append(found)
    return targets, me


def held_lines(repo: Repo) -> dict[str, list[str]]:
    """Lines for the report's two lists: left behind by a merge, and closed unmerged."""
    out: dict[str, list[str]] = {"held": [], "closed": []}
    records = [i for i in repo.items if i.kind == "prune"]
    for why in dict.fromkeys(i.reason for i in records):  # one line for all: they may be many
        gone = [i for i in records if i.reason == why]
        names = ", ".join(f"`{i.name}`" for i in gone[:3]) + (", ..." if len(gone) > 3 else "")
        out["held"].append(f"- {repo.name}: {len(gone)} worktree record(s), {names}: {why}")
    for i in repo.items:
        if i.group != "review" or i.kind == "prune":
            continue
        line = f"- {repo.name}: {i.kind} `{i.name}`: {i.reason}"
        if i.kind in ("issue", "pr"):
            out["held"].append(line)
        elif i.left in out:
            out[i.left].append(line)
    return out


def auto_report(
    removed: list[str], held: list[str], closed: list[str], refused: list[str] | None = None,
    unread: list[str] | None = None,
) -> str:  # fmt: skip
    sections = []
    for title, lines in (
        ("Not cleaned: fix its [[sisters]] entry in ~/.claude/techne.toml", refused or []),
        ("Not cleaned: this repo cannot be read", unread or []),
        ("Removed", removed),
        ("Held after merge", held),
        ("Closed without merging", closed),
    ):
        if lines:
            sections.append(f"{title} ({len(lines)}):\n" + "\n".join(lines))
    return "\n\n".join(sections)


def log_removal(log: Path, repo: Repo, item: Item) -> None:
    """Appended before the removal, so a crash mid-way still leaves what was about to go."""
    stamp = datetime.now().astimezone().isoformat(timespec="seconds")
    with log.open("a") as f:
        f.write(f"{stamp}\t{repo.name}\t{item.kind}\t{item.name}\t{item.sha}\n")


def run_auto(paths: list[str], names: list[str], min_interval: int) -> str:
    """Clean what a merged PR finished and return the report; "" when there is nothing to say.

    The interval gates the roster sweep only; the repos of PATHS (the session's own) are always
    processed. Holding the lock is what keeps two runs apart, and closing the file frees it on
    every exit path.
    """
    global _deadline, _env
    try:
        import fcntl
    except ImportError:  # Windows: no lock, the stamp still limits the rate
        fcntl = None
    if not shutil.which("gh") or not shutil.which("git"):
        return ""
    cache = cache_dir()
    cache.mkdir(parents=True, exist_ok=True)
    log = cache / "hygiene-auto.log"
    with open(cache / "hygiene-auto.lock", "w") as lock:
        if fcntl:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                return ""  # another run is cleaning
        stamp = cache / "hygiene-auto.stamp"
        sweep = not (stamp.exists() and time.time() - stamp.stat().st_mtime < min_interval)
        if sweep:
            stamp.touch()
        _deadline = time.time() + AUTO_DEADLINE
        _env = {**own_env(), "GIT_TERMINAL_PROMPT": "0"}
        try:
            return clean_targets(paths, names, sweep, log)
        finally:
            _deadline, _env = None, None


def clean_targets(paths: list[str], names: list[str], sweep: bool, log: Path) -> str:
    global _env
    targets, me = auto_targets(paths, names, sweep)
    base = _env if _env is not None else own_env()
    removed: list[str] = []
    held: list[str] = []
    closed: list[str] = []
    unread: list[str] = []
    # A checkout that is not there is a sister not cloned on this machine, not a wrong entry: it is
    # skipped without a word, as before; a link to nowhere is still named.
    refused = [f"- {t[0]}: {t[3]}" for t in targets if len(t) > 3 and os.path.lexists(t[2])]
    for target in (t for t in targets if len(t) == 3):
        if over_deadline():
            break
        try:  # one repo's surprise must not stop the next, or lose the report of earlier removals
            _env = batch_ssh(base, target[2])  # every git call in the repo, lazy fetches included
            (repo,) = survey([target], me)
            if repo.error:  # offline or logged out, a later run tries again
                if not repo.away and not over_deadline():
                    unread.append(f"- {repo.name}: {one_line(RuntimeError(repo.error))}")
                continue
            for item in repo.items:
                if item.group != "remove" or not item.auto or over_deadline():
                    continue
                try:
                    log_removal(log, repo, item)
                    done = execute(repo, item)
                except NeedsHand as exc:  # stopped part-way: a person finishes it
                    held.append(f"- {repo.name}: {item.kind} `{item.name}`: {exc}")
                    continue
                except (RuntimeError, OSError, ValueError) as exc:
                    if str(exc).startswith(("checked out, rebased", IN_USE_UNKNOWN)):
                        held.append(f"- {repo.name}: {item.kind} `{item.name}`: {exc}")
                    continue  # held at the last moment: next run decides
                # Whether the branch stayed is known only now: execute() says.
                kept = done.removeprefix(f"removed {item.kind} `{item.name}`").removeprefix("; ")
                reason = item.reason.partition(SHARED)[0] + (f"; {kept}" if kept else "")
                removed.append(f"- {repo.name}: {item.kind} `{item.name}`: {reason}")
            lines = held_lines(repo)
            held += lines["held"]
            closed += lines["closed"]
        except Exception as exc:
            unread.append(f"- {target[0]}: {one_line(exc) or type(exc).__name__}")
    text = auto_report(removed, held, closed, refused, unread)
    return f"{text}\n\nRemovals are logged in {log}." if removed else text


HOOK_NOTE = (
    "Investigate each held item before touching it: what it holds that the default branch "
    "lacks (commits by patch-id, uncommitted changes, ignored files that are not build output). "
    "Report what you find to the user. Remove an item only when that check shows nothing would "
    "be lost, or when the user says to."
)


def hook_output(report_text: str) -> str:
    if not report_text:
        return ""
    holds = "Held after merge" in report_text or "Closed without merging" in report_text
    context = f"{report_text}\n\n{HOOK_NOTE}" if holds else report_text
    return json.dumps(
        {
            "systemMessage": report_text,
            "hookSpecificOutput": {
                "hookEventName": "SessionStart",
                "additionalContext": context,
            },
        }
    )


def hook_cwd() -> list[str]:
    if sys.stdin.isatty():
        return []
    try:
        cwd = json.load(sys.stdin).get("cwd")
    except (ValueError, OSError, AttributeError):
        return []
    return [cwd] if isinstance(cwd, str) and cwd else []


def auto_main(args: argparse.Namespace) -> int:
    """--auto and --hook never fail and never print an error: a hook that does is noise."""
    try:
        paths = list(args.path) + (hook_cwd() if args.hook else [])
        text = run_auto(paths, args.repo, args.min_interval)
    except (Exception, SystemExit):  # a bad config exits; a hook stays quiet either way
        return 0
    out = hook_output(text) if args.hook else text
    if out:
        print(out)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo", action="append", default=[], help="sister name; repeatable")
    parser.add_argument("--json", action="store_true", help="print the full survey as JSON")
    parser.add_argument("--plan-out", type=Path, help="write the safe-to-remove items here")
    parser.add_argument(
        "--no-fetch", action="store_true", help="survey without writing anything in the repos"
    )
    parser.add_argument("--env", action="store_true", help="print the audit's shell variables")
    parser.add_argument("--apply", type=Path, metavar="PLAN", help="remove what PLAN approved")
    parser.add_argument(
        "--auto", action="store_true", help="remove what is finished, report the rest"
    )
    parser.add_argument(
        "--path", action="append", default=[], help="also clean the repo holding DIR"
    )
    parser.add_argument(
        "--min-interval", type=int, default=AUTO_INTERVAL, help="seconds between --auto runs"
    )
    parser.add_argument("--hook", action="store_true", help="--auto as a SessionStart hook")
    args = parser.parse_args()
    if args.no_fetch and (args.auto or args.hook or args.apply):
        parser.error("--no-fetch is for the report: a removal checks against a fresh origin")
    if args.auto or args.hook:
        return auto_main(args)
    if args.env:
        print_env()
        return 0
    if args.apply:
        return apply(args.apply)
    targets, me = load_sisters(args.repo)
    repos = survey(targets, me, fetch=not args.no_fetch)
    if args.json:
        shown = [{k: v for k, v in asdict(r).items() if k not in INTERNAL} for r in repos]
        print(json.dumps(shown, indent=2))
    else:
        print(report(repos))
    if args.plan_out:
        remove = [
            asdict(i) | {"repo": r.name} for r in repos for i in r.items if i.group == "remove"
        ]
        args.plan_out.write_text(json.dumps({"remove": remove}, indent=2))
    return 1 if any(r.error for r in repos) else 0


if __name__ == "__main__":
    sys.exit(main())
