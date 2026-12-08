# techne — Implementation scratchpad

The work in flight right now: current branch, slice, what is done, what is next, how to verify.
Forward plans live in [ROADMAP.md](./ROADMAP.md); finished work lives in git and GitHub. The
cleanup check holds this file to 50 lines.

## Branch perf/pytest-speed-382 (issue #382), 12-08

**Slice:** validate's pytest outgrew the 30-min cap. Makefile `pytest_passes` runs the suite on
pytest-xdist (`-n auto --dist worksteal`, `-m "not serial"`), then the 31 `serial` cases (wall-
clock bounds with under 2 s headroom) alone, for test-unit and test-hooks-oldest. The notes test
compares pixels within raster noise (byte equality failed 2/24 under load).

**Done:** PR #540; CI validate 12.8 min (main 21.6-28.6), pytest step 9.9 (18.4-24.0); 8 workers
measured, not kept; review r1-r3 fixed (recipe test runs the real targets against a stub uv, 9
mutants killed); follow-up #541 (apt/Chromium installs); bench noise evidence on #446.

**Next:** r4 verify pass on the r3 fixes; PR body table; merge; close #382.

**Verify:** `make lint`; `uv run pytest tests/test_make_test_passes.py`; CI validate wall time.
