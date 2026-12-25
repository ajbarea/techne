# The survey never prunes: `hygiene.py` and #687

Branch `fix/hygiene-never-prune-687`, one PR to techne, part of klepsydra#621. Not started: this file is the handoff from the session that merged #684 and #691. `--auto`, `--apply` and clean mode stay banned for everyone until #687 is closed and the orchestrator says so, and until then the survey runs with `--no-fetch` only.

## Done before this

- #683, #684, #691: a survey that writes nothing, hand-made files in build folders kept, commits only a reflog names saved under `refs/techne/removed/` before a removal, hidden edits held, branches that live on kept.

## Next, in this order

1. **No prune** (#687, first row). The survey fetches with `--no-prune`, also when `fetch.prune` or `remote.origin.prune` asks for it. Until that is merged, `references/checks.md` calls it with `--no-fetch`; check 6 there fetches too, and the user's setting can prune there as well.
   - Branches GitHub deleted then stay under `refs/remotes/origin/`: ask `git ls-remote --heads origin` which still exist, or each is offered again and again. `--no-fetch` already asks it.
   - A stale `origin/x` blocks the fetch of a new `origin/x/y`: plant it, and say so in the report.
   - `unnamed()` counts a commit that a remote branch names as safe, which is only true without a prune.
2. **The other rows of #687 and its comment.** First of those: the head of an open PR is not safe on GitHub, since its author can force-push it away (`PRs.heads`).
3. Fresh reviews until one is clean, every check green, merge, then the orchestrator installs it and compares the survey on the real roster with the one before. It decides when the ban ends.
4. Then klepsydra: move the pin in `scripts/ci-gate-finished.sh` (now 538db60b; the 17 planted cases pass with 267faef7), and slices 3 and 4 of klepsydra#621 and #1064. The state of those is in klepsydra's IMPL.md and in the issue.

## For the week of reports

First real run of `fleet tidy report`, 2026-12-25: 0 finished, 68 kept and named. Two questions, and the holds stay as they are until then: 39 worktrees detached at commits not in main, mostly old review copies; and merged worktrees held only by things like `_site/`, `src-tauri/gen/` or `.git-agy-brief.md`.

## Verify

- Tests and mutants of `hygiene.py` run only in a `bwrap` box where `/home`, `/mnt` and the network do not exist: a broken copy once ran the real cleanup from its own test and removed three worktrees. Recipe: `~/.local/state/fleet-orchestrator/sandbox-destructive-tests.md`.
- `~/.local/state/fleet-orchestrator/hygiene-box/` has the mutants (`nfmut.py`, 71; `nfmut2.py`, 82), `both_versions.py` (a pytest plugin that asks the released version the same on every planted repo) and `compare.py` (two `--json` surveys). pytest prints no closing line in this repo: read the exit code.
- Then `make lint`, and the `validate` check on the PR.

## Later

- The looks of one run could outlast its deadline on a much larger roster (all of techne's checkouts take 115 s of 240 s).
- A worktree folder whose name is not UTF-8 stops the whole report.
- In a reftable repo, a commit whose own reflog entry git has already expired is not found (the docs say so).
- Every built docs site is held. A list written by the docs build would prove it.
