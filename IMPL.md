# techne — Implementation scratchpad

The work in flight right now: current branch, slice, what is done, what is next, how to verify.
Forward plans live in [ROADMAP.md](./ROADMAP.md); finished work lives in git and GitHub. The
cleanup check holds this file to 50 lines.

## Branch logging/sota-2612 — PR #487 (issue #486), paused 12-02 for the IAAI-27 deck

**Slice:** logging standard refreshed to 2026-12 practice, plus logcheck's `refusal-without-inputs`
rule (a refusal logs the values it compared and the failed test, at warning).

**Done:** standard + SKILL + docs; logcheck rule for Python, Rust, JS, shell. Elenchus round 1
(Opus reader) found 4 Should-fix, all fixed in 0271f3f: counts, labels, negations, usage text and
`$(echo ..)` are no refusal (`refusal_in`); shell test files keep `secret-in-log`
(`Report.limited_to`); the fix message says a secret or digest is named, never shown; LOG014 is
ruff 0.12; PR body corrected (2 of 4 sister hits real). 282 tests pass; each new guard mutated
by hand, all caught. Residual false positive ("a forbidden word") is in the PR's deferred ledger.

**Next:** round 2 reader died on the 5-hour limit before reporting: re-dispatch a FRESH Opus
reader (elenchus, light tier) with round-1 classes (over-broad-trigger,
remedy-conflicts-with-security-floor, unmirrored-parallel-guard, claim-code-drift) to verify
0271f3f. Clean → check CI green → squash-merge. Then the sister branch feat/workflow-trace
(worktree trace-1202: phylax denials carry trace_id/span_id and UTC ts) rebases on main → PR.

**Verify:** `uv run pytest -q tests/test_logcheck.py`; `make lint`;
`python3 -I plugins/techne/skills/logging/scripts/logcheck.py --summary techne klepsydra pharos sphragis`.
