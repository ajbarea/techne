# phylax: one set of guards, an adapter per engine

Branch `feat/guard-core-377`. For #377 and #359.

- Done: every PreToolUse guard is in `hooks/guards.json`, which the plugin manifest names and Claude Code merges with `hooks.json`. `guard_core.py` runs those that can refuse for another engine, with the options saved in Claude Code's `settings.json`; `engine_guard.py` holds the Antigravity and Copilot adapters; `engine_guard.sh` refuses when python3 gives no answer. No guard knows an engine any more.
- Why two files: `agy plugin install` (1.6.5) moves `hooks/hooks.json` into a file of its own and leaves `guards.json` alone, so the copy it makes runs the adapter alone, on the whole list.
- Tests: `tests/test_engine_guard.py` sends the setup doctor's calls (one bad, one near miss for each option) through Claude Code's hooks and both adapters, and compares verdict and reason. A guard without calls there fails.
- Agy's payloads in `tests/fixtures/engines` were recorded live on 1.6.5. Copilot's follow its reference only: test them live before calling that adapter done.
- Another settings file's hooks (`engine_guard.sh ENGINE FILE`) all judge the call, and one that gives no verdict refuses. klepsydra adds its fleet guard this way.
- Reviewed: nine rounds by fresh readers; the last says mergeable. The mutation check is clean on `guard_core.py` and `engine_guard.py`.
- Next: 1 the mutation check on the other changed hook files; 2 `make test-changed` on the final commit; 3 open the PR, then klepsydra's (`feat/guard-core-adapters`). The PR texts and the working notes are in `~/.local/state/fleet-orchestrator/guard-core/STATE.md`: read it first.
- Last: Copilot's adapter needs one live session (a refused call and a harmless one). After the merge, update the installed phylax plugin before klepsydra's half is installed.
- Verify: `uv run pytest tests/test_engine_guard.py tests/test_phylax_conformance.py tests/test_phylax_probes.py`, then `make lint` and `make guards`. Before a push that changes a guard, run `scripts/mutation.py --changed-since origin/main` in shards: CI fails on one survivor.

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
