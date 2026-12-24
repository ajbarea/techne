# The logging check finds a drifted copy of the shared logger (#654)

Branch `feat/logger-drift-654`, one PR to techne. Part of #654.

## Done

- `logcheck.py` has a rule `logger-copy-drift`: a tracked copy of `applog.py`, `log_schema.json` or `log_samples.jsonl`
  that differs from the file beside the script, or has another name. `/techne:logging` and the sisters sweep (check 16)
  already run this script, so nothing new has to be started.
- A repo's own file of the same name, a repo with no copy, a link, and a vendored folder are no finding.
- Run on the five real repos: each copy matches, and a branch that changes two copies gets exactly those two findings.

## Next

- CI, one review round, merge. #672 changes the shared files: after it, each sister is a finding until its copy is synced.

## Known gaps

- A copy deleted from the folder but not yet committed is reported by `sync_logger.py --check` only.
- The sweep reads each sister's checkout as it is on the PC, so a checkout behind its main can be reported wrongly.

## Verify

`uv run pytest tests/test_logcheck.py tests/test_sync_logger.py`, then `make lint`.
