# techne — Implementation scratchpad

The work in flight right now: current branch, slice, what is done, what is next, how to verify.
Forward plans live in [ROADMAP.md](./ROADMAP.md); finished work lives in git and GitHub. The
cleanup check holds this file to 50 lines.

## Branch feat/schole-remind (techne#479, PR 2 of 3, on PR 1)

**Slice:** `schole-remind`, the daily run: one marked line per open item under the to-do file's
`Needs you` heading (new; less than 8, 3, 2 days left; last 24 hours; came due within a week),
removed once submitted; one wake line in an alerts file in the last 24 hours (Heph's watcher
reads `ci/alerts.jsonl` and pushes); a sign-in, site, network or browser failure gets its own line
and one alert a day. Systemd user units in `plugins/schole/systemd/`.

**Done:** remind.py + CLI + tests (fixture-driven Assignment 4 walk: new on Nov 18, 7 days on
Nov 30, pushed Dec 07). Review round 1 fixes: own seen record (a manual `schole-ledger --record`
cannot eat NEW marks), lines of unknown state dropped long past, mode/CRLF/symlink kept on the
to-do file, failure-path errors, hours-left stages (a 12:00 AM deadline is pushed the morning
before), exact heading, marker stripped from names. Live dry run 12-02: one line, ISTE-782
Project Presentation, due Mon 12-07, not submitted.

**Next:** verify reader; PR; after merge install the timer with
`SCHOLE_NEEDS_YOU` set to the fleet's to-do file and
`SCHOLE_ALERTS=~/.local/state/fleet-orchestrator/ci/alerts.jsonl`. The watcher prints alerts as
`CI SCHOLE-DUE ...`; a klepsydra follow-up can drop the CI prefix for non-CI kinds.

**Verify:** `uv run pytest -q tests/test_schole_remind.py`; `make lint`;
live: `plugins/schole/bin/schole-remind --dry-run`.
