# phylax: text sent to a running shell is checked as a command

Branch `feat/guard-typed-377`. For #377, after #748.

- Done: Antigravity's `manage_task` (`Action: send_input`) and Copilot's `write_bash` and `write_powershell` go through the guards as a Bash call in no known folder; `hooks.json` starts the check for them. A plain answer to a prompt is no command. A hook on the engine's own tool name still gets the call.
- Sources: the Antigravity hooks page and the tool's schema in agy 1.6.6; the Copilot hooks reference and the schemas in the packages 1.0.25 (which also takes key names such as `{enter}`) and 1.0.129. The two fixtures say `source`: nobody recorded them.
- Tests: `tests/test_engine_guard.py`, the part "text sent to a running shell", runs the setup doctor's calls as typed text through both adapters.
- Next: a clean review round and green CI, then the orchestrator merges and updates the installed phylax. Then klepsydra's matchers take the same tools (its own PR, after klepsydra#1265).
- Last: Copilot's adapter needs one live session (a refused call and a harmless one).
- Verify: `uv run pytest tests/test_engine_guard.py tests/test_phylax_conformance.py tests/test_phylax_probes.py`, `make lint`, `make guards`, then `scripts/mutation.py --changed-since origin/main --module FILE` for each changed hook module.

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
