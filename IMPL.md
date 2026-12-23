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

## Next

1. `logcheck.py`: the false alarm on techne's own `docs_hooks/package.json`, and `no-log-setup`.
2. The gaps in `references/standard.md`; SKILL.md, docs page, README.
3. CI on Windows and macOS for `tests/test_applog.py`; cost per call; one independent review.

## Verify

`uv run pytest tests/test_applog.py tests/test_sync_logger.py tests/test_logcheck.py`, then
`make lint guards test-hooks-oldest`.
