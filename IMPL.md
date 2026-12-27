# `/phylax:setup` proves that each guard works

Branch `fix/health-probe`, one PR to techne. Part of #645.

- Done: `plugins/phylax/skills/setup/scripts/probes.py` holds the bad and good calls for each on/off option and sends them through `hooks.json` in a temporary folder. An answer counts only in the exact shape phylax gives. `declared_hooks.json` is a copy of the shipped `hooks.json`, and `hooks.sha256` holds a digest of each file in `hooks/`; the doctor names every difference and is then not ready. `installed.py` asks Claude Code which plugins are enabled (`claude <session flags> plugin list --json`) and which settings files it cannot use whole (`claude doctor`), and searches every place that can hold a switch. It never works out which setting wins: one switch that is on, one place not read whole, or not exactly one phylax is `not proven`. The made-up key goes to ggshield only with `test_ggshield=true`.
- After a change to `hooks/hooks.json`: copy it to `declared_hooks.json`. After any change in `hooks/`: `cd plugins/phylax/hooks && git ls-files | xargs sha256sum > ../skills/setup/scripts/hooks.sha256`. Tests fail until then, and until each new hook has a call or a line in `NOT_RUN`.
- A new place that can switch hooks off: a row in `CASES` (`tests/test_phylax_reach.py`) and one in the table of `docs/skills/phylax-setup.md`. A test holds them equal.
- Done, review rounds 1 to 3: every finding and nit fixed, each with a test. Round 3 replaced the copied precedence rules by asking Claude Code.
- Next: CI green, a fresh reader's review, merge.
- Verify: `uv run pytest -q tests/test_phylax_probes.py tests/test_phylax_reach.py tests/test_phylax_doctor.py tests/test_phylax_conformance.py`, the same with `TECHNE_GUARD_PYTHON` set to a Python 3.9, then `make lint` and `make guards`.
- Not here: #645 also asks for a message at the moment hooks are turned off in a session. The doctor sees the setting only when it runs.
- Not tried: Windows and macOS. Their paths, the registry and the configuration profile have tests on Linux only.

## Carried over from main, still open

- #705 (PR #706) is merged. Still asked for: run the recent ideas' paper searches again from the ideas repository. `plugins/techne/_shared/scholarly.py` is the copy to edit; graphe and heuresis hold copies, compared by `make guards`.
- Cleanup (#687, #693 and #699 are merged): `--auto`, `--apply` and clean mode stay banned for everyone until the orchestrator says the ban is over. Until then the survey runs on real repos with `--no-fetch` only, from the installed copy.
- Next cleanup slice: keep some finished worktrees on purpose with `git worktree lock --reason`, and show the reason in the report. Then move klepsydra's pin in `scripts/ci-gate-finished.sh`; klepsydra#621 and #1064 hold that state.
- Tests and mutants of `hygiene.py` run only in a `bwrap` box without `/home`, `/mnt` or the network. The recipe and the tools are in `~/.local/state/fleet-orchestrator/` (`sandbox-destructive-tests.md`, `hygiene-box/`).
