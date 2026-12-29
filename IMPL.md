# phylax restarts only a session that can be resumed

Branch `fix/restart-725`, one PR to techne. Closes #725.

- The rule since review round 3: positive evidence. `watch()` in `plugins/phylax/hooks/stale_restart.py` follows each process from `SessionStart` and keeps, per turn, a mark for the prompt (`prompt_id`) and one for the last reply (a digest). `in_transcript()` looks for a mark from the place in the file where its turn began. `saved_blocker()` holds a session unless all marks are found; a missing one marks the process for good. It replaced the checks for `CLAUDE_CODE_SKIP_PROMPT_HISTORY`, the child marker and the version. The resume still unsets both variables.
- The hook runs before every prompt, so `restart_hook.py` is only an entry: python3 keeps the bytecode of the module `stale_restart.py`, not that of a script. Import what only a restart needs inside its function.
- The doctor's `session-file` line asks `watch_blocker()` and `folder_blocker()`.
- In `_handoff()`, every step that can take seconds (`claude --version`, tmux) comes before `last_look()`: transcript, idle, last turn. Then `send()` checks the process and signals it. Keep new slow steps above `last_look()`.
- Since review round 4: `unbroken()` goes up from the last reply, from `parentUuid` to `parentUuid`, to the place that was checked before, and compares the 4 KiB before that place. At a compaction it goes on from `preservedSegment.tailUuid`, which was in the file in all 295 real ones; `logicalParentUuid` was not in 57. `newest()` gives the message a resume starts from. `open_elsewhere()` looks for a second process with the conversation. `watch()` takes the record away while it reads, so a killed hook leaves the session held.
- Checked live on 2.1.357: a hook's `prompt_id` is the `promptId` of the transcript's user line.
- After any change in `hooks/`: `cd plugins/phylax/hooks && git ls-files | xargs sha256sum > ../skills/setup/scripts/hooks.sha256`.
- Next: CI green, a fresh reader's review, merge.
- Verify: `uv run pytest -q tests/test_stale_restart.py tests/test_phylax_doctor.py tests/test_phylax_probes.py tests/test_phylax_reach.py tests/test_phylax_conformance.py`, the same with `TECHNE_GUARD_PYTHON` set to a Python 3.9, then `make lint` and `make guards`.

## Carried over from main, still open

- Fold-back (#715 is merged): update the installed techne plugin, since the timer runs that copy. Not checked live: a real session on the new plan, and a real repair. Decided: a long window is not cut into parts.
- #705 (PR #706) is merged. Still asked for: run the recent ideas' paper searches again from the ideas repository. `plugins/techne/_shared/scholarly.py` is the copy to edit; graphe and heuresis hold copies, compared by `make guards`.
- Cleanup (#687, #693 and #699 are merged): `--auto`, `--apply` and clean mode stay banned for everyone until the orchestrator says the ban is over. Until then the survey runs on real repos with `--no-fetch` only, from the installed copy.
- Next cleanup slice: keep some finished worktrees on purpose with `git worktree lock --reason`, and show the reason in the report. Then move klepsydra's pin in `scripts/ci-gate-finished.sh`; klepsydra#621 and #1064 hold that state.
- Tests and mutants of `hygiene.py` run only in a `bwrap` box without `/home`, `/mnt` or the network. The recipe and the tools are in `~/.local/state/fleet-orchestrator/` (`sandbox-destructive-tests.md`, `hygiene-box/`).
- `/phylax:setup` (#716 is merged): #645 also asks for a message at the moment hooks are turned off in a session. The doctor sees the setting only when it runs. Not tried on Windows and macOS.

## CI summary, 32 mutation shards, and web probe guard (ci/best-practice, #386)

- Merged `origin/main` (parallel `make test-unit` and pixel-tolerance export check kept from main).
- Kept: JUnit summary and failure XML upload in `validate.yml` (`PYTEST_JUNIT_DIR`), 32 mutation shards (`max-parallel: 16`, step timeout 115 min under job 120 min), and `tests/test_slides_web.py` failing on Chromium launch failure instead of skipping.
- Next: `make lint`, `make validate`, push, update PR #387, wait for green CI.
