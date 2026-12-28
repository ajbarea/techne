# `/phylax:setup` proves that each guard works

Branch `fix/health-probe`, one PR to techne. Part of #645.

- Done: `plugins/phylax/skills/setup/scripts/probes.py` holds the bad and good calls for each on/off option and sends them through `hooks.json` in a temporary folder. An answer counts only in the exact shape phylax gives. `hooks.sha256` holds a digest of each file in `hooks/`; the doctor names every file that differs and is then not ready. `installed.py` says `ready` only when every start flag, `CLAUDE*` variable and settings key of the session is in `harmless.py`, every settings file is read whole, and one phylax is enabled. It asks the program the session runs (`claude plugin list --json`, `claude doctor`). It also gives the environment that a hook gets: `/proc/PID/environ` of the session with each `env` block over it. The doctor makes that its own before it runs a call or a tool check. Without `/proc` (macOS, Windows) `hooks-on` is never proven. The made-up key goes to ggshield only with `test_ggshield=true`.
- After any change in `hooks/`: `cd plugins/phylax/hooks && git ls-files | xargs sha256sum > ../skills/setup/scripts/hooks.sha256`. Tests fail until then, and until each new hook has a call or a line in `NOT_RUN` (`tests/test_phylax_conformance.py`).
- A flag, variable or key that a normal session has and the doctor names: add it to `harmless.py` under its reason, after a look at Claude Code's docs. A new place that holds settings: a row in `CASES` (`tests/test_phylax_reach.py`) and one in the table of `docs/skills/phylax-setup.md`. A test holds them equal.
- Done, review rounds 1 to 6: every finding and nit fixed, each with a test. Round 4 replaced the lists of switches by one list of harmless parts; round 5 tests in the hooks' environment. Round 6: the restart follows `CLAUDE_CONFIG_DIR`, also in the handoff and the resume, and takes its session from `CLAUDE_PID`; the doctor has a `session-file` line and checks that the state folder can be made and written; plugins of the main checkout count in its worktrees.
- Next: CI green, a fresh reader's review of round 6, merge.
- Verify: `uv run pytest -q tests/test_phylax_probes.py tests/test_phylax_reach.py tests/test_phylax_doctor.py tests/test_phylax_conformance.py`, the same with `TECHNE_GUARD_PYTHON` set to a Python 3.9, then `make lint` and `make guards`.
- Not here: #645 also asks for a message at the moment hooks are turned off in a session. The doctor sees the setting only when it runs.
- Not tried: Windows and macOS. The registry and the configuration profile have tests on Linux only.

## Carried over from main, still open

- Fold-back (#715 is merged): update the installed techne plugin, since the timer runs that copy. Not checked live: a real session on the new plan, and a real repair. Decided: a long window is not cut into parts.
- #705 (PR #706) is merged. Still asked for: run the recent ideas' paper searches again from the ideas repository. `plugins/techne/_shared/scholarly.py` is the copy to edit; graphe and heuresis hold copies, compared by `make guards`.
- Cleanup (#687, #693 and #699 are merged): `--auto`, `--apply` and clean mode stay banned for everyone until the orchestrator says the ban is over. Until then the survey runs on real repos with `--no-fetch` only, from the installed copy.
- Next cleanup slice: keep some finished worktrees on purpose with `git worktree lock --reason`, and show the reason in the report. Then move klepsydra's pin in `scripts/ci-gate-finished.sh`; klepsydra#621 and #1064 hold that state.
- Tests and mutants of `hygiene.py` run only in a `bwrap` box without `/home`, `/mnt` or the network. The recipe and the tools are in `~/.local/state/fleet-orchestrator/` (`sandbox-destructive-tests.md`, `hygiene-box/`).
