# The survey never prunes: `hygiene.py` and #687

Branch `fix/hygiene-never-prune-687`, one PR to techne, part of klepsydra#621. `--auto`, `--apply` and clean mode stay banned for everyone until the orchestrator says the ban is over, and until then the survey runs on real repos with `--no-fetch` only, from the installed 267faef7 copy.

## Conditions for turning cleanup on

1. ✅ The head of an open pull request is saved like any other commit (in this PR).
2. ✅ The survey never prunes (in this PR).
3. 📋 #687 is closed, the orchestrator has installed that version, compared its survey of the real repos with `survey-267faef7-1225.json`, and says so.

## Done in this PR

- The survey asks `git ls-remote` first and fetches only when a branch is new or moved, with `--no-prune`. A branch gone from origin keeps its ref here, is not listed, and counts as no name for a commit. One in the way of a new branch is listed as `old-ref`.
- Every row of #687 and of its comment, each with a planted case. Found on the way: files in the folder of a submodule nobody checked out are invisible to `git status`, and `git worktree remove` deletes them; held now.

## State, 2026-12-25 13:30

- ✅ Code, planted cases and docs are in PR #692 (code head b3dd5d93). Suite green in the box, `make lint` clean. `nfmut3.py`: 79 mutants, all caught (11 survived the first run, and their tests were added). `nfmut2.py`: 66 caught, none survived, 16 name lines that changed. `nfmut.py`: 65 caught, 6 name changed lines; one survived at first, because the new hold for an unreadable worktree hid it from its test (fixed). Put `uv` on `PATH` in the box, or its tests are skipped and a mutant survives.
- ✅ CI was red at d4fe3ed6, 3 tests: `--auto` named sisters never cloned here (the code was wrong), and two tests read the runner's own Git LFS setup (the tests were wrong).
- ✅ Round 1, first half (`/code-review medium`): 6 findings, all fixed with a test each. `nfmut4.py`: 15 mutants of these fixes, all caught.
- ✅ Round 1, second half (fresh Opus reader at 18a18d59): nothing Blocking, 2 Should-fix of one class. A branch that moved on origin, and was not fetched, still counted as a name for its old commits. Fixed at the root: one set, `outdated`, for deleted and moved branches alike. `nfmut5.py`: 13 mutants, all caught.
- ✅ `fuzz_never_lost.py` (from that reader, in `hygiene-box/`): random repos, then the user's own prune. With `FOCUS=1 LOCKS=1` 18a18d59 loses commits in 4 of 50, this code in none. A commit held by a branch origin has at that moment is no loss, by design.
- ✅ Round 2 (fresh Opus reader at b99f22da): nothing Blocking, 1 Should-fix of the same class. A branch of another remote, which nobody asks, still counted. Fixed at the root: `lasting_names()` is the one list of names that keep a commit, and holds only what lasts through the user's own `git fetch --prune`. Aliases and pruned tags are out too. `nfmut6.py`: 14 mutants, all caught. The comparison with a second remote: b99f22da loses commits in 13 of 50 random repos, this code in none.
- ✅ Round 3 (fresh Opus reader at ca2d4074): 1 Blocking, older than this PR (a repo begun inside a tracked folder went with its worktree), and 2 Should-fix. Fixed: such a `.git` holds the worktree; origin's branches keep a commit by the tip origin has, not by a ref here; any refspec or tag prune of the user's takes the names it writes to off the list; the survey's own fetch writes to `refs/remotes/origin/` alone; aliases among origin's branches are never followed. `nfmut7.py`: 28 mutants, all caught. With `SPECS=1` ca2d4074 loses commits in 4 of 50 random repos, this code in none.
- ✅ Round 4 (fresh Opus reader at d8095b8b): 1 Blocking (the push that deletes a merged branch also deletes the ref here that the first matching refspec maps it to, the user's own branch for one, and the next prune drops the rest) and 1 Should-fix (`git replace` counted). Fixed: such a branch is held (`lands()`, tested against git itself), git runs with replacements and grafts off, and names split on git's own separators only. One test compares every ref before and after a whole run. `nfmut8.py`: 22 mutants, all caught. The random comparison now puts work under those refs: d8095b8b loses commits in 8 of 50, this code in none.
- 📋 Round 5: a fresh Opus reader on the pushed head.
- `.claude/worktrees/rev-692-r1` (detached) is the readers' checkout: remove it after the merge.

## Next, in this order

1. Rounds until one is clean, each fix with a test that fails without it. Every check green, no open comment, merge #692.
2. Tell the orchestrator before slice 3: he installs it and compares the survey with `survey-267faef7-1225.json`.
3. klepsydra: move the pin in `scripts/ci-gate-finished.sh` (now 538db60b), then slices 3 and 4 of klepsydra#621 and #1064. Their state is in klepsydra's IMPL.md and in the issue. The mutant there for "origin does not answer" names `origin_moved`, which is now `on_origin_now`.

## For the week of reports

First real run of `fleet tidy report`, 2026-12-25: 0 finished, 68 kept and named. Two questions, and the holds stay as they are until then: 39 worktrees detached at commits not in main, mostly old review copies; and merged worktrees held only by things like `_site/`, `src-tauri/gen/` or `.git-agy-brief.md`.

## Verify

- Tests and mutants of `hygiene.py` run only in a `bwrap` box where `/home`, `/mnt` and the network do not exist: a broken copy once ran the real cleanup from its own test and removed three worktrees. Recipe: `~/.local/state/fleet-orchestrator/sandbox-destructive-tests.md`.
- `~/.local/state/fleet-orchestrator/hygiene-box/` has the mutants (`nfmut.py`, `nfmut2.py`, and `nfmut3.py` to `nfmut8.py` for this PR), `box.sh SRC BOX COMMAND` (copies a checkout into the sandbox, proves it, runs the command), `both_versions.py` (a pytest plugin that asks the released version the same on every planted repo) and `compare.py` (two `--json` surveys). pytest prints no closing line in this repo: read the exit code.
- Then `make lint`, and the `validate` check on the PR.

## Later

- The looks of one run could outlast its deadline on a much larger roster (all of techne's checkouts take 115 s of 240 s).
- A worktree folder whose name is not UTF-8 makes its whole repo unread.
- In a reftable repo, a commit whose own reflog entry git has already expired is not found (the docs say so).
- A repo that GitHub closed to this login reads as no answer, so `--auto` is silent about it.
- Every built docs site is held. A list written by the docs build would prove it.
