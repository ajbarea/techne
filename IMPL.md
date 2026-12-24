# phylax check_sent_drafts (#660)

Branch `feat/sent-draft-check`, one PR to techne ("Closes #660"). A Stop hook refuses a final
message, once, that calls an email unsent when no call since the user's last message looked at the
drafts.

## Done

- `plugins/phylax/hooks/sent_drafts.py`, option `check_sent_drafts` (off by default), wired in
  hooks.json, plugin.json, the doctor, docs and README. `record_denial(pending=False)` in
  `denial_log.py`: a refused Stop has no next call.
- Wording tuned on half of a private corpus of real final messages, then labelled by hand on the
  other half; the numbers are in the PR. The corpus is private: quote none of it here.
- `tests/test_sent_drafts.py`: wording, which calls count, whose message is the last, reading from
  the end, and the hook through hooks.json. Mutation run with `scripts/mutation.py --module`.
- Several Stop hooks at once, measured on Claude Code 2.1.354 with a fake API: all run to the end,
  one refusal is enough, every reason arrives in the same request, and the next stop has
  `stop_hook_active` true for all of them.

## Known gaps

- When another plugin's Stop hook refuses first, the follow-up message is not checked.
- Listings by a subagent or a script are not seen. English wording only.
- agy and Copilot run no Stop hook of phylax's (#377).

## Next

Reviews are finished (14 rounds; what was left is in the PR's Limits). CI, then the merge.

## Verify

`uv run pytest tests/test_sent_drafts.py tests/test_phylax_conformance.py`, then
`make lint guards test-hooks-oldest`.
