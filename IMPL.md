# phylax: two guards, for skipped hooks and for a commit gated on a piped check

Branch `headless-techne-hooks`. Closes #236.

- Done: `block_skipped_hooks` (`hooks/hook_skips.py`) and `block_piped_gate` (`hooks/piped_gate.py`), both off by default and called from `git_checks.py`. Every option list, the doctor's test calls and the docs carry both.
- Rule: git decides which hooks folder is read, and the tests compare each verdict with real git and real bash.
- Mutants: none of the two new files survives, and none on the changed lines of `git_checks.py`. Lines no input could reach are deleted. One test per file judges the whole case table in one process, so that most mutants end at once.
- The mutation runner (`scripts/mutation.py`) judged wrongly and slowly, seen when five of six shards of `caaf24b` ran out of their hour. A test compares the hooks with their recorded checksums and so killed every mutant of a hook mapped to `test_phylax_probes.py`; the checksum now follows the mutant (64 such kills in `git_checks.py`, each now a real case or a deleted line). It runs the first case of every test before any second, and rechecks a kill with the tests that ran only: 6,900 s of tests for `git_checks.py` instead of 29,900 s. The weekly run may now show survivors on main that the checksum hid, once a mapped test that needs a git repository no longer stops it (an issue).
- The pipe guard's engine (`Runs` in `piped_gate.py`) runs the line twice in step, with and without pipes that keep a check's failure, and follows every outcome of every command. It replaced the guess that an unknown command succeeds, which rounds 5 to 7 kept finding holes in. A value made from a status (`fail=$((fail + $?))`) counts as that status. 21,000 random scripts were compared with bash, and 34,000 real commands were judged with the old and the new engine.
- Reviews: thirteen rounds and four reads of the whole PR; the fourth was clean, at `ea8f2d2`. Round 13 read the runner and the lines of `git_checks.py` that came after it: one Should-fix (a test that needed a shell without `OLDPWD`), fixed. The next reader takes `ea8f2d2..HEAD`.
- Next: CI green, a clean last read, merge. The orchestrator switches the options on after the merge.
- Verify: `uv run pytest -q tests/test_hook_skips.py tests/test_piped_gate.py`, then `make lint` and `make guards`.

## Carried over from main, still open

- epistole reply reading (#735 is merged): update the installed epistole plugin.
- Shorter review loop (its PR is merged), open in #569: the measures (rounds to clean, findings acted on, the eval of past incidents), `REVIEW.md` in the other repos, `/security-review` as a gate.
- Tests of a change (#737 is merged): `test_slides_web.py` (about 800 s of work) and `test_mutation.py` (about 290 s) are the slowest files left. Refresh the times with `make test-unit PYTEST_JUNIT_DIR=DIR`, then `uv run python scripts/changed_tests.py --record DIR`.
- Fold-back (#715 is merged): update the installed techne plugin, since the timer runs that copy. Not checked live: a real session on the new plan, and a real repair. Decided: a long window is not cut into parts.
- #705 (PR #706) is merged. Still asked for: run the recent ideas' paper searches again from the ideas repository. `plugins/techne/_shared/scholarly.py` is the copy to edit; graphe and heuresis hold copies, compared by `make guards`.
- Cleanup (#687, #693 and #699 are merged): `--auto`, `--apply` and clean mode stay banned for everyone until the orchestrator says the ban is over. Until then the survey runs on real repos with `--no-fetch` only, from the installed copy.
- Next cleanup slice: keep some finished worktrees on purpose with `git worktree lock --reason`, and show the reason in the report. Then move klepsydra's pin in `scripts/ci-gate-finished.sh`; klepsydra#621 and #1064 hold that state.
- Tests and mutants of `hygiene.py` run only in a `bwrap` box without `/home`, `/mnt` or the network. The recipe and the tools are in `~/.local/state/fleet-orchestrator/` (`sandbox-destructive-tests.md`, `hygiene-box/`).
- `/phylax:setup` (#716 is merged): #645 also asks for a message at the moment hooks are turned off in a session. The doctor sees the setting only when it runs. Not tried on Windows and macOS.
