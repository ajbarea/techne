# phylax restarts only a session that can be resumed

Branch `fix/restart-725`, one PR to techne. Closes #725.

- Done: `transcript_blocker()` in `plugins/phylax/hooks/stale_restart.py` holds a session whose `transcript_path` is not its own file or has no message of it in the last 4 MiB. `saving_blocker()` holds one whose messages were not all saved, and `folder_blocker()` one with a relative `CLAUDE_CONFIG_DIR`; the doctor's `session-file` line asks both. A plan without the path is refused.
- In `_handoff()`, every step that can take seconds (`claude --version`, tmux) comes before `last_look()`: transcript, idle, last turn. Then `send()` checks the process and signals it. Keep new slow steps above `last_look()`.
- Done, review rounds 1 and 2: every finding and nit fixed, each with a test. Since Claude Code 2.1.337 a session inside another one is saved, so that rule holds only older versions. The resume unsets what can switch saving off.
- After any change in `hooks/`: `cd plugins/phylax/hooks && git ls-files | xargs sha256sum > ../skills/setup/scripts/hooks.sha256`.
- Next: CI green, a fresh reader's review, merge.
- Verify: `uv run pytest -q tests/test_stale_restart.py tests/test_phylax_doctor.py tests/test_phylax_probes.py tests/test_phylax_reach.py tests/test_phylax_conformance.py`, the same with `TECHNE_GUARD_PYTHON` set to a Python 3.9, then `make lint` and `make guards`.
- Not here: a transcript that is there but misses the latest messages.

## Carried over from main, still open

- Fold-back (#715 is merged): update the installed techne plugin, since the timer runs that copy. Not checked live: a real session on the new plan, and a real repair. Decided: a long window is not cut into parts.
- #705 (PR #706) is merged. Still asked for: run the recent ideas' paper searches again from the ideas repository. `plugins/techne/_shared/scholarly.py` is the copy to edit; graphe and heuresis hold copies, compared by `make guards`.
- Cleanup (#687, #693 and #699 are merged): `--auto`, `--apply` and clean mode stay banned for everyone until the orchestrator says the ban is over. Until then the survey runs on real repos with `--no-fetch` only, from the installed copy.
- Next cleanup slice: keep some finished worktrees on purpose with `git worktree lock --reason`, and show the reason in the report. Then move klepsydra's pin in `scripts/ci-gate-finished.sh`; klepsydra#621 and #1064 hold that state.
- Tests and mutants of `hygiene.py` run only in a `bwrap` box without `/home`, `/mnt` or the network. The recipe and the tools are in `~/.local/state/fleet-orchestrator/` (`sandbox-destructive-tests.md`, `hygiene-box/`).
- `/phylax:setup` (#716 is merged): #645 also asks for a message at the moment hooks are turned off in a session. The doctor sees the setting only when it runs. Not tried on Windows and macOS.
