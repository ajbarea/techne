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
- ✅ Reader rounds 1-2, verify rounds 3-6, mutation runs 2-8, Heph r1, #414 (git log).
- ✅ 11-30: merged origin/main, renumbered 18 → 19 (#257 → 20, #259 → 21). agy first pass:
  S1 a quoted retry value is no count (package.json dependencies pass); S2 a repo's own
  `- prune: off (registered report)` exempts its ROADMAP in CI (reproduced first); nits: a
  `retries()` getter, `retries(0)`, `retryTimes(0)` and a "not flaky" reason are no markers.
- ✅ 11-30 review rounds 1-2 (fresh Opus each): `## cleanup` read in any case, BOM, UTF-16,
  CRLF, outside fences; prune refuses an assume-unchanged/skip-worktree ROADMAP; runner retry
  flags read as commands (`--config retries=N`, `npm test --`, `\`-continued lines); config
  files `.mocharc.*`, `cypress.json`, `wdio*.conf.*`; sibling tested against a decoy module.
- ✅ 11-30 review rounds 3-5: the section is a strict whitelist. Inside `## cleanup` every
  non-blank line is a `- key: value` line or a config error; anywhere else a line that names
  cleanup, starts with prune or says prune off/on is an error. Only a closed fence outside
  the section and a complete `<!-- -->` comment are ignored. Lines are read as rendered:
  NFKC, invisible characters and look-alikes, character references, inline tags (code spans
  and escapes kept literal). tests/test_cleanup_section_differential.py checks 7,576
  generated files against markdown-it-py; a canonical section must read clean. Mutation:
  333 killed / 5 equivalent since 85af7dc, 51/51 since e8ca235. 31 checkouts: same output.
- ✅ 12-01 review r6: a section line CommonMark reads as indented code (4+ columns, tabs to 4,
  not continuing the key line above) or a comment-led HTML line is refused; the differential
  checks the reverse property (no prune off read where CommonMark shows none). Mutation: 17
  killed / 2 equivalent on the diff; stale doubt-line equivalent dropped (now killed).
- 📋 Open:
  1. Nit left by design: freshness enforces both dates when a file carries both (a future
     `expires` does not excuse a stale `reviewed`); expires-only already needs no review.
  2. Nit left by design: `prune --apply` keeps no copy; git history is the record.
  3. sphragis needs `- prune: off (registered report)` in its `## cleanup` before it adopts
     the CI gate (its own PR).
  4. N5: a Windows leg for the cleanup tests (skipif mkfifo/symlink cells; windows-latest job
     in validate.yml).
  5. Independent review until clean, then merge. After merge: the private settings repo's
     #56, then repin klepsydra#514's ci.yml techne ref to the merge SHA.
- Follow-ups filed: #391.
- Verify: `make lint`; `uv run pytest tests/test_cleanup_check.py tests/test_cleanup_markdown.py
  tests/test_lessons.py tests/test_bug_classes.py`; `make guards`.
