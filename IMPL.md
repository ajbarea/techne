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
  (`make guards`, `.github/actions/cleanup`); `cleanup-weekly.yml` runs the dated half.
  klepsydra#514 imports `transient_status`/`Transient.expired`/`done_sections`.
- ✅ Reader rounds 1-2, verify rounds 3-6, mutation runs 2-8, Heph r1, #414 (git log).
- ✅ 11-30: merged origin/main, renumbered 18 → 19 (#257 → 20, #259 → 21). agy first pass:
  S1 a quoted retry value is no count (package.json dependencies pass); S2 a repo's own
  `- prune: off (registered report)` exempts its ROADMAP in CI (reproduced first); nits: a
  `retries()` getter, `retries(0)`, `retryTimes(0)` and a "not flaky" reason are no markers.
- ✅ 11-30 review rounds 1-6 (fresh Opus each; detail in the PR thread and git log): the
  `## cleanup` section is a strict whitelist read as CommonMark renders it (any case, BOM,
  UTF-16, CRLF, fences, comments, character references, inline tags, indented code); prune
  refuses an assume-unchanged/skip-worktree ROADMAP; runner retry flags and config files read.
  tests/test_cleanup_section_differential.py checks 7,576 generated files against markdown-it-py.
- ✅ 12-01 round 7 (CI red): `.github/workflows/cleanup.yml` (a reusable workflow on
  `job.workflow_sha`, which actionlint 1.7.12 rejects) became `.github/actions/cleanup`, a
  composite action that runs the script beside it at the caller's pinned ref; callers check out,
  then `uses: ajbarea/techne/.github/actions/cleanup@<sha>` (docs/conventions.md). The 14
  changed-line survivors (read_bytes flags, errno-less OSError, read bound; prune word; roster
  `.git` suffix; prune git calls) are killed by tests or by dropping the redundancy behind them
  (local run on those lines: 122/122 killed). Review r7 (fresh Opus): the action refuses a
  workspace with no work tree and a `dates` other than true/false; validate.yml runs it on every
  PR; tests/test_cleanup_action.py runs its step as a runner does. Verify pass: clean.
- 📋 Open:
  1. Nits left by design: freshness enforces both dates when a file carries both; `prune
     --apply` keeps no copy (git is the record); with no git on PATH, checkout fetches files
     without .git and the action refuses (no sister uses `container:`).
  2. sphragis needs `- prune: off (registered report)` in its `## cleanup` before it adopts
     the CI gate (its own PR).
  3. N5: a Windows leg for the cleanup tests (skipif mkfifo/symlink cells; windows-latest job
     in validate.yml).
  4. CodSpeed rerun after the push (upstream CDN error). Heph r2, then merge. After merge: the
     private settings repo's #56, then repin klepsydra#514's ci.yml techne ref to the merge SHA.
- Follow-ups filed: #391.
- Verify: `make lint`; `uv run pytest tests/test_cleanup_check.py tests/test_cleanup_markdown.py
  tests/test_cleanup_action.py tests/test_lessons.py tests/test_bug_classes.py`; `make guards`.
