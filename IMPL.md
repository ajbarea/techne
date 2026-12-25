# IMPL

## Branch test/no-live-targets: no test can reach real files

- **Slice** (test setup only): `tests/test_quality_run.py` moves every folder `quality/run.py` names under its work folder, where the finished paid runs are kept, to one of each test's own.
- **Verify**: `uv run pytest tests/test_quality_run.py`
- **Next**: PR, a fresh Opus review until one is clean, merge.

## A read-only survey: `hygiene.py --no-fetch`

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

- Reviews two to four: no copy of a default branch that moved is proof; every index is read through a copy that keeps its time; origin's main is read by its full name, as a tag or a
  local branch can be called `origin/main`; a merged worktree with a submodule is held; the whole survey stores its objects in a throwaway folder.
- **12-24 and 12-25: breaking the guard against `--no-fetch --auto` ran the real cleanup from its own test, and three merged worktrees went.** Their commits are on GitHub. Now every
  test has an empty home and starts in an empty folder, `hygiene.py` is loaded without a roster, and a removal on the real roster fails its test (`tests/conftest.py`). Only Playwright's
  browsers and rustup are passed on. New bug class: `live-ammunition-test`.
- Mutants of `hygiene.py` run only in a `bwrap` box where `/home`, `/mnt` and the network do not exist. All 71 guards caught there.
- Fifth review: a worktree of another clone at a finished one's old place is held.
- Reviews six to eight kept finding ways to lose a worktree that was moved, so (the orchestrator's decision) no mode removes the record of a gone folder or its branch any more: they
  are listed as held, one line per repo. Held too: a folder two records name, one that lost its `.git`, one reached through a link. Ninth: a branch that is an alias is never removed
  (deleting it deleted the branch it names), and files under the user's own clean filter hold a worktree. The installed plugin has these faults: once merged, tell the orchestrator, who updates both accounts.

## Next

- An eleventh independent review (in the box), CI, merge. Then klepsydra's `fleet tidy` calls `hygiene.py --json --no-fetch`.
- `clean_finished_work` stays off until removals go to klepsydra's holding folder and can be undone, and until #545 and #685 are closed: older faults the reviews found, which do
  not hold this merge.
- Later: the looks of one run could outlast its deadline on a much larger roster (all of techne's checkouts take 115 s of 240 s).
- Later: one unreadable worktree makes its whole repo an error, and `--auto` then skips the repo without a word. A worktree folder whose name is not UTF-8 stops the whole report.
- Later: every built docs site is held. A list written by the docs build would prove it.

## Verify

`uv run pytest tests/test_sisters_hygiene.py -k no_fetch`, then `make lint`.
