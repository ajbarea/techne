"""Record the schole-ledger fixture from a live, signed-in schole session, scrubbed.

    uv run --no-project --with playwright==1.63.0 env PYTHONPATH=plugins/schole \
        python -P tests/fixtures/schole_ledger/record.py OU [OU ...] > site.json

Each GET the ledger makes for the given course ids is kept as {path: [status, body]}, with
people, user ids, comments, file names, links and instructions removed and the list pages cut
to their table rows. Read the output before committing it; the README lists the hand edits.
"""

import json
import re
import sys
from datetime import UTC, datetime

from schole import cli, config, d2l, ledger

DROP = {
    "Attachments", "LinkAttachments", "CustomInstructions", "Description", "Instructions",
    "Header", "Footer", "Password", "NotificationEmail", "CreatorUserId", "Presenters",
    "LocationName", "LocationId", "CalendarEventViewUrl", "OrgUnitName", "OrgUnitCode",
    "ActivityId", "RecurrenceInfo", "VisibilityRestrictions", "Comment", "Files", "SubmittedBy",
    "FlaggedFiles", "UnreadFiles", "TotalFiles", "TotalUsers", "TotalUsersWithSubmissions",
    "TotalUsersWithFeedback", "GroupId",
}  # fmt: skip


def scrub(value):
    if isinstance(value, list):
        return [scrub(v) for v in value]
    if not isinstance(value, dict):
        return value
    out = {}
    for k, v in value.items():
        if k in DROP:
            continue
        if k == "Entity" and isinstance(v, dict):
            out[k] = {"EntityType": v.get("EntityType"), "EntityId": 1}
        elif k == "Feedback" and isinstance(v, dict):
            out[k] = {"IsGraded": bool(v.get("IsGraded"))}
        else:
            out[k] = scrub(v)
    return out


TAG = re.compile(r"<([a-zA-Z][a-zA-Z0-9-]*)\b[^>]*>")


def table_rows(html: str) -> str:
    rows = re.findall(r"<tr[\s>].*?</tr>", html, re.S)
    return "<table>" + "".join(TAG.sub(r"<\1>", r) for r in rows) + "</table>"


def main(ous: list[int]) -> None:
    base = config.home()
    cfg = config.load(base)
    out: dict[str, list] = {}
    with cli.browser(base, cfg.site, headless=True) as ctx:
        raw = cli.getter(ctx, cfg.site)

        def get(path: str) -> tuple[int, str]:
            status, body = raw(path)
            if "/d2l/lms/" in path:
                kept = table_rows(body) if status == 200 else body
            else:
                try:
                    kept = json.dumps(scrub(json.loads(body)))
                except ValueError:
                    kept = body
            out[path] = [status, kept]
            return status, body

        for c in d2l.courses(raw, cfg.term):
            if c.ou in ous:
                ledger.course_ledger(get, c, datetime.now(UTC))
    json.dump(out, sys.stdout, indent=1, sort_keys=True)


if __name__ == "__main__":
    main([int(a) for a in sys.argv[1:]])
