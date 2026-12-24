# The shared logger's masking: a name with no value (#663)

Branch `fix/applog-mask-663`, one PR to techne. Part of #654.

## Done

- `templates/shared/applog.py`, `_scrubbed`: after a name that is not secret, or whose value may be
  shown, the search goes on from the name's separator, not from the end of the gap after it. The gap
  can hold the escaped line end the next name is read by.
- One sample line with seven fields holds every writer to it: the four cases of #663, blank lines, a
  name before a comma, and JSON inside JSON.
- Two texts for the test of a hundred awkward objects: many names with no value, and one long gap.

## Known gaps

- `multiprocessing` prints a worker's crash itself and calls no hook, so the worker's work belongs in
  `applog.unit`. Message text, exception text, command
  lines and strings that do not start as JSON does are not searched for secrets, nor is a header
  kept as `{"name": ..., "value": ...}`.
- In a text that is not whole JSON, a `name=value` runs on over an escaped line end and stops at a
  bracket, so `token=x\npassword: ab)rest` shows `)rest`. The Rust and shell writers do the same.
- Nothing runs `sync_logger.py --check` by itself yet. klepsydra's copy of the samples changes with
  this one.

## Verify

`uv run pytest tests/test_applog.py tests/test_sync_logger.py`, then `make lint`.
