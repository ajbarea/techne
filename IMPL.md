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
- ✅ 11-30 review round 3: the section is a strict whitelist. Inside `## cleanup` every
  non-blank line is a `- key: value` line or a config error; anywhere else a line that names
  cleanup, starts with prune or says prune off/on is a config error (headings, quotes, HTML
  blocks, tables, prose). Only a closed fence and a complete `<!-- -->` comment are ignored.
  NFKC plus invisible-character removal first.
- ✅ 11-30 review round 4: no comment starts in a fence; a fence inside the section is an
  error; a `prun*` key or "pruning is off" outside it is an error; Cyrillic/Greek look-alikes
  read as Latin. Class guard: tests/test_cleanup_section_differential.py renders 3,828
  generated files with markdown-it-py (2,955 show `## cleanup` + `prune: off`) and asserts
  each is read or refused. Mutation since 85af7dc: 333 killed, 0 survived, 5 equivalent.
  Read-only `check --no-dates` on 43 checkouts: same output.
- ✅ 11-30 review round 5: `letters()` reads a line as CommonMark renders it inline (character
  references decoded, raw tags dropped, code spans and backslash escapes kept literal), so
  `## clean&#117;p` + `- pr&#117;ne: off` is refused. Differential gains those shapes, an
  inline-letters check against markdown-it, and a canonical-section test that fails a
  refuse-everything reader. Mutation since e8ca235: 51 killed, 0 survived.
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
