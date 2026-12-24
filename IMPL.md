# The shared logger's masking: a name with no value (#663)

Branch `fix/applog-mask-663`, one PR to techne. Part of #654.

## Done

- `templates/shared/applog.py`, `_scrubbed`: after a name that is not secret, or whose value may be
  shown, the search goes on from the name's separator, not from the end of the gap after it. The gap
  can hold the escaped line end the next name is read by.
- One sample line with six fields holds every writer to it: the four cases of #663, blank lines, and
  JSON inside JSON.
- Two texts for the linear-time test: many names with no value, and one long gap.

## Known gaps

- `multiprocessing` prints a worker's crash itself and calls no hook, so the worker's work belongs in
  `applog.unit`. Message text, exception text, command
  lines and strings that do not start as JSON does are not searched for secrets, nor is a header
  kept as `{"name": ..., "value": ...}`.
- Nothing runs `sync_logger.py --check` by itself yet. klepsydra's copy of the samples changes with
  this one.

## Verify

`uv run pytest tests/test_applog.py tests/test_sync_logger.py`, then `make lint`.
