# techne — Implementation scratchpad

The work in flight right now: current branch, slice, what is done, what is next, how to verify.
Forward plans live in [ROADMAP.md](./ROADMAP.md); finished work lives in git and GitHub. The
cleanup check holds this file to 50 lines.

## Branch fix/hygiene-538-503 (issues #538, #503), 12-08

**Slice:** sisters hygiene.py. (1) `--apply`/`--auto` must never delete a branch another worktree
still has checked out (or is rebasing/bisecting), and the survey names an orphaned worktree.
(2) A worktree whose index equals the tree of commit C inside the merged PR's head, with nothing
unstaged or untracked, is named "stale index: files match commit C, inside merged PR #N" and is
safe: execute detaches its HEAD at C (index = HEAD = files), then a plain `worktree remove`.
(3) klepsydra's `fleet/tests/shards` counts as build output (a root-anchored global entry;
a per-repo skill-context hint was built, then dropped after four review rounds of CommonMark gaps).

**Input matrix** (N sharers x head x tree x PR) -> expected:
| N | head | tree | PR | expected |
|---|---|---|---|---|
| 1 | attached | clean | merged | remove wt + branch (CAS on tip) |
| 2-3 | attached | all clean | merged | each wt removed; branch deleted only with the last |
| 2 | attached | one dirty, one clean | merged | clean wt removed, branch kept for the held one |
| 2 | one is the main checkout | clean | merged | wt removed, branch kept |
| 2 | other worktree rebasing the branch | clean | merged | wt removed, branch kept |
| 1-2 | attached | staged = tree of C in PR head | merged | named stale index; removed (detach at C) |
| 1 | attached | staged + real edit / + unstaged / + untracked | merged | held, N uncommitted |
| 1 | attached | staged = tree of C | closed / none | held (no proof without a merged PR) |
| 1 | orphaned (ref gone) | index = tree of C in PR head, HEAD reflog commits reachable | merged | named orphaned; removed, no ref op |
| 1 | orphaned | index matches no PR commit | merged | named orphaned, "K file(s) differ from PR head", held |
| 1 | orphaned | any | closed / none | named orphaned, held |
| 1 | detached | clean, in default | none | remove (no branch op) |
| 1 | detached | staged | none | held |

**Done:** PR #543 reviewed r1-r13 + a final verify pass (clean of Blocking/Should-fix);
squash auto-merge queued on CI green (closes #538 #503). Applied the fixed survey's plan: 5
worktrees removed (techne headless-fix-394r5; klepsydra headless-ci787h2, headless-v787h,
rot-770, trace-1202). Follow-ups: #545 (gaps on every removal path), #547 (lows).

**Next:** none on this branch once it merges. techne headless-fix-394r6 stays held: its HEAD
reflog names c7abdb34e66a, which neither PR #394 nor main holds (AJ decides).

**Verify:** `uv run pytest -n 4 tests/test_sisters_hygiene.py`; `make lint`.
