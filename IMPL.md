# phylax's log lines have the shared log schema's keys (#654, step 3)

Branch `feat/phylax-log-shape-654`, one PR to techne. Part of #654.

## Done

- `plugins/phylax/hooks/jsonl_log.py` writes the schema's keys before each row's own: a denial is WARN, its next call
  INFO, a secret found WARN, a scan with no verdict ERROR,
  a final message `check_sent_drafts` could not check WARN. The rows' old keys and `event` names are unchanged, so
  `doctor.py` and klepsydra's `trace.py` read both.
- It stays a writer of its own: a hook logs one line in its life, and applog would add a start and a stop line.
- `secret-gate.jsonl` drops `outcome`: its values broke the schema, and `event` says the same. Nothing read it.
- Two processes that find the log full no longer both rename it, which put a new log over the one just kept. A drive
  without locks still rotates. The cap is 1 MB, as applog's.
- `assert_log_line` (tests/conftest.py) compares a hook's whole line and validates it against the schema.
- Review round 1 and the first mutation run (13 survivors) are answered. Round 2 found one stale number
  in the docs and three nits, all fixed. The second mutation run left one survivor: `log_refusal` now takes
  the outcome's name, not a flag. Next: CI, merge.

## Known gaps

- Commands and reasons are redacted by `denial_log.py`, not by the shared masking rules. Published token formats in any
  text come to the shared logger, the Rust and shell writers and the samples together, in a PR of their own.
- Nothing runs `sync_logger.py --check` by itself yet.
- `multiprocessing` prints a worker's crash itself and calls no hook, so the worker's work belongs in `applog.unit`.

## Verify

`uv run pytest tests/test_denial_log.py tests/test_secret_guard.py tests/test_phylax_doctor.py`, then `make lint`.
