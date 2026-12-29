# schole-ledger fixture

`site.json` holds the GETs `schole-ledger` made on 2026-12-02 for three real RIT courses
(ISTE-782, CISC-820, CISC-810), recorded with `record.py` and scrubbed there: people, user ids,
submission comments, file names, links and instructions are removed, and the list pages are cut
to their table rows with tag attributes dropped. Each entry is `path: [status, body]`.

`tests/test_schole_ledger.py` replays it. The Assignment 4 regression rolls the site back to
2026-11-18, the day its files were downloaded: the test empties the `mysubmissions` replies of
the two folders submitted on 2026-12-01 (Assignment 4 and Teamwork Assessment). Nothing else is
edited.
