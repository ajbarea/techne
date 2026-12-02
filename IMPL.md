# techne — Implementation scratchpad

The work in flight right now: current branch, slice, what is done, what is next, how to verify.
Forward plans live in [ROADMAP.md](./ROADMAP.md); finished work lives in git and GitHub. The
cleanup check holds this file to 50 lines.

## Branch feat/schole-ledger (techne#479, PR 1 of 3)

**Slice:** `schole-ledger`: every dropbox, quiz, discussion topic and calendar event in every
current course, due date or "due date missing", the student's own state, NEW since the last
`--record`. Regression: ISTE-782 Assignment 4 (Power BI), posted mid-November, due Dec 07,
invisible to the 14-day sweep (files downloaded 11-18, first in needs-you 11-30).

**Done:**
- `d2l.LE` 1.30 -> 1.94 (1.74 and older obsolete in the Valence docs; mysubmissions needs 1.82+).
- Allowlist: mysubmissions, quizzes (+bookmark), forums, topics, calendar myEvents, Quizzes page.
- `d2l.rows` keeps each row's title (first link or bold in the first cell): fixes group folders
  (`Group 2: <name>`, was NOROW) and closed folders; loose prefix match dropped.
- `ledger.py` + `schole-ledger [--open] [--record] [--state]`; skill and docs updated.
- Fixture recorded live and scrubbed (`tests/fixtures/schole_ledger/`), 46 items, 3 courses.
- Live run 12-02: 6 courses, 67 items, every state resolved, ~10 s.

**Review:** `/code-review medium` + an independent Opus reader on the stacked branches;
fixes landed here: one state loader (`state.py`), the list page's real status, `~` in bookmarks,
hidden-topic and repeated-bookmark tests. 44 hand mutants killed across the three branches.

**Next:** merge, then PR 2 (`feat/schole-remind`) and PR 3 (`feat/schole-sync`), rebased.

**Deferred:** exact-title row match (verified on all six real list pages; a link with extra text
would read NOROW); the download size cap is checked after the body is buffered.

**Found live:** quiz attempts API 403 (Quizzes page used); `submissions/` without `my` returns
only one's own on 1.30 but is undocumented for students; closed folders 403 on mysubmissions;
every content topic already shows DateCompleted, and 85 of 202 completions come in sub-second
bursts, so the manual zip download already marks topics viewed.

**Verify:** `uv run pytest -q tests/test_schole_ledger.py tests/test_schole_d2l.py`;
`make lint`; live: `plugins/schole/bin/schole-ledger --state /tmp/x.json`.
