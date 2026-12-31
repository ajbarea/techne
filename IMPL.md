# Tests that meet a full minute, and stale harmless-mutant entries (#759, #761)

Branch `fix/small-759-761`.

- #759: `test_engine_guard.py` asks Claude Code's side again when the texts differ, so a minute, an hour or a greeting that changes in between is no failure. `test_elenchus_foldback.py` no longer types today's date. Left: `test_board_script.py::searched_since` and one test in `test_sisters_hygiene.py` can fail in the seconds around midnight.
- #761: 42 entries that excused no survivor in the run of 2026-12-31 are gone, 24 are new (each read against the code), so 97 are listed. The two `on_clock` mutants and 14 in `cleanup.Scan` were real gaps: tests, no entries.
- `scripts/mutation.py` names the entries that excused no survivor, only after a run of every mutant. Its run folders have hexadecimal names (found in the review of #764).
- Review round 1: clean but for Minor findings, fixed. Rebased onto #764.
- Next: the orchestrator merges. After the next weekly run: both modules at 0 survivors, no unused entry.
- Verify: `uv run pytest tests/test_mutation.py tests/test_command_shapes.py tests/test_engine_guard.py`, `make lint`, `make guards`. `tests/test_cleanup_markdown.py` only in the bwrap box.

## Carried over from main, still open

- Skips in CI (#764 is merged): `tests/ci_skips.py` and `tests/leftovers.py` have copies in the Python sisters. Edit them here, then copy.
- Slow log rotation (#717, PR #757 is merged): run `sync_logger.py` for the copies in keryx and klepsydra if they are not done, on the orchestrator's word. The fold's label needs `Environment="ELENCHUS_PR_LABELS=engine:opus"` in the user unit `elenchus-foldback.service`. #758 holds an older fault of locked writes, not started.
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
