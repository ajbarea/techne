# techne — Implementation scratchpad

The work in flight right now: current branch, slice, what is done, what is next, how to verify.
Forward plans live in [ROADMAP.md](./ROADMAP.md); finished work lives in git and GitHub. The
cleanup check holds this file to 50 lines.

## Branch fix/schole-skip-546 (issue #546), 12-08

**Slice:** schole skip list. `schole.toml` takes `[[skip]]` entries (`course` + `title` globs,
or one item `id`, each with a `reason`). `skiplist.reason()` is the one decision the sweep
(`SKIP` in place of `DUE`/`PASTDUE`), the ledger (`SKIP` in place of `ITEM`) and
`schole-remind` (no line, old line dropped) all ask; a title tagged optional at an edge
("Bonus: x", "x (bonus)", "x - Extra Credit") is skipped with no entry, `[[keep]]` overrides.
A malformed entry stops sweep/ledger/remind (login and fetch load without the lists); remind
sends it through its one failure path. `config.save` edits only site/term/timezone lines and
refuses non-TOML files or edits that would change other values.

**Done:** PR #554, reviewed r1-r3 (/code-review medium + a fresh Opus reader each round) and a
verify pass, whose two Should-fix items are fixed with tests; schole tests 374 passed; every
guard's hand mutant killed. Live sweep and ledger (temp SCHOLE_HOME with the seed, real profile)
print Homework 5 and Weekly Reports #2-#14 as `SKIP`.

**Next:** merge on green; `claude plugin update schole@techne` (Personal, then RIT); append the seed
(scratchpad copy of the two `[[skip]]` entries) to `~/.config/schole/schole.toml` only after
the installed plugin knows `skip` (the old code refuses the key, which would stop the 07:00
timer); run the installed `schole-sweep` once; update memory feedback_skip_optional_coursework.

**Verify:** `uv run pytest tests/test_schole_skip.py tests/test_schole_remind.py
tests/test_schole_ledger.py tests/test_schole_config.py`; `make lint`.
