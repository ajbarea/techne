# techne — Implementation scratchpad

The work in flight right now: current branch, slice, what is done, what is next, how to verify.
Forward plans live in [ROADMAP.md](./ROADMAP.md); finished work lives in git and GitHub. The
cleanup check holds this file to 50 lines.

## Backlog burn-down (12-03): klepsydra + techne, resume state

**Brief:** `~/.local/state/fleet-orchestrator/task-backlog-1203.src`. Then klepsydra#715 (Athena).

**Closed with evidence (11):** klepsydra #490 #578 (dup #266), #30 #162 #227 (superseded);
techne #277 #316 #449 (done), #373 (dup #329), #434 (dup #306), #470 (dup #236).
**Kept open (lead wrong or partial):** klepsydra #150, #237, #349 (open PR #514 links it).
**Idea bucket, no `idea` label in either repo, left open:** klepsydra #157 #163 #272 #419 #435
#436 #452 #584 #657 #691; techne #228 #254 #320 #321 #362 #364 #365 #471.

**Fixed via PR, none merged yet:**

| PR | Closes | Review | Next |
|---|---|---|---|
| techne#489 (`bl-dokimasia`) | #118 | r1 clean; verify r2: \url spans lines as LaTeX does (fixed, see HEAD) | one verify pass on HEAD, CI, merge |
| techne#490 (`bl-sisters`) | #208 | r1 clean | CI `validate`, merge |
| klepsydra#716 (`bl-stage`) | #576 | r2 HOLD: a live worktree at the stage path loses its `.git` file (the new `rm -f`) and its work (destructive-op-reachability, 2nd round) | structural fix below, then r3 |
| klepsydra `bl-retire` (no PR yet) | #715 | not reviewed | resume shard green, PR, reader |

**#716 r2 fix plan:** mirror only into an empty folder or one holding a marker the script
writes (excluded `.klepsydra-stage`); adopt an existing stage once when its `.git` is absent
or a stale pointer (`git -C dir worktree list --porcelain` does not list dir itself). Also:
remove a `.git` file or symlink (drop the vacuous `! -L`), rerun `check_stage` +
`check_nesting` after `mkdir -p`, `stage="${stage_root%/}/$name"`. Tests: a live worktree is
refused and keeps its files and `.git`; a stale pointer is adopted.

**Open notes:** #490's reader found two more git calls that pass the caller's `GIT_*`
(`catchup/scripts/sweep.py:174`, `dokimasia.py:249`): a repo-wide test that every git
subprocess strips repo overrides would guard the class (unmirrored-parallel-guard, 4th time).
A reviewer asked to `rm` `bl-dokimasia/*`; refused. Reviewers reproduce in /tmp only.

**Verify:** `uv run pytest -q tests/test_dokimasia.py`; `make lint`; `gh pr checks 489`.
