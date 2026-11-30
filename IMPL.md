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
- ✅ 11-30: merged origin/main, renumbered 18 → 19 (#257 → 20, #259 → 21). agy first pass:
  S1 a quoted retry value is no count (package.json dependencies pass); S2 a repo's own
  `- prune: off (registered report)` exempts its ROADMAP in CI (reproduced first); nits: a
  `retries()` getter, `retries(0)`, `retryTimes(0)` and a "not flaky" reason are no markers.
- ✅ 11-30 review round 1 (independent Opus, f002f9b): the `## cleanup` heading is read in
  any case, from a BOM, UTF-16 (repo_kind.decode) or CRLF file, outside fences, with fenced
  keys ignored; a near-miss heading (`## cleanup:`, `### cleanup`, `##cleanup`) or a second
  section is a config error, so prune refuses. prune refuses an assume-unchanged or
  skip-worktree ROADMAP (`git ls-files -v`). A runner's `--retries`/`--retry` N is a retry
  marker (curl/pip are not); `.mocharc.*`, `cypress.json`, `wdio*.conf.*` and wdio's
  `specFileRetries` are scanned. `Config.registered` is a property of `prune_off`, so the
  mutmut_8 survivor is gone. File-mode test added. `scripts/mutation.py --changed-since
  85af7dc --module plugins/techne/_shared/cleanup.py` exits 0: 161 killed, 5 equivalent.
- 📋 Open:
  1. Nit left by design: freshness enforces both dates when a file carries both (a future
     `expires` does not excuse a stale `reviewed`); expires-only already needs no review.
  2. Nit left by design: `prune --apply` keeps no copy; git history is the record and prune
     refuses an untracked or dirty ROADMAP.
  3. sphragis needs `- prune: off (registered report)` in its `## cleanup` before it adopts
     the CI gate (its own PR).
  4. N5: a Windows leg for the cleanup tests (skipif mkfifo/symlink cells; windows-latest job
     in validate.yml).
  5. Independent review until clean, then merge. After merge: the private settings repo's
     #56, then repin klepsydra#514's ci.yml techne ref to the merge SHA.
- Follow-ups filed: #391.
- Verify: `make lint`; `uv run pytest tests/test_cleanup_check.py tests/test_cleanup_markdown.py
  tests/test_lessons.py tests/test_bug_classes.py`; `make guards`.
