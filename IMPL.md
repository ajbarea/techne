# epistole shows a reply written below or between quotes

Branch `headless-techne-replies`, PR #735. Closes #733 and #736.

- Done: `read_thread` hides no line a person wrote without a line that says so. It trims only quotes and strict "On <date>, <name> wrote:" lines, shows every text part in order, counts the parts it leaves out, and stops fetching when the answer is full or the network fails. The tool's own lines stand outside the wrapper.
- Checked on a real mailbox: replies, bounces and text attachments. Next: CI green, merge, then update the installed epistole plugin.
- Verify: `uv run pytest -q tests/test_epistole_mime.py tests/test_epistole_server.py`, then `make lint` and `make guards`.

## Carried over from main, still open

- Tests of a change (#737 is merged): `test_slides_web.py` (about 800 s of work) and `test_mutation.py` (about 290 s) are the slowest files left. Refresh the times with `make test-unit PYTEST_JUNIT_DIR=DIR`, then `uv run python scripts/changed_tests.py --record DIR`.
- Fold-back (#715 is merged): update the installed techne plugin, since the timer runs that copy. Not checked live: a real session on the new plan, and a real repair. Decided: a long window is not cut into parts.
- #705 (PR #706) is merged. Still asked for: run the recent ideas' paper searches again from the ideas repository. `plugins/techne/_shared/scholarly.py` is the copy to edit; graphe and heuresis hold copies, compared by `make guards`.
- Cleanup (#687, #693 and #699 are merged): `--auto`, `--apply` and clean mode stay banned for everyone until the orchestrator says the ban is over. Until then the survey runs on real repos with `--no-fetch` only, from the installed copy.
- Next cleanup slice: keep some finished worktrees on purpose with `git worktree lock --reason`, and show the reason in the report. Then move klepsydra's pin in `scripts/ci-gate-finished.sh`; klepsydra#621 and #1064 hold that state.
- Tests and mutants of `hygiene.py` run only in a `bwrap` box without `/home`, `/mnt` or the network. The recipe and the tools are in `~/.local/state/fleet-orchestrator/` (`sandbox-destructive-tests.md`, `hygiene-box/`).
- `/phylax:setup` (#716 is merged): #645 also asks for a message at the moment hooks are turned off in a session. The doctor sees the setting only when it runs. Not tried on Windows and macOS.
