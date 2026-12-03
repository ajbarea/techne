# techne — Implementation scratchpad

The work in flight right now: current branch, slice, what is done, what is next, how to verify.
Forward plans live in [ROADMAP.md](./ROADMAP.md); finished work lives in git and GitHub. The
cleanup check holds this file to 50 lines.

## Branch feat/workflow-trace (issue #486), paused 12-02 for the IAAI-27 deck

**Slice:** phylax denials join the fleet trace: `jsonl_log.append` writes `ts` in UTC with ms
and, under a valid W3C `TRACEPARENT`, `trace_id` + `span_id`; standard gains "a unit of work is
one trace" (env carrier, launcher drops TRACEPARENT, caller_session, claude-code#99607).

**Done:** code, docs/plugins/phylax.md, standard.md, tests in tests/test_denial_log.py (valid
context stamped, six invalid shapes write nothing, UTC not local-marked-Z). Committed WIP 12-02.

**Base:** stacked on logging/sota-2612 (PR #487). After #487 merges: `git rebase origin/main`
(drop the two sota commits if they conflict), resolve standard.md against main.

**Next:** run `uv run pytest -q tests/test_denial_log.py`, `make lint`; mutation-check
`trace_fields` (zero ids, fullmatch); PR (label enhancement, engine:opus, assignee ajbarea,
Part of #486); elenchus HIGH tier (phylax = guard code): `/code-review medium` + fresh Opus
reader, review until clean; merge; reinstall phylax so the live hook logs (installed 11-16
build lacks denial logging).

**Verify:** `uv run pytest -q tests/test_denial_log.py`; `make lint`.
