# epistole: send_draft sends only the approved text (#658)

Branch `fix/send-draft-exact`, one PR to techne. It replaces #659, which judged any HTML by what a
reader would see.

## Done

- `send_draft` needs the approved `body`, and takes `html` and `signature` as `update_draft` does. It
  builds the message again with `mime.build` and compares every header, part and text with the draft
  (`server.py`, `_facts`). Anything epistole did not write is refused, and both texts are shown.
- A reply is built again from the message it answers, read from the draft's thread.
- Only line ends, trailing newlines, the transfer encoding, boundaries, `Received`, `Date`,
  `Message-ID` and the account's own name in From may differ.

## Known gaps

- Google does not document how Gmail stores a draft. If it changes anything else, the send is
  refused and the reply names it. One live create and send to oneself would settle it.
- Attachments are checked by name and type, not by content.

## Verify

`uv run pytest tests/test_epistole*.py`, then `make lint`.
