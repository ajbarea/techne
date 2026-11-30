# techne — Implementation scratchpad

The work in flight right now: current branch, slice, what is done, what is next, how to verify.
Forward plans live in [ROADMAP.md](./ROADMAP.md); finished work lives in git and GitHub. The
cleanup check holds this file to 50 lines.

## Cleanup check (branch feat/cleanup-check-390, issue #390, PR #394)

- Slice: `plugins/techne/_shared/cleanup.py` + sisters check 19 (main took 18 for citation
  metadata, #428). Parts: roadmap (done-log, 300 lines), impl (50), agents (200 lines / 25,000
  bytes), transient (owner + expires/reviewed), rules (a `### slug:` entry dated within 90
  days), flaky (retry markers need `quarantine: until` within 30 days). `done-log` and `prune`
  (refuses untracked/dirty/linked ROADMAP, `prune: off`, config errors, a `registered_report`
  sister from any worktree or clone, an unreadable roster). `--no-dates` = the PR gate
  (`make guards`, `.github/workflows/cleanup.yml`); `cleanup-weekly.yml` runs the dated half.
  klepsydra#514 imports `transient_status`/`Transient.expired`/`done_sections`.
- ✅ Reader rounds 1-2, verify rounds 3-6, mutation runs 2-8, Heph r1 and the #414 survivor
  cells done (history in git log; equivalents in mutation/equivalent.toml).
- ✅ 11-30: merged origin/main (7 conflicts; equivalents and pyproject dev deps unioned,
  uv.lock re-locked), renumbered 18 → 19 everywhere; issues #257 → check 20, #259 → check 21
  (titles edited, comment on each).
- ✅ 11-30 agy first pass (PR comment): S1 a quoted retry value is no count, so package.json
  `"retry": "^0.13.1"` / `"async-retry"` / a `test:retry` script pass; mocha `"retries": 2`
  still found. S2 reproduced (empty HOME → finding, rc 1); a repo's own `## cleanup`
  `- prune: off (registered report)` now exempts its ROADMAP in CI; plain `prune: off` does
  not. Nits fixed: `.retries()` getter and `retries(0)` / `retryTimes(0)` are no markers; a
  skip reason saying "not flaky" / "non-flaky" is no marker. Each guard mutation-checked by hand.
- 📋 Open:
  1. Nit left by design: freshness enforces both dates when a file carries both (a future
     `expires` does not excuse a stale `reviewed`); expires-only already needs no review.
  2. Nit left by design: `prune --apply` keeps no copy; git history is the record and prune
     refuses an untracked or dirty ROADMAP.
  3. sphragis needs `- prune: off (registered report)` in its `## cleanup` before it adopts
     the CI gate (its own PR).
  4. Mutation run on the changed functions: `flock -o /tmp/fleet-heavy.lock timeout 3000 uv run
     --no-sync python scripts/mutation.py --changed-since a91dfcc --module
     plugins/techne/_shared/cleanup.py --workers 4`.
  5. N5: a Windows leg for the cleanup tests (skipif mkfifo/symlink cells; windows-latest job
     in validate.yml).
  6. Independent review until clean, then merge. After merge: the private settings repo's
     #56, then repin klepsydra#514's ci.yml techne ref to the merge SHA.
- Follow-ups filed: #391.
- Verify: `make lint`; `uv run pytest tests/test_cleanup_check.py tests/test_cleanup_markdown.py
  tests/test_lessons.py tests/test_bug_classes.py`; `make guards`.
