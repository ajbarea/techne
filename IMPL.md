# A repo git cannot read in full says so: `hygiene.py`, #699

Branch `fix/empty-ref-699`, one PR to techne. `clean_finished_work` stays off; the ban below stands.

- Done: `sp()` raises `Unread` when git says it left a ref out, whatever its exit code; `check_refs()` looks for what git passes over without a word; `worktrees()` refuses a list with a gap. Git runs with `LC_ALL=C`.
- Next: independent review, then merge.
- Verify: the `leaves_something_out` tests in the box, as under Verify below.

## Before it: no path loses a commit, #687 and #693

Merged as #692 and #694, part of klepsydra#621. `--auto`, `--apply` and clean mode stay banned for everyone until the orchestrator says the ban is over, and until then the survey runs on real repos with `--no-fetch` only, from the installed copy (705b5ad7).

## Conditions for turning cleanup on

1. ✅ The head of an open pull request is saved like any other commit (#692).
2. ✅ The survey never prunes (#692).
3. 📋 #693 is closed, the orchestrator has installed that version, compared its survey of the real repos with `survey-705b5ad7-1225.json`, and says so.

## Done in #692

- The survey asks `git ls-remote` first and fetches only when a branch is new or moved, with `--no-prune`. A branch gone from origin keeps its ref here, is not listed, and counts as no name for a commit. One in the way of a new branch is listed as `old-ref`.
- Every row of #687 and of its comment, each with a planted case. Found on the way: files in the folder of a submodule nobody checked out are invisible to `git status`, and `git worktree remove` deletes them; held now.

## State, 2026-12-25

- ✅ #692 is merged (705b5ad7), #687 is closed. Suite, `make lint` and every mutant clean in the box (`nfmut*.py`; put `uv` on `PATH` there, or its tests are skipped and a mutant survives).
- ✅ Review rounds 1 to 4: every finding fixed with a test and a mutant; the commits and the findings ledger have the details. Nearly all were one class, a name counted as keeping a commit that git may drop. Its roots now: `lasting_names()` with `overwritten()` for what keeps a commit, `lands()` with `copies_of()` for what git drops along with a branch.
- ✅ `fuzz_never_lost.py` compares random repos with the user's own prune: d8095b8b loses commits in 8 of 50, this code in none, in all six modes. A commit that a branch of origin holds at that moment is no loss, by design.
- ✅ Round 5 (fresh Opus reader at 879df3a9) was clean. Its small findings are techne#693, two of them rare ways to lose a commit: branch `fix/hygiene-last-paths-693`, worktree `last-paths-693` on main. All five are fixed, `nfmut9.py` has 18 mutants, all caught. With `AGAIN=1` (a second remote for the same repo) 197a2c45 loses commits in 18 of 50 random repos, this code in none.
- ✅ #694 rounds 1 to 3 (fresh Opus readers at 8f221b63, c3bc74dc, 27fb2919): a Should-fix each, all one class, a list of places that can name a commit which was not complete. Its roots now: `of_worktree()` reads every file of the record that goes, no list; in a reftable repo `in_reflogs()` (`git rev-list --reflog`) gives all that git keeps. `logged()` stays exact, for ruling commits out. `nfmut10.py`: 24 mutants, all caught (one by its timeout). With `MV=1` 27fb2919 loses commits in 5 of 50, this code in none.
- ✅ #694 round 4 (d59e9fb7): no lost commit in a repo with plain ref files; a Should-fix in the report: the line of a gone worktree did not say that staged files and a submodule's repository go with its record. `goes_along()` says it now. `nfmut10.py`: 35 mutants.
- ✅ #694 round 5 (7c285f67): clean. Two Minors fixed after it: the printed command passed over files of a sparse checkout and files in conflict, and a committed file could be called staged.
- 📋 A fresh Opus reader checks that fix, then merge.
- `.claude/worktrees/rev-692-r1` (detached) is the readers' checkout: remove it after the merge.

## Next, in this order

1. PR of this branch for #693: rounds until one is clean, every check green, no open comment, merge.
2. Tell the orchestrator at each merge, before slice 3: he installs it and compares the survey with `survey-705b5ad7-1225.json`.
3. Slice 3 starts on the version installed after #694 (the orchestrator's baseline is now `survey-705b5ad7-1225.json`). Some finished worktrees are kept on purpose: mark them with `git worktree lock --reason`, which techne holds already, and let the report show the reason. The orchestrator locked six on 12-25 (sphragis fa-pilots; klepsydra fleet-tidy, fleet-tidy-2, rev-tidy-1; techne hygiene-local-only, hygiene-nofetch), so those differ from that baseline: review, "locked". klepsydra: move the pin in `scripts/ci-gate-finished.sh` (now 538db60b), then slices 3 and 4 of klepsydra#621 and #1064. Their state is in klepsydra's IMPL.md and in the issue. The mutant there for "origin does not answer" names `origin_moved`, which is now `on_origin_now`.

## For the week of reports

First real run of `fleet tidy report`, 2026-12-25: 0 finished, 68 kept and named. Two questions, and the holds stay as they are until then: 39 worktrees detached at commits not in main, mostly old review copies; and merged worktrees held only by things like `_site/`, `src-tauri/gen/` or `.git-agy-brief.md`.

## Verify

- Tests and mutants of `hygiene.py` run only in a `bwrap` box where `/home`, `/mnt` and the network do not exist: a broken copy once ran the real cleanup from its own test and removed three worktrees. Recipe: `~/.local/state/fleet-orchestrator/sandbox-destructive-tests.md`.
- `~/.local/state/fleet-orchestrator/hygiene-box/` has the mutants (`nfmut.py`, `nfmut2.py`, and `nfmut3.py` to `nfmut10.py` for #692 and #693), `box.sh SRC BOX COMMAND` (copies a checkout into the sandbox, proves it, runs the command), `both_versions.py` (a pytest plugin that asks the released version the same on every planted repo) and `compare.py` (two `--json` surveys). pytest prints no closing line in this repo: read the exit code.
- Then `make lint`, and the `validate` check on the PR.

## Later

- A worktree that is locked and gone reads "locked, its .git does not lead to its own git directory": say it is gone, with slice 3's lock reason.
- The looks of one run could outlast its deadline on a much larger roster (all of techne's checkouts take 115 s of 240 s).
- A worktree folder whose name is not UTF-8 makes its whole repo unread.
- A repo that GitHub closed to this login reads as no answer, so `--auto` is silent about it.
- Every built docs site is held. A list written by the docs build would prove it.
