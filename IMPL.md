# In CI a skipped test fails the run (ci-skips-sisters)

Branch `ci/skips-declared`, worktree `.claude/worktrees/ci-skips`.

- Done: the list, `reports/2026-12-31-ci-skips-sisters.md` in the private fleet notes (kind and cause of every skip). `tests/ci_skips.py` + `tests/ci-skips.toml` + `tests/test_ci_skips.py`; `.github/workflows/validate.yml` (job `tex`, Typst package fetched and cached, numpy and ruff in the logger job, a casefold tmpfs step); impossible parameter pairs no longer generated (foldback -2, engine_guard -2, growth -3, hygiene -1, no assertion lost).
- Checked: hand mutants of the plugin; the mutation jobs' environment with CI=true (7382 pass, no skip); a probe on GitHub (TeX 49 s in apt, 284 TeX and Typst tests pass, casefold tests pass).
- Next: issue and PR (label `engine:opus`, assignee ajbarea, `Result:` line, the assertion count before and after), then an undeclared skip on a throwaway branch must turn GitHub red (delete the branch after), measure the job times against 999 to 1520 s, `/code-review medium` and a fresh Opus reader per round (guard code: until clean, at most 5). Then the sisters, one PR each, copying `ci_skips.py` unchanged. Then #759 and #761 in one PR if context allows. Report each PR with `fleet send`; never merge.
- Verify: `uv run pytest tests/test_ci_skips.py`, `make lint`, `make guards`, `CI=true uv run pytest FILE`. Tests of `hygiene.py` run only in CI or the bwrap box.

Resume notes for the other repos and the orchestrator's decisions of 09:40, in full: `reports/2026-12-31-ci-skips-resume.md` in the private fleet notes, since this repo is public.

## Carried over from main, still open

- Slow log rotation (#717, PR #757 is merged): run `sync_logger.py` for the copies in keryx and klepsydra if they are not done, on the orchestrator's word. The fold's label needs `Environment="ELENCHUS_PR_LABELS=engine:opus"` in the user unit `elenchus-foldback.service`. #758 holds an older fault of locked writes, not started.
- Text typed to a running shell (#752 is merged): klepsydra's matchers take the same tools (its own PR, after klepsydra#1265). Copilot's adapter needs one live session, with a refused call and a harmless one.
- epistole reply reading (#735 is merged): update the installed epistole plugin.
- Shorter review loop (its PR is merged), open in #569: the measures (rounds to clean, findings acted on, the eval of past incidents), `REVIEW.md` in the other repos, `/security-review` as a gate.
- Tests of a change (#737 is merged): `test_slides_web.py` (about 800 s of work) and `test_mutation.py` (about 290 s) are the slowest files left. Refresh the times with `make test-unit PYTEST_JUNIT_DIR=DIR`, then `uv run python scripts/changed_tests.py --record DIR`.
- Fold-back (#715 is merged): update the installed techne plugin, since the timer runs that copy. Not checked live: a real session on the new plan, and a real repair. Decided: a long window is not cut into parts.
- #705 (PR #706) is merged. Still asked for: run the recent ideas' paper searches again from the ideas repository. `plugins/techne/_shared/scholarly.py` is the copy to edit; graphe and heuresis hold copies, compared by `make guards`.
- Cleanup (#687, #693 and #699 are merged): `--auto`, `--apply` and clean mode stay banned for everyone until the orchestrator says the ban is over. Until then the survey runs on real repos with `--no-fetch` only, from the installed copy.
- Next cleanup slice: keep some finished worktrees on purpose with `git worktree lock --reason`, and show the reason in the report. Then move klepsydra's pin in `scripts/ci-gate-finished.sh`; klepsydra#621 and #1064 hold that state.
- Tests and mutants of `hygiene.py` run only in a `bwrap` box without `/home`, `/mnt` or the network. The recipe and the tools are in `~/.local/state/fleet-orchestrator/` (`sandbox-destructive-tests.md`, `hygiene-box/`).
- `/phylax:setup` (#716 is merged): #645 also asks for a message at the moment hooks are turned off in a session. The doctor sees the setting only when it runs. Not tried on Windows and macOS.
