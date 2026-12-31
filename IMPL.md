# A test run leaves nothing in the temporary folder (ajbarea/klepsydra#1182)

Branch `fix/test-leftovers`. Sister branches of the same name in pharos and ariadne.

- Done: `tests/leftovers.py`, a pytest plugin that conftest.py loads. Each run gets a folder with a name of its own and holds a lock on it. It is removed at the end (also after Ctrl-C and SIGTERM), a killed run's by the next run, and only the last failed run's stays. A passed test that leaves something fails. pharos and ariadne hold copies: edit it here, then copy it.
- Rejected: pytest's own numbered folders (a run that ends frees its number, so its last removal hit the next run's folder: 10 of 500 runs, found in review); one fixed `--basetemp` (two runs in one checkout clear each other's); the folder all repos share; klepsydra's box.
- A program that names /tmp itself is not seen by the plugin; a step in validate.yml looks there after the tests.
- Next: CI, then the orchestrator merges; techne first, since the sisters name its copy.
- After the merge: the docs-site sync carries `render.mjs` (Chrome's `--disable-component-update`) to pharos, keryx and bioradio-music.
- Verify: `uv run pytest tests/test_leftovers.py`, `make lint`, `make guards`.

## Carried over from main, still open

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
