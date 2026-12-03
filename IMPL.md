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

**Round 7:** the r6 3-way merge flagged repaired edits next to the move and in files it added,
and misread CRLF/filtered files; replaced by a nearest-version test from git's own
`diff --raw --numstat` (normalized as `git add` would): a version as near the old commit as
HEAD, missing, binary, mid-merge or with the mode change undone counts as stale. Names that
are not UTF-8 decode with surrogateescape. Two git calls per side, not per path. Next: fresh
verify (code-review medium + reader); merge on clean + green.

**Verify:** `uv run pytest tests/test_sisters_hygiene.py tests/test_sisters_hygiene_hook.py`.
