# phylax's denial log redacts two more places a token can stand (#654)

Branch `fix/phylax-redact-654`, one PR to techne. Part of #654.

## Done

- A refused call with no `command` (an Agent call, a draft) is logged as the text of its whole input. That text writes a
  line end as the two characters `\n`, so the n hid where a token starts. `shown()` redacts the text as main does (no quote undone first: that
  let a rule take the quote of the next secret), then again with its escapes undone. The row shows real line ends. (Redacting each string alone, the first version, lost a key that
  spans two strings.)
- Slack's `xapp-`, `xwfp-` and `xoxd-` tokens are redacted, and `xoxc-` and `xoxe-` by the older one.
- A token right after a written-out `\n`, `\t`, `\r` or `\u000a` is redacted, in a command too. Forms no ordinary name holds match
  anywhere; `sk-`, `sk_live_`, `xapp-` and the JWT keep their start rule, since `task-ant-colony-...` is a name.
- The token forms run after the rules that know a name, so a name such as `xapp-prod1-secret=` still hides its value. A value
  in escaped quotes (`KEY=\"...\"`) is hidden by `ESCAPED_VALUE`, after every other rule. Done inside the KEY= rule (rounds 1 to 3), the quote in
  `grep 'token=\"' f` ran to the next command's quote and uncovered its secret, at one depth of quoting or the next.
- The real hook on a refused Agent call with both tokens: main writes both, this branch neither.

## Next

- The seventh fresh reader, then one per round until a round is clean, CI, merge.

## Known gaps

- Quotes that patterns cannot read, as on main: the PR lists them, and #675 is the parser that would.
- `api_key: value` without quotes stays, as before. A secret in no known form stays, as the module says. A Slack name with a digit (`xapp-config-2026`) is redacted too.

## Verify

`uv run pytest tests/test_denial_log.py`, then `make lint`.
