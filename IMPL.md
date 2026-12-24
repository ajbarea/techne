# phylax's denial log redacts two more places a token can stand (#654)

Branch `fix/phylax-redact-654`, one PR to techne. Part of #654.

## Done

- A refused call with no `command` (an Agent call, a draft) is logged as the text of its whole input. That text writes a
  line end as the two characters `\n`, so the n hid where a token starts. `shown()` redacts the text as main does (no quote undone first: that
  let a rule take the quote of the next secret), then again with its escapes undone. The row shows real line ends. (Redacting each string alone, the first version, lost a key that
  spans two strings.)
- Slack's `xapp-`, `xwfp-` and `xoxd-` tokens are redacted, and `xoxc-` and `xoxe-`, which main's `xox` rule leaves out.
- A token right after a written-out `\n`, `\t`, `\r` or `\u000a` is redacted, in a command too.
- **The rule that ends the loop**: main's rules run first, word for word, and everything new runs after all of them
  (`ESCAPED_VALUE`, `LATE_PATTERNS`) and only takes text away. Seven rounds found cases where a new rule among main's took a
  name or a quote that main's next rule needed. The one change inside main's list is KEY='s mark, `=[redacted]`, where it
  took only the backslash of an escaped quote; `ESCAPED_VALUE` hides the rest of that value.
- The real hook on a refused Agent call with both tokens: main writes both, this branch neither.

## Next

- CI, merge. The eighth reader found nothing that main hides, no crash and no slow input. What it named is fixed or a limit; the rest is #675.

## Known gaps

- Quotes that patterns cannot read, as on main: the PR lists them, and #675 is the parser that would.
- `api_key: value` without quotes stays, as before. A secret in no known form stays, as the module says. A Slack name with a digit (`xapp-config-2026`) is redacted too.

## Verify

`uv run pytest tests/test_denial_log.py`, then `make lint`.
