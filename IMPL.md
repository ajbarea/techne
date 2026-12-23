# phylax: foreground waits that never end

Branch `feat/foreground-wait-loops`. `block_background_loops` passed every foreground loop, so
`until CHECK; do sleep 5; done` ran, and at the call's timeout Claude Code moved it to the
background, where a local session sets no limit
([docs](https://code.claude.com/docs/en/tools-reference#foreground-commands-that-move-to-the-background)).

## Done

- `command_shapes.py`: a foreground `while`, `until` or endless `for ((;;))` loop with no bound is
  refused when it runs `sleep`. The third field of `Scan.loops` records it; `LOOP_DENY_FG` names
  the ways out. Loops without a `sleep`, `while read` loops and bounded loops pass, as before.
- `hooks.json`: the matcher is `Bash|Monitor`. A `Bash` matcher gets a Monitor command as a Bash
  call; naming Monitor shows its real name, and a Monitor call passes because it has a deadline
  ([docs](https://code.claude.com/docs/en/hooks#match-monitor-commands)).
- Judged on 105,027 real Bash and Monitor calls: 57 new refusals, 56 of them unbounded waits (the
  other one is a short timed spin), none on a Monitor call.
- Each condition of the new rule was mutated by hand; every mutant failed a test.
- Live on 2.1.354, headless: the bare loop was refused, the `timeout` form and the Monitor call
  ran, and a Monitor call with an `&` was refused.

- Review r1 to r3 (fresh Opus each): 6 Should-fix in how the check reads `$SECONDS` tests and `case`
  arms, all fixed. A new reading of `(( ))` kept failing review and was removed: `(( ))` is judged as
  on main, and only `$((SECONDS - start))` in a `[ ]` test is new.
- Review r4 (on 69ad1919): clean, 4 Nits: test rows added, the rest listed below.
- CI's mutation job found one untested condition (a detached `for ((;;))`): rows added, and the code
  behind five equivalent mutants removed. Review r5: no Should-fix.

## Known gaps

- A loop inside a script file, `python3 -c`, or an `ssh` string is not read, nor is a `sleep` inside
  `$(...)`, `bash -c` or a function that the loop calls.
- Inside `( ... )`, a `case` arm lowers the count of open parentheses, so a clock test after it is
  missed and a bounded loop is refused (older than this branch).
- `(( SECONDS-start > 60 ))` without spaces, and `(( $SECONDS > 60 ))`, are not read as the clock, as
  on main; `(( SECONDS - start > 60 ))` is.
- A clock test is missed when its value goes through a variable (`e=$((SECONDS-s)); [ $e -gt 60 ]`) or
  its way out is a function's `return`: the loop is refused. A subshell written `$((cmd SECONDS) )` in
  a test passes for the clock.
- A bound read from `$(date +%s)` is not seen (6 of 116 real background refusals).
- The denial log names a Monitor call that follows a refusal `Bash`.
- A wait that uses `read -t` or `timeout N tail -f` in place of `sleep` passes in the foreground.
- A foreground counter loop with a `sleep` is refused though it ends; wrap it in `timeout`.

## Next

The pull request. Verify: `uv run pytest tests/test_command_shapes.py
tests/test_phylax_conformance.py`; `make validate`.
