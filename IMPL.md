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

- Also here, two leftovers of #682's last review: text after the filled-in path in a `python -m venv` `activate` is found, and the docs name files whose times were all renewed together.

- Run on five real repos (3 to 21 s each): no file in `.git` was made, removed or rewritten. In techne git renewed the date of 62 objects it already had.
- Each of 17 guards broken on purpose turns a test red.

## Next

- A second independent review, CI, merge. Then klepsydra's `fleet tidy` calls `hygiene.py --json --no-fetch`.
- #682 is merged (64dca236). `clean_finished_work` stays off until both accounts have it and the planted case is kept by the installed copy.
- Later: the looks of one run could outlast its deadline on a much larger roster (all of techne's checkouts take 115 s of 240 s).
- Later: every built docs site is held. A list written by the docs build would prove it.

## Verify

`uv run pytest tests/test_sisters_hygiene.py -k no_fetch`, then `make lint`.
