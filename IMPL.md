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
session changed every moved file) is judged by a read-only 3-way merge; conflict, binary,
delete, add or rename count as stale. Mutation: 12 hand mutants, all killed. Live: same flags
as before on techne, klepsydra, keryx. Next: fresh elenchus verify; merge on clean + green.

**Verify:** `uv run pytest tests/test_sisters_hygiene.py tests/test_sisters_hygiene_hook.py`.
