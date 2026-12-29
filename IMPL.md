# catchup's limit holds when the events for you fill it

Branch `headless-techne-720`, one PR to techne. Closes #720.

- Done: `select_reported()` in `plugins/techne/skills/catchup/scripts/sweep.py` took `rest[-budget:]`, which is all of `rest` when `budget` is 0. It now counts from the front. The test covers a limit with room left, exactly filled, passed, and 0.
- Every other negative slice in the plugins has a length that is a constant or cannot be 0, so none changed. The copies under `eval-fixtures/with-rivals/` are gitignored output of `scripts/eval-plugin.sh`.
- Next: CI green, review, merge.
- Verify: `uv run pytest -q tests/test_catchup_sweep.py`, then `make lint` and `make guards`.

## Carried over from main, still open

- Fold-back (#715 is merged): update the installed techne plugin, since the timer runs that copy. Not checked live: a real session on the new plan, and a real repair. Decided: a long window is not cut into parts.
- #705 (PR #706) is merged. Still asked for: run the recent ideas' paper searches again from the ideas repository. `plugins/techne/_shared/scholarly.py` is the copy to edit; graphe and heuresis hold copies, compared by `make guards`.
- Cleanup (#687, #693 and #699 are merged): `--auto`, `--apply` and clean mode stay banned for everyone until the orchestrator says the ban is over. Until then the survey runs on real repos with `--no-fetch` only, from the installed copy.
- Next cleanup slice: keep some finished worktrees on purpose with `git worktree lock --reason`, and show the reason in the report. Then move klepsydra's pin in `scripts/ci-gate-finished.sh`; klepsydra#621 and #1064 hold that state.
- Tests and mutants of `hygiene.py` run only in a `bwrap` box without `/home`, `/mnt` or the network. The recipe and the tools are in `~/.local/state/fleet-orchestrator/` (`sandbox-destructive-tests.md`, `hygiene-box/`).
- `/phylax:setup` (#716 is merged): #645 also asks for a message at the moment hooks are turned off in a session. The doctor sees the setting only when it runs. Not tried on Windows and macOS.
