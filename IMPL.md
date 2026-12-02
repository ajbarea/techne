# techne — Implementation scratchpad

The work in flight right now: current branch, slice, what is done, what is next, how to verify.
Forward plans live in [ROADMAP.md](./ROADMAP.md); finished work lives in git and GitHub. The
cleanup check holds this file to 50 lines.

## Branch feat/schole-sync (techne#479, PR 3 of 3, on PR 2)

**Slice:** `schole-fetch --download --classes DIR`: new and changed content files, and every
announcement in full, into each class repo's `mycourses/` (uncommitted, kebab-case). Dedupe by
content against every file in the repo; delivered once per version; never written over an edited
file (lands beside it, dated); refuses `..`, absolute paths and symlinks; 200 MB cap.

**Done:** sync.py + CLI + tests. A course's first read records its current files as delivered
(the repos were filled by hand; ISTE-782 deliberately drops its VAST zips) and files only the
announcements; `--all` downloads them too. Live `--all --dry-run` 12-02: 172 of 212 already in
the repos by content. Review fixes: one StateError for every state file, per-course baseline,
digest cache, the download exception named wherever "never opens content" is claimed.
Round 2: a course is baselined once its tree has read (an empty first read no longer swallows
its first file); updates replace through a hidden temp file. 59 hand mutants killed.

**Next:** verify reader; PR; live run into the class repos; one file landing in a repo.

**Deferred:** the size cap is checked after Playwright buffers the body (no streaming API).

**Verify:** `uv run pytest -q tests/test_schole_sync.py`; `make lint`; live:
`plugins/schole/bin/schole-fetch --download --dry-run --all --classes ~/ajsoftworks/classes`.
