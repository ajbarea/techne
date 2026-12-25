# Nothing only this clone has is lost: `hygiene.py` and #545, #685, #686

Branch `fix/hygiene-local-only-545`, one PR to techne, part of klepsydra#621. Automatic cleanup (`clean_finished_work`) stays off until #545 and #685 are closed and klepsydra's holding folder can
undo a removal.

## Done

- **Commits only a reflog names** (after a reset, an amend, a rebase) are saved before anything goes. `keep_commits()` puts one ref, `refs/techne/removed/REPO/BRANCH/DATE-ID`, on a commit whose parents they are, reads it back, and only then lets the removal start; any failure holds the item and says so. The report gives the `git branch back-ID/BRANCH REF` that restores them. It reads the HEAD reflog, the branch's or remote branch's reflog, `ORIG_HEAD` and `FETCH_HEAD`, and leaves out what the head of any PR holds. Nothing deletes such a ref, and a ref keeps a commit for good, a reflog 30 days ([git gc](https://git-scm.com/docs/git-gc)).
- **A ref saves commits alone**, so everything else holds: hidden edits, refs of the worktree's own (`own_refs()`), a rebase or bisect under way, edits a merge set aside (`MERGE_AUTOSTASH`), a filter, a name that differs only in case.
- **Edits `git status` does not show** hold the worktree: `unlike_index()` compares every tracked file with the index. `status` and `git worktree remove` run with `core.ignoreCase`, `core.fsmonitor` and `core.untrackedCache` off.
- **#685**: a branch that lives on is never offered: one a PR was opened against, one with two merged PRs, one an alias names, or one whose name says so (`LONG_LIVED`), with a PR or without. A long-lived branch of another name is not known before its second release.
- **#686**: the line for a gone worktree names every commit that only its record (reflog included) still names; three words and three untested guards.
- Review 1 (4011ea4f): nothing Blocking, 4 Should-fix, 6 nits, all fixed. The four older faults are #687, which must be closed before cleanup is switched on too.
- Review 2 (be92b506): nothing Blocking, 4 Should-fix, 7 nits, all fixed or documented.
- In the box only: 82 new mutants and the 71 of #684, all caught. Beside every survey of the suite the released 538db60b was asked the same: the new version never offers an item the old one does not.

## Next

- A third independent review (in the box); fix and repeat until one comes back clean. Then the PR, every check green, merge. After the merge the orchestrator installs it on both accounts, runs the installed copy with `--json --no-fetch` on the real roster and compares it with 538db60b (`survey-538db60b-1225.json`). Then klepsydra's pin in `scripts/ci-gate-finished.sh` moves. `--auto`, `--apply` and clean mode stay banned until that comparison is done and #687 is closed.
- Then stop: #687 goes to a fresh session, not this one (orchestrator, 2026-12-25). What it has to know:
  - The survey never prunes, also when the user's `fetch.prune` or `remote.origin.prune` asks for it (`git fetch --no-prune`). `references/checks.md` calls it with `--no-fetch` until that is merged, and until then everyone uses `--no-fetch` only.
  - Without a prune, branches GitHub deleted stay under `refs/remotes/origin/`. Ask `git ls-remote --heads origin` which still exist, or each is offered for removal again and again.
  - A stale `origin/x` blocks the fetch of a new `origin/x/y`: a planted case, and a message that says so.
  - `unnamed()` counts a commit that a remote branch names as safe. With no prune that stays true; with one it does not.
- Later: the looks of one run could outlast its deadline on a much larger roster (all of techne's checkouts take 115 s of 240 s).
- Later: one unreadable worktree makes its whole repo an error, and `--auto` then skips the repo without a word. A worktree folder whose name is not UTF-8 stops the whole report.
- For the week of reports (first real run 2026-12-25: 0 finished, 68 kept and named). Two questions, and the holds stay as they are until then: 39 worktrees detached at commits not in main, mostly old review copies; and merged worktrees held only by things like `_site/`, `src-tauri/gen/` or `.git-agy-brief.md`.
- Later: every built docs site is held. A list written by the docs build would prove it.

## Verify

Tests and mutants of `hygiene.py` run only in a `bwrap` box where `/home`, `/mnt` and the network do not exist: a broken copy once ran the real cleanup from its own test. Then `make lint`.
