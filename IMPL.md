# techne — Implementation scratchpad

The work in flight right now: current branch, slice, what is done, what is next, how to verify.
Forward plans live in [ROADMAP.md](./ROADMAP.md); finished work lives in git and GitHub. The
cleanup check holds this file to 50 lines.

## Branch perf/pytest-speed-382 (issue #382), 12-08

**Slice:** validate's pytest outgrew the 30-min job cap. `make test-unit` runs the suite on
pytest-xdist (`-n auto --dist worksteal`), then the 11 `serial` hook-latency cases alone;
test-hooks-oldest uses the same workers. The editable-export notes test compares pixels
within a shade of raster noise (byte equality failed 2/24 under load).

**Done:** baseline 1574 s serial locally (slides_web 44%, mutation 16%); xdist 386 s with 6
workers; serial + not-serial collect all 10,396; the notes test kills a showNotes mutant.

**Next:** PR (bug, engine:opus, assignee ajbarea, Closes #382); CI before/after table; follow-up
issue for the slow-apt cause; elenchus (code-review medium + Opus reader); merge.

**Verify:** `make lint`; `uv run pytest -m serial` (with TEST_WITH); CI validate wall time.
