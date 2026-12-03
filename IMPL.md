# techne — Implementation scratchpad

The work in flight right now: current branch, slice, what is done, what is next, how to verify.
Forward plans live in [ROADMAP.md](./ROADMAP.md); finished work lives in git and GitHub. The
cleanup check holds this file to 50 lines.

## Branch fix/442-sisters-stale-index (#458)

**Slice:** sisters `hygiene.py` flags a stale index (branch moved by another checkout, files
old) and advises a lossless stash plus a 3-way replay.

**Done:** per-path, read-only detection (index and files vs the reflog's last move); one
`git stash push -u` step; replay via `git diff-tree -p -M --binary | git apply -3`; e2e test.

**Round 6 (Opus, sole author):** a path whose index or file matches neither commit (the
session changed every moved file) is judged, not skipped.

**Round 7:** the r6 3-way merge was replaced by a nearest-version test from git's own
`diff --raw --numstat` (normalized as `git add` would). Names that are not UTF-8 decode
with surrogateescape.

**Round 8 (12-03):** a file the move deleted, back on disk untracked, is stale; the index-only
cell is tested across every move x session; with no logs/HEAD (reftable) the tip comes from
`git reflog`; stale paths count once. 7 of 7 hand mutants killed. Next: round 9 verify
(code-review medium + independent reader); merge on clean + green.

**Verify:** `uv run pytest tests/test_sisters_hygiene.py tests/test_sisters_hygiene_hook.py`.
