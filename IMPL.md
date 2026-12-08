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
(3) Per-repo `## sisters` `- regenerable: <path>` in skill-context (klepsydra fleet/tests/shards).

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
| 1 | orphaned (ref gone) | index = tree of C in PR head | merged | named orphaned; removed, no ref op |
| 1 | orphaned | index matches no PR commit | merged | named orphaned, "K file(s) differ from PR head", held |
| 1 | orphaned | any | closed / none | named orphaned, held |
| 1 | detached | clean, in default | none | remove (no branch op) |
| 1 | detached | staged | none | held |

**Done:** PR #543. Review r1-r5 (code-review medium + fresh Opus reader each round) fixed;
hand mutation checks after each round; scripts/mutation.py on cleanup.py's changed lines clean
(1 recorded equivalent). klepsydra#806 adds the shards hint. CI git 2.56 refuses a zero old value
on a dangling symref: the orphan detach passes none (deferred: no CAS there until git 2.46).

**Next:** round 6 (fresh pair) on the round-5 fixes until clean; verify pass; CI; merge; close
#538 #503; run the fixed survey over the sisters and report the held list; PR body refresh.

**Verify:** `uv run pytest -n 4 tests/test_sisters_hygiene.py tests/test_cleanup_section_differential.py`; `make lint`.
