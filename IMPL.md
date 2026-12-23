# send_draft sends only the approved text (#658)

Branch `fix/send-draft-body`, one PR to techne that closes #658.

## Done

- `plugins/epistole/epistole/visible.py`: what a reader of a draft sees, from its plain and its HTML
  version, read by allow-list. Anything that could hide, strike out or reorder words is refused.
- `send_draft` takes the approved text as `body`, a required argument, and refuses a draft unless both
  versions say it. A refusal shows both texts; a send quotes the text that went out.
- `create_draft` and `update_draft` print the whole text, signature included, and say when
  `send_draft` would refuse the draft.
- The plain signature names its link targets and images, as the HTML does.
- Each check was broken once by hand and a test failed; random HTML drew the same words in Chromium.

## Known gaps

- Gmail's own plain version of lists, headings and emoji is not documented. A draft edited in Gmail
  that holds them may be refused; `update_draft` with the approved text writes both versions again.
- Attachments are checked by name, not by content.

## Next

Independent review until a clean round, green CI, then the owner's merge. After the merge, one
`create_draft` in each account shows whether its real signature can be read.

## Verify

`uv run pytest tests/test_epistole_visible.py tests/test_epistole_server.py tests/test_epistole_mime.py
tests/test_epistole_packaging.py`, then `make lint`.
