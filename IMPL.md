# techne — Implementation scratchpad

The work in flight right now: current branch, slice, what is done, what is next, how to verify.
Forward plans live in [ROADMAP.md](./ROADMAP.md); finished work lives in git and GitHub. The
cleanup check holds this file to 50 lines.

## Branch feat/heavy-pool (klepsydra#423)

**Slice:** `quality/run.py` runs its setup and hidden-test commands in the fleet's heavy
pool (klepsydra's `fleet/heavy.sh`, found by `FLEET_HEAVY_SH` or beside `fleet` on PATH),
so the pool's memory check, line and run log cover the harness. The fcntl lock stays as
the fallback and around the seed-cache copies, on the same first slot (`heavy_lock_path`).

**Done:**
- `heavy_prefix`, `heavy_env`, `heavy_run`, `heavy_lock_path`, `held_by_caller`; both call
  sites (`workspace` setup, `hidden_tests`) go through `heavy_run`.
- Refusals and heavy.sh's own errors raise `HarnessError`; a run past `TEST_TIMEOUT`
  raises `TimeoutExpired` on both paths; waits in line are not run time.
- Tests in `tests/test_quality_run.py` (every test on a private `FLEET_HEAVY_LOCK`);
  hand mutation checks on each guard.
- Review: four rounds; round 4 clean, its Minors fixed (a09ec9a).

**Next:** one verify reader on the last fixes; PR linked with klepsydra's #423 PR.
Merge klepsydra first: the installed `fleet` must have the pool version for the
"waited W s" line.

**Deferred:** no Python-side time bound when a left-over child holds the pipes; which
path ran is not in run.json; scoring may now run beside another heavy job.

**Verify:** `uv run pytest -q tests/test_quality_run.py`; `make lint`.
