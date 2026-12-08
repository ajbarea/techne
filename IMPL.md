# techne — Implementation scratchpad

The work in flight right now: current branch, slice, what is done, what is next, how to verify.
Forward plans live in [ROADMAP.md](./ROADMAP.md); finished work lives in git and GitHub. The
cleanup check holds this file to 50 lines.

## Branch feat/workflow-trace (issue #486), 12-08

**Slice:** phylax denials join the fleet trace: `jsonl_log.append` writes `ts` in UTC with ms
and, under a valid W3C `TRACEPARENT`, `trace_id` + `span_id`; the logging standard gains
"a unit of work is one trace" (env carrier, launcher drops TRACEPARENT, parent_trace,
caller_session, claude-code#99607). Sister work: klepsydra#804 (`fleet trace`), claude-prefs#76.

**Done:** rebased onto main after #487 merged; tests in tests/test_denial_log.py (valid context
stamped, invalid shapes write nothing, UTC); 5 mutants of `trace_fields`/`utc_now`, all caught.

**Next:** PR (enhancement, engine:opus, assignee ajbarea, Part of #486); elenchus high tier
(phylax = guard code): code-review medium + fresh Opus reader until clean; merge; reinstall
phylax so the live hook logs.

**Verify:** `uv run pytest -q tests/test_denial_log.py`; `make lint`.
