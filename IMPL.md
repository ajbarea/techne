# `/phylax:setup` proves that each guard works

Branch `fix/health-probe`, one PR to techne. Part of #645.

- Done: `plugins/phylax/skills/setup/scripts/probes.py` holds one bad and one good call for each on/off option and sends them through `hooks.json` in a temporary folder. `installed.py` reads the settings that stop hooks and compares the tested folder with the one `claude plugin list` names. `doctor.py` prints both and is ready only when every option that is on works. `tests/test_phylax_conformance.py` uses the same calls, and fails for an option without one. `tests/test_phylax_probes.py` plants one fault a test. The setup skill, the runbook and the docs pages say what the check proves and what it cannot see.
- Next: CI green, one independent review round until clean, merge.
- Verify: `uv run pytest -q tests/test_phylax_probes.py tests/test_phylax_doctor.py tests/test_phylax_conformance.py`, the same with `TECHNE_GUARD_PYTHON` set to a Python 3.9, then `make lint` and `make guards`.
- Not here: #645 also asks for a message at the moment hooks are turned off in a session. The doctor sees the setting only when it runs.
- Not tried: Windows and macOS. The Windows paths have unit tests on Linux only.

## Carried over from main, still open

- #705 (PR #706) is merged. Still asked for: run the recent ideas' paper searches again from the ideas repository. `plugins/techne/_shared/scholarly.py` is the copy to edit; graphe and heuresis hold copies, compared by `make guards`.
- Cleanup (#687, #693 and #699 are merged): `--auto`, `--apply` and clean mode stay banned for everyone until the orchestrator says the ban is over. Until then the survey runs on real repos with `--no-fetch` only, from the installed copy.
- Next cleanup slice: keep some finished worktrees on purpose with `git worktree lock --reason`, and show the reason in the report. Then move klepsydra's pin in `scripts/ci-gate-finished.sh`; klepsydra#621 and #1064 hold that state.
- Tests and mutants of `hygiene.py` run only in a `bwrap` box without `/home`, `/mnt` or the network. The recipe and the tools are in `~/.local/state/fleet-orchestrator/` (`sandbox-destructive-tests.md`, `hygiene-box/`).
