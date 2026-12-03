# techne — Implementation scratchpad

The work in flight right now: current branch, slice, what is done, what is next, how to verify.
Forward plans live in [ROADMAP.md](./ROADMAP.md); finished work lives in git and GitHub. The
cleanup check holds this file to 50 lines.

## Backlog burn-down (12-03): klepsydra + techne

**Brief:** `~/.local/state/fleet-orchestrator/task-backlog-1203.src`. Closes first (verified
against origin/main), then small fixes in batches, each a reviewed, merged PR.

**Closed with evidence (11):** klepsydra #490 #578 (dup #266), #30 #162 #227 (superseded);
techne #277 #316 #449 (done), #373 (dup #329), #434 (dup #306), #470 (dup #236).

**Kept open (lead was wrong or partial):** klepsydra #150 (#339 is unsent text, not read-only
workers), #237 (Split / Full screen unbuilt), #349 (open PR #514 links it).

**Idea bucket, no `idea` label in either repo, left open:** klepsydra #157 #163 #272 #419 #435
#436 #452 #584 #657 #691; techne #228 #254 #320 #321 #362 #364 #365 #471.

**Fixed via PR:** (none merged yet; open: techne#489 for #118)

## Branch fix/sisters-agents-md-git-env-208 (techne#208)

**Slice:** every sisters script that runs git strips inherited `GIT_DIR`/`GIT_INDEX_FILE` with
`git_env.without_repo_overrides`: `agents_md.git_files` (#208) and the same gap in
`citation.slug` and `security_floor.slug`.

**Done:** code + a decoy-repo test per path; hand mutants of all three killed.

**Next:** independent review, CI, merge. Open: #489 (techne#118) in review.

**Verify:** `uv run pytest -q tests/test_sisters_agents_md.py tests/test_sisters_citation.py
tests/test_sisters_security_floor.py`; `make lint`.
