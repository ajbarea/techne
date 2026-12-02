# techne — Implementation scratchpad

The work in flight right now: current branch, slice, what is done, what is next, how to verify.
Forward plans live in [ROADMAP.md](./ROADMAP.md); finished work lives in git and GitHub. The
cleanup check holds this file to 50 lines.

## Branch logging/sota-2612 (logging standard, 2026-12 refresh)

**Slice:** the standard refreshed to December 2026 practice (stable dotted event names with
OpenTelemetry field names; env carrier Stable; span events deprecated; LOG014; retention) and a
new `refusal-without-inputs` check: a guard that refuses logs both values it compared and the
failed test, at warning (from klepsydra#641).

**Done:** standard + SKILL + docs; logcheck rule for Python, Rust, JS and shell with fixtures;
shell test files (`test_*.sh`, `*_test.sh`, `.bats`) now count as tests for every line rule;
a one-word `echo denied` on stdout is a function's result, not a message. Hand mutants over
each clause of the rule. Standard trimmed (gate counter 1629 of 1800 words).

**Next:** `make lint`, suite, PR, elenchus with an independent reader, merge. The workflow
tracing work (event schema, `fleet trace`) builds on this in a second PR.

**Verify:** `uv run pytest -q tests/test_logcheck.py`; `make lint`;
`python3 plugins/techne/skills/logging/scripts/logcheck.py --summary <sister>...`.
