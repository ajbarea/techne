# The shared logger's masking: a value without quotes in cut-off text (#665)

Branch `fix/applog-cut-665`, one PR to techne. Part of #654.

## Done

- `templates/shared/applog.py`: a `name=value` or a pair's value that meets an escaped line end is
  masked to the end of the text, as one that opens a bracket already was. In a JSON text cut short, a
  `name=value` that meets a closing bracket is too: the bracket may be the secret's own.
- One sample line with fifteen fields holds every writer to it, and a second one holds them to a name after an escaped
  backslash (`login:\\token=`), which the Rust and shell writers read without its first letter.
- The repair only makes a mask longer, so it cannot show what was hidden.

## Known gaps

- A pair's value, `('token', ab)rest`, and one in an object's text, `Cfg(token=ab)rest`, still end at a
  closing bracket, since there it most often is the end. So does `'token'=ab)rest` in whole JSON.
- `multiprocessing` prints a worker's crash itself and calls no hook, so the worker's work belongs in
  `applog.unit`. Message text, exception text, command
  lines and strings that do not start as JSON does are not searched for secrets, nor is a header
  kept as `{"name": ..., "value": ...}`.
- Nothing runs `sync_logger.py --check` by itself yet. klepsydra's copy of the samples, and its Rust
  and shell writers, change in a PR of their own.

## Verify

`uv run pytest tests/test_applog.py tests/test_sync_logger.py`, then `make lint`.
