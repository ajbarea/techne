# The automatic cleanup keeps hand-written files in build folders (#682)

Branch `fix/build-output-682`, one PR to techne. Closes #682. Asked for by ajbarea/klepsydra#621, whose planted cases found it.

## Done

- `hygiene.py --auto` deleted a merged worktree with a hand-written `build/handmade.rs`: a folder's name alone made its files build output.
- `build_output.py` turns the question round: every file must be proven to be a tool's (layout, marker, installer's list, or a copy of a file in the default branch). No proof, an unreadable folder or
  no answer from git keeps the worktree, and the report names the file. Asked in the survey and again just before a removal.
- `out`, `build`, `htmlcov` and `mutants` have no proof but copies. On this PC `out/` holds experiment results.
- Measured read-only on 185 real checkouts: 143 have build folders, 29 are now held, 12 of those over results or documents in `out/`.
- Each of 38 guards broken on purpose turns a test red.

## Next

- Independent reviews until one is clean, CI, merge. The `clean_finished_work` option stays off until then, until the plugin is updated on both accounts, and until the planted case is kept live.
- Later: a techne docs site is held over its `.md` and `llms*.txt` files, because the build leaves no list of what it wrote.

## Verify

`uv run pytest tests/test_build_output.py tests/test_sisters_hygiene.py -n 2`, then `make lint`.
