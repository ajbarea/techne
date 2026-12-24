# The logging check finds a drifted copy of the shared logger (#654)

Branch `feat/logger-drift-654`, one PR to techne (#673). Part of #654.

## Done

- `logcheck.py` has a rule `logger-copy-drift`: a tracked copy of `applog.py`, `log_schema.json` or `log_samples.jsonl`
  that differs from the file beside the script, or has another name. `/techne:logging` and the sisters sweep (check 16)
  already run this script, so nothing new has to be started.
- A repo's own file of the same name, a file that only cites techne's folder, a repo with no copy, a link, a vendored
  folder and other line ends are no finding.
- `copies()` asks git for the three file types only, whatever the user's git settings (`submodule.recurse`, `color.ui`).
  A git error there costs this rule a warning, not the whole check.
- Both review rounds are answered (r1: 1 Blocking, 2 Should-fix, 5 nits; r2, the last: 2 Should-fix, 3 nits).

## Next

- CI, merge. In klepsydra the copy comes with its Rust and shell writers.

## Known gaps

- A copy deleted from the folder but not yet committed is reported by `sync_logger.py --check` only.
- The sweep reads each sister's checkout as it is on the PC, so a checkout behind its main can be reported wrongly.
- phylax's own redactor knows only the older Slack forms, and misses a token after an escaped newline: next PR.

## Verify

`uv run pytest tests/test_logcheck.py tests/test_sync_logger.py tests/test_applog.py`, then `make lint`.
