# The shared logger does not take a slow rotation for a stuck lock (#717)

Branch `fix/applog-rotate-717`.

- Cause, counted on macOS runners: no line is lost. One rotation now and then takes tens of milliseconds (212 at most) instead of 2, mostly since one rename stalls. The others fill the file past ten times its small limit meanwhile, and each then said that the lock was kept.
- Done: the test checks the lines before the messages. A rotation stamps the lock file when it begins, and the message is said only when that stamp is over `HUNG` seconds old.
- Rejected: waiting for the rotation. A signal in the wait could lose the line, and every short program paid the wait.
- Reviewed until clean. Next: green CI, then the orchestrator merges. Then `sync_logger.py` brings the sisters' copies up to date, on the orchestrator's word.
- Verify: `uv run pytest tests/test_applog.py tests/test_sync_logger.py`, `make lint`, `make guards`.

## Carried over from main, still open

- Text typed to a running shell (#752 is merged): klepsydra's matchers take the same tools (its own PR, after klepsydra#1265). Copilot's adapter needs one live session, with a refused call and a harmless one.
- epistole reply reading (#735 is merged): update the installed epistole plugin.
- Shorter review loop (its PR is merged), open in #569: the measures (rounds to clean, findings acted on, the eval of past incidents), `REVIEW.md` in the other repos, `/security-review` as a gate.
- Tests of a change (#737 is merged): `test_slides_web.py` (about 800 s of work) and `test_mutation.py` (about 290 s) are the slowest files left. Refresh the times with `make test-unit PYTEST_JUNIT_DIR=DIR`, then `uv run python scripts/changed_tests.py --record DIR`.
- Fold-back (#715 is merged): update the installed techne plugin, since the timer runs that copy. Not checked live: a real session on the new plan, and a real repair. Decided: a long window is not cut into parts.
- #705 (PR #706) is merged. Still asked for: run the recent ideas' paper searches again from the ideas repository. `plugins/techne/_shared/scholarly.py` is the copy to edit; graphe and heuresis hold copies, compared by `make guards`.
- Cleanup (#687, #693 and #699 are merged): `--auto`, `--apply` and clean mode stay banned for everyone until the orchestrator says the ban is over. Until then the survey runs on real repos with `--no-fetch` only, from the installed copy.
- Next cleanup slice: keep some finished worktrees on purpose with `git worktree lock --reason`, and show the reason in the report. Then move klepsydra's pin in `scripts/ci-gate-finished.sh`; klepsydra#621 and #1064 hold that state.
- Tests and mutants of `hygiene.py` run only in a `bwrap` box without `/home`, `/mnt` or the network. The recipe and the tools are in `~/.local/state/fleet-orchestrator/` (`sandbox-destructive-tests.md`, `hygiene-box/`).
- `/phylax:setup` (#716 is merged): #645 also asks for a message at the moment hooks are turned off in a session. The doctor sees the setting only when it runs. Not tried on Windows and macOS.
