# A read-only survey: `hygiene.py --no-fetch`

Branch `feat/hygiene-no-fetch`, one PR to techne. For klepsydra#621: its cleanup report asks `hygiene.py` what is finished, and a report must change nothing.

## Done

- Measured on planted repos: a survey changed 11 paths in `.git`. `git fetch --prune` drops the refs and reflogs of branches deleted on GitHub, and the check for an open PR that
  already landed stores a merge tree among the repo's objects.
- `--no-fetch` skips the fetch and reports a partial clone as an error (reading one can fetch). It is refused with `--apply`, `--auto` and `--hook`.
- The merge tree goes to a throwaway object folder in every mode, through `scratch_objects()`, which `index_tree()` now uses too.
- Tests: every file of the clone and its origin is the same after a survey; work that landed since the last fetch is held; a partial clone; the refused pairs.

- First review: a verdict that rests on a ref origin has since moved is held (`git ls-remote`, which stores nothing); no file watcher is started; an open PR with commits this clone
  lacks is not called landed.

## Next

- Rebase on #683 when it merges (same file), a second independent review, CI, merge. Then klepsydra's `fleet tidy` calls `hygiene.py --json --no-fetch`.

## Verify

`uv run pytest tests/test_sisters_hygiene.py -k no_fetch`, then `make lint`.
