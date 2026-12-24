# Published token forms are masked in any text (#654)

Branch `feat/log-token-formats-654`, one PR to techne. Part of #654.

## Done

- `applog.py` masks Anthropic, GitHub, AWS and Slack tokens in one pass over the finished line and over what it says on
  stderr, so no field, name or message is missed. A text cut through a token keeps none of it.
- The rules are in `log_schema.json` (`x-tokens`), three shared samples pin them, and the tests build every kind at its real
  length from pieces: a scanner refuses a commit that holds one, and GitGuardian looks at each commit of a PR.
- phylax's denial log knows GitHub's newer App token (`ghs_`, app id, `_`, JWT), which it kept whole before.

## Next

- Both review rounds are answered (0 Blocking; round 2 found four nits). CI, merge.
- The same in klepsydra's Rust and shell writers, with the new samples; then `sync_logger.py` for the copies in keryx,
  ariadne, pharos and klepsydra.
- Nothing runs `sync_logger.py --check` by itself yet.

## Known gaps

- No name=value guessing in plain text: `password=hunter2` in a message stays.
- A Slack browser cookie (`xoxd-`) that is already URL-decoded can hold `/`, `+` and `=`; its end stays.
- phylax's own redactor knows only the older Slack forms, and misses a token after an escaped newline.
- Python prints an uncaught error on the terminal by itself, tokens and all. The log line is masked.

## Verify

`uv run pytest tests/test_applog.py tests/test_sync_logger.py tests/test_denial_log.py`, then `make lint`.
