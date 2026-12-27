# The fold-back repairs its own refused edit (#714)

Branch `fix/foldback-repair`, PR #715 ("Fixes #714").

- Why: the daily fold-back had not succeeded since 10-30. #709 fixed its start; a rehearsal on 12-27 then failed the catalog's own test, because the session was given GitHub's list of public repos and the test had another.
- Done: one list, `plugins/techne/skills/elenchus/scripts/public-repos.txt`, for the session and the test, compared with GitHub at each run; one repair session after a refusal, inside the unit's hour; the schole unit starts the installed version; the model is named once in `foldback.sh`; the three board nits.
- Done in review rounds 1 and 2: the job checks more before it publishes. `publication.py` holds all of it: which findings a session gets, what an edit may hold (an allow rule: ASCII, and words techne's files hold already), and the checks of the finished commit and the PR's text, which need `gitleaks`. The job uses its own git settings, pushes only the commit it checked, deletes a branch no PR came of, stops when a check crashes, keeps the window when a session makes no edit, and counts in the PR what a fold leaves out.
- Done in review round 3: a refused entry goes back to its old text and the rest is published (`publication.py keep`), its findings are read again by the next fold (`again.json`), and the sessions get the exact rule (`text-rule.md`), a word list and the free words. The job writes no Python cache into its worktree, which had stopped every run started by the timer; the tests now give the job the timer's own variables and no others.
- Done in review round 4: a new class without an entry is counted in the PR and read again by the next fold; a run killed before its PR opened no longer stops the runs after it; the state files are written whole.
- Known: the checks read words, not meaning, so a finding of a listed public repo may be published in ordinary words. The docs page and SKILL.md say so. Measured with 42 invented findings, the whole job in a bare environment and an edit written by hand from the prompts: 23 entries published after one repair, 22 of 24 when the repair died, 8 of 22 with the findings pasted in unchanged and no repair.
- Decided: a long window is not cut into parts. A class keeps only its three newest incidents, so folding the oldest part first ends in much the same catalog. Not checked live: a real session on the new plan, and a real repair. The one real rehearsal (dry run, copied state) was before review round 1.
- Next: a last check of the round 4 fixes, merge, then update the installed techne plugin: the timer runs the installed copy. Nothing else on the machine needs a change.
- Verify: `uv run pytest -q tests/test_elenchus_foldback.py tests/test_bug_classes.py tests/test_elenchus_ledger.py tests/test_elenchus_publication.py tests/test_board_script.py tests/test_schole_remind.py`.

## Merged before it, one step open

#705 (PR #706) and #338 with #518 (PR #704) are merged. Still asked for in #705: run the recent ideas' paper searches again from the ideas repository. `plugins/techne/_shared/scholarly.py` is the copy to edit; graphe and heuresis hold copies, compared by `make guards`.

## Cleanup work, carried over

#687, #693 and #699 are merged (#692, #694, #701), part of klepsydra#621. `--auto`, `--apply` and clean mode stay banned for everyone until the orchestrator says the ban is over, and until then the survey runs on real repos with `--no-fetch` only, from the installed copy (705b5ad7).

## Conditions for turning cleanup on

1. ✅ The head of an open pull request is saved like any other commit (#692).
2. ✅ The survey never prunes (#692).
3. 📋 #693 is closed (#694); the orchestrator has installed that version, compared its survey of the real repos with `survey-705b5ad7-1225.json`, and says so.

## Next, in this order

1. Tell the orchestrator at each merge, before slice 3: he installs it and compares the survey with `survey-705b5ad7-1225.json`.
2. Slice 3 starts on the version installed after #694 (the orchestrator's baseline is now `survey-705b5ad7-1225.json`). Some finished worktrees are kept on purpose: mark them with `git worktree lock --reason`, which techne holds already, and let the report show the reason. The orchestrator locked six on 12-25 (sphragis fa-pilots; klepsydra fleet-tidy, fleet-tidy-2, rev-tidy-1; techne hygiene-local-only, hygiene-nofetch), so those differ from that baseline: review, "locked". klepsydra: move the pin in `scripts/ci-gate-finished.sh` (now 538db60b), then slices 3 and 4 of klepsydra#621 and #1064. Their state is in klepsydra's IMPL.md and in the issue. The mutant there for "origin does not answer" names `origin_moved`, which is now `on_origin_now`.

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
