# Nothing only this clone has is lost: `hygiene.py` and #545, #685, #686

Branch `fix/hygiene-local-only-545`, one PR to techne, part of klepsydra#621. Automatic cleanup (`clean_finished_work`) stays off until #545 and #685 are closed and klepsydra's holding folder can
undo a removal.

## Done

- **Commits only a reflog names** (after a reset, an amend, a rebase) are saved before anything goes: `keep_commits()` puts one ref in `refs/techne/removed/BRANCH/ID` on an empty commit whose parents
  they are. It reads the HEAD reflog, the branch's or remote branch's reflog, `ORIG_HEAD` and the worktree's own refs. Holding instead was measured first: 3 of 5 finished branches in four repos
  had such commits, so a hold would have stopped nearly every cleanup. A ref keeps a commit for good, a reflog 30 days ([git gc](https://git-scm.com/docs/git-gc)).
- **Edits `git status` does not show** hold the worktree: `unlike_index()` compares every tracked file with the index (an uninstalled clean filter, one the PR dropped, an edit under the same times).
  `status` runs with `core.ignoreCase`, `core.fsmonitor` and `core.untrackedCache` off, so an untracked `BASE` beside `base` shows.
- **#685**: a branch that any PR was opened against, or that an alias names, is never offered. Four PRs in four repos ever had such a base.
- **#686**: the line for a gone worktree gives the commit only its record names; three words and three untested guards.
- Every guard broken on purpose is caught, in the box only: 36 new ones, and the 71 of #684.

## Next

- An independent review (in the box) until one comes back clean, CI, merge. Then the orchestrator updates the plugin on both accounts, and klepsydra's pin in `scripts/ci-gate-finished.sh` moves.
- Later: the looks of one run could outlast its deadline on a much larger roster (all of techne's checkouts take 115 s of 240 s).
- Later: one unreadable worktree makes its whole repo an error, and `--auto` then skips the repo without a word. A worktree folder whose name is not UTF-8 stops the whole report.
- Later: every built docs site is held. A list written by the docs build would prove it.

## Verify

Tests and mutants of `hygiene.py` run only in a `bwrap` box where `/home`, `/mnt` and the network do not exist: a broken copy once ran the real cleanup from its own test. Then `make lint`.
