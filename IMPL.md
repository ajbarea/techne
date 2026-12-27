# `/phylax:setup` proves that each guard works

Branch `fix/health-probe`, one PR to techne. Part of #645.

- Done: `plugins/phylax/skills/setup/scripts/probes.py` holds the bad and good calls for each on/off option and sends them through `hooks.json` in a temporary folder. An answer counts only in the exact shape phylax gives. `declared_hooks.json` is a copy of the shipped `hooks.json`; the doctor names every difference and is then not ready. `installed.py` reads the settings that stop hooks and compares the tested folder with every one `claude plugin list` names for this folder. The made-up key goes to ggshield only with `test_ggshield=true`.
- After a change to `hooks/hooks.json`: copy it to `declared_hooks.json`. A test fails until then, and until each new hook has a call or a line in `NOT_RUN`.
- Done, review round 1: six findings and the nits fixed, each with a test.
- Next: CI green, review round 2 by a fresh reader, merge.
- Verify: `uv run pytest -q tests/test_phylax_probes.py tests/test_phylax_doctor.py tests/test_phylax_conformance.py`, the same with `TECHNE_GUARD_PYTHON` set to a Python 3.9, then `make lint` and `make guards`.
- Not here: #645 also asks for a message at the moment hooks are turned off in a session. The doctor sees the setting only when it runs.
- Not tried: Windows and macOS. The Windows paths have unit tests on Linux only.

## Carried over from main, still open

- #705 (PR #706) is merged. Still asked for: run the recent ideas' paper searches again from the ideas repository. `plugins/techne/_shared/scholarly.py` is the copy to edit; graphe and heuresis hold copies, compared by `make guards`.
- Cleanup (#687, #693 and #699 are merged): `--auto`, `--apply` and clean mode stay banned for everyone until the orchestrator says the ban is over. Until then the survey runs on real repos with `--no-fetch` only, from the installed copy.
- Next cleanup slice: keep some finished worktrees on purpose with `git worktree lock --reason`, and show the reason in the report. Then move klepsydra's pin in `scripts/ci-gate-finished.sh`; klepsydra#621 and #1064 hold that state.
- Tests and mutants of `hygiene.py` run only in a `bwrap` box without `/home`, `/mnt` or the network. The recipe and the tools are in `~/.local/state/fleet-orchestrator/` (`sandbox-destructive-tests.md`, `hygiene-box/`).
