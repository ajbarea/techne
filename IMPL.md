# phylax: foreground waits that never end

Branch `feat/foreground-wait-loops`. `block_background_loops` passed every foreground loop, so
`until CHECK; do sleep 5; done` ran, and at the call's timeout Claude Code moved it to the
background, where a local session sets no limit
([docs](https://code.claude.com/docs/en/tools-reference#foreground-commands-that-move-to-the-background)).

## Done

- `command_shapes.py`: a foreground `while`, `until` or endless `for ((;;))` loop with no bound is
  refused when it runs `sleep`. `Scan.waits` records it; `LOOP_DENY_FG` names the ways out. Loops
  without a `sleep`, `while read` loops and bounded loops pass, as before.
- `hooks.json`: the matcher is `Bash|Monitor`. A `Bash` matcher gets a Monitor command as a Bash
  call; naming Monitor shows its real name, and a Monitor call passes because it has a deadline
  ([docs](https://code.claude.com/docs/en/hooks#match-monitor-commands)).
- Judged on 105,027 real Bash and Monitor calls: 57 new refusals, 56 of them unbounded waits (the
  other one is a short timed spin), none on a Monitor call.
- Each condition of the new rule was mutated by hand; every mutant failed a test.
- Live on 2.1.354, headless: the bare loop was refused, the `timeout` form and the Monitor call
  ran, and a Monitor call with an `&` was refused.

- Review r1 (fresh Opus, on 966d99d8): nothing Blocking; 2 Should-fix, both older misreads that now
  reached foreground calls (`$((SECONDS - start))` not read as the clock; a `done)` case arm taken for
  the loop's end), fixed with tests and mutants. Its differential of 31,917 generated commands found no
  background verdict changed by the first commit.
- Review r2 (fresh Opus, on 2d03e274): 1 Should-fix (two nested subshells read as `(( ))`, so a message
  holding `$SECONDS` passed for a clock test), 2 Nits.
- Review r3 (fresh Opus, on ff02364f): 3 Should-fix, all in that fix's new reading of `(( ))`. The
  reading is gone: `(( ))` is judged as on main, and only `$((SECONDS - start))` in a `[ ]` test is new.

## Known gaps

- A loop inside a script file, `python3 -c`, or an `ssh` string is not read, nor is a `sleep` inside
  `$(...)`, `bash -c` or a function that the loop calls.
- Inside `( ... )`, a `case` arm lowers the count of open parentheses, so a clock test after it is
  missed and a bounded loop is refused (older than this branch).
- `(( SECONDS-start > 60 ))` without spaces, and `(( $SECONDS > 60 ))`, are not read as the clock, as
  on main; `(( SECONDS - start > 60 ))` is.
- A bound read from `$(date +%s)` is not seen (6 of 116 real background refusals).
- The denial log names a Monitor call that follows a refusal `Bash`.
- A wait that uses `read -t` or `timeout N tail -f` in place of `sleep` passes in the foreground.
- A foreground counter loop with a `sleep` is refused though it ends; wrap it in `timeout`.

## Next

The pull request. Verify: `uv run pytest tests/test_command_shapes.py
tests/test_phylax_conformance.py`; `make validate`.
