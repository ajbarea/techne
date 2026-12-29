# epistole says what its answers leave out

Branch `headless-techne-epistole`, one PR to techne. Closes #366, #337 and #506.

- Done: `read_thread` counts the characters a cut leaves out and names the call that returns them; it prints To and Cc, keeps long bodies up to a cap, and takes `start`. `search` says when there are more results and gives a draft's draft id. `update_draft` and `send_draft` name the id they want.
- Next: CI green, a live check on a real account by the orchestrator, review, merge.
- Verify: `uv run pytest -q tests/test_epistole_server.py tests/test_epistole_contract.py`, then `make lint` and `make guards`.

## Carried over from main, still open

- Fold-back (#715 is merged): update the installed techne plugin, since the timer runs that copy. Not checked live: a real session on the new plan, and a real repair. Decided: a long window is not cut into parts.
- #705 (PR #706) is merged. Still asked for: run the recent ideas' paper searches again from the ideas repository. `plugins/techne/_shared/scholarly.py` is the copy to edit; graphe and heuresis hold copies, compared by `make guards`.
- Cleanup (#687, #693 and #699 are merged): `--auto`, `--apply` and clean mode stay banned for everyone until the orchestrator says the ban is over. Until then the survey runs on real repos with `--no-fetch` only, from the installed copy.
- Next cleanup slice: keep some finished worktrees on purpose with `git worktree lock --reason`, and show the reason in the report. Then move klepsydra's pin in `scripts/ci-gate-finished.sh`; klepsydra#621 and #1064 hold that state.
- Tests and mutants of `hygiene.py` run only in a `bwrap` box without `/home`, `/mnt` or the network. The recipe and the tools are in `~/.local/state/fleet-orchestrator/` (`sandbox-destructive-tests.md`, `hygiene-box/`).
- `/phylax:setup` (#716 is merged): #645 also asks for a message at the moment hooks are turned off in a session. The doctor sees the setting only when it runs. Not tried on Windows and macOS.
