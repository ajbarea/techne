# Two timers that failed on every run: board sync (#640) and the elenchus fold-back (#639)

Branch `fix/dead-jobs`, one PR to techne.

- Done: `board.py sync` looks up the items it found (`pb.items_on_board`) instead of listing the board, refuses a cut-off listing, writes at most 80 times a run, stops at GitHub's rate limits, reads the board's IDs fresh each run, and looks back to its last good run (60 days at most); `show` and `init` page through the board with a one-point query. `foldback.sh` finds `claude` and `uv` outside systemd's PATH, names a missing program before it does anything, and prints a failed run's reason to the journal. `ledger.py` names the malformed lines.
- Review round 1 (4 should-fix, 3 nits) is fixed in the commits after 796252bb.
- Next: CI green, review round 2, merge, plugin update on the machine with the timers.
- Verify: `uv run pytest -q tests/test_board_script.py tests/test_board_hook.py tests/test_elenchus_foldback.py tests/test_elenchus_ledger.py`; then one timer-started run of each unit.
- Not wired here: `~/.config/systemd/user/techne-board-sync.service` runs the plugin folder with the newest mtime, not the installed one in `installed_plugins.json`.
- Proposed, off: GitHub's own auto-archive workflow for finished items (in the PR).

## Before it: a repo git cannot read in full says so: `hygiene.py`, #699

Merged as #701. `clean_finished_work` stays off; the ban below stands.

## Before it: no path loses a commit, #687 and #693

Merged as #692 and #694, part of klepsydra#621. `--auto`, `--apply` and clean mode stay banned for everyone until the orchestrator says the ban is over, and until then the survey runs on real repos with `--no-fetch` only, from the installed copy (705b5ad7).

## Conditions for turning cleanup on

1. ✅ The head of an open pull request is saved like any other commit (#692).
2. ✅ The survey never prunes (#692).
3. 📋 #693 is closed (#694); the orchestrator has installed that version, compared its survey of the real repos with `survey-705b5ad7-1225.json`, and says so.

## Next, in this order

1. ✅ #699 is merged (#701).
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
