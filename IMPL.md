# One shared logger: step 1 of #654

Branch `feat/shared-logger`, one PR to techne ("Part of #654"). No other repo changes here.

## Done

- `plugins/techne/skills/logging/templates/shared/`: `applog.py` (the logger, one file, Python 3.9+),
  `log_schema.json` and `log_samples.jsonl` (what a line must be, for writers in any language).
- `scripts/sync_logger.py` places copies and checks them; `_shared/synced_copy.py` is the part it
  shares with docs-site's `sync_shared.py`.
- Eight processes writing and rotating at once: no line lost or split on ext4, on a Windows drive
  mounted in WSL, and under Windows Python on NTFS. Without the lock the last two lose lines, so the
  logger reads the file system's type and takes a lock for every write there.
- Masking, rotation and lock guards each mutated by hand; every mutant fails a test.
- `logcheck.py`: a Node script that never logs to the console needs no `no-console` rule;
  `no-log-setup` finds an installed command that does outside work or logs, and sets nothing up.
- The gaps in `references/standard.md`, SKILL.md and the docs page. CI runs `tests/test_applog.py`
  on Windows and macOS.

- Five independent review rounds; every Blocking and Should-fix finding is fixed with a test.

## Known gaps

- `multiprocessing` prints a worker's crash itself and calls no hook, so the worker's work belongs in
  `applog.unit`. Message text, exception text, command
  lines and strings that do not open with `{` or `[` are not searched for secrets, nor is a header
  kept as `{"name": ..., "value": ...}`.
- Nothing runs `sync_logger.py --check` by itself yet.

## Next

Green CI and the owner's merge. Steps 2 to 4 of #654 are other PRs.

## Verify

`uv run pytest tests/test_applog.py tests/test_sync_logger.py tests/test_logcheck.py`, then
`make lint guards test-hooks-oldest`.
