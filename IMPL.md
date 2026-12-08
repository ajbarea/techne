# techne — Implementation scratchpad

The work in flight right now: current branch, slice, what is done, what is next, how to verify.
Forward plans live in [ROADMAP.md](./ROADMAP.md); finished work lives in git and GitHub. The
cleanup check holds this file to 50 lines.

## Branch fix/schole-skip-546 (issue #546), 12-08

**Slice:** schole skip list. `schole.toml` takes `[[skip]]` entries (`course` + `title` globs,
or one item `id`, each with a `reason`). `skiplist.reason()` is the one decision the sweep
(`SKIP` in place of `DUE`/`PASTDUE`), the ledger (`SKIP` in place of `ITEM`) and
`schole-remind` (no line, old line dropped) all ask; titles saying bonus / extra credit /
optional are skipped with no entry. A malformed entry is a `ConfigError` everywhere, and the
daily remind run writes it into needs-you. `config.save` now edits only site/term/timezone
lines and refuses when other values would change.

**Done:** PR #554 open; schole tests 329 passed; hand mutants of every guard killed; live
sweep and ledger (temp SCHOLE_HOME with the seed, real profile) print Homework 5 and Weekly
Reports #2-#14 as `SKIP`.

**Next:** review to the first clean round (cap 3: /code-review medium + a fresh Opus reader);
merge on green; `claude plugin update schole@techne` (Personal, then RIT); append the seed
(scratchpad copy of the two `[[skip]]` entries) to `~/.config/schole/schole.toml` only after
the installed plugin knows `skip` (the old code refuses the key, which would stop the 07:00
timer); run the installed `schole-sweep` once; update memory feedback_skip_optional_coursework.

**Verify:** `uv run pytest tests/test_schole_skip.py tests/test_schole_remind.py
tests/test_schole_ledger.py tests/test_schole_config.py`; `make lint`.
