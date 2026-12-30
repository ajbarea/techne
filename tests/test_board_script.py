"""techne:board's script: show, sync, idea, live and init against a stub gh on PATH.

The failures that matter: a board shown out of Status order, a sync that moves a Live item off
Live or adds closed issues it should only move, init dropping Status options items still use,
and a command that acts without a [board] table.
"""

from __future__ import annotations

import datetime as dt
import json
import subprocess
import sys
import types
from pathlib import Path

import pytest
from conftest import BOARD_SCRIPT, BOARD_TOML, GhStub, board_rules
from conftest import board_edits as edits


def run(stub: GhStub, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(BOARD_SCRIPT), *args],
        capture_output=True,
        text=True,
        env=stub.env,
        timeout=60,
    )


def item(item_id: str, status: str | None, url: str | None = None, **content) -> dict:
    record: dict = {"id": item_id, "content": dict(content)}
    if url:
        record["content"]["url"] = url
    if status is not None:
        record["status"] = status
    return record


def issue(n: int, status: str | None, repo: str = "ajbarea/techne", kind: str = "Issue") -> dict:
    path = "issues" if kind == "Issue" else "pull"
    return item(f"PVTI_{n}", status, f"https://github.com/{repo}/{path}/{n}", type=kind,
                number=n, repository=repo, title=f"title {n}")  # fmt: skip


def listing(items: list[dict], total: int | None = None, after: str = "", more: str = "") -> dict:
    """The answer for one page of the board's items: the page at cursor AFTER, with MORE as
    the cursor of the next one."""
    nodes = []
    for i in items:
        content = {k: v for k, v in i["content"].items() if k not in ("type", "repository")}
        content["__typename"] = i["content"].get("type")
        if "repository" in i["content"]:
            content["repository"] = {"nameWithOwner": i["content"]["repository"]}
        value = {"name": i["status"]} if "status" in i else None
        nodes.append({"id": i["id"], "content": content, "fieldValueByName": value})
    page = {
        "totalCount": len(items) if total is None else total,
        "pageInfo": {"hasNextPage": bool(more), "endCursor": more or None},
        "nodes": nodes,
    }
    return {
        "match": ["api", "graphql", "project=PVT_7", *([f"after={after}"] if after else [])],
        "stdout": json.dumps({"data": {"node": {"items": page}}}),
    }


# What `gh project item-list --limit 1000` answers on a board past its limit.
CAPPED = {
    "match": ["project", "item-list"],
    "stdout": json.dumps({"items": [{"id": f"X{n}"} for n in range(1000)], "totalCount": 2241}),
}


def node(status: str | None = None, item_id: str = "", archived: bool = False, more: bool = False):
    """One issue or PR in a membership answer: on board PVT_7 when ITEM_ID is given, and
    always on somebody else's board, whose Status must not be read."""
    other = {"id": "PVTI_OTHER", "isArchived": False, "project": {"id": "PVT_other"},
             "fieldValueByName": {"name": "Live"}}  # fmt: skip
    mine = {"id": item_id, "isArchived": archived, "project": {"id": "PVT_7"},
            "fieldValueByName": {"name": status} if status else None}  # fmt: skip
    nodes = [other, mine] if item_id else [other]
    return {"projectItems": {"pageInfo": {"hasNextPage": more}, "nodes": nodes}}


def membership(nodes: list, first: str, done_from: int = 10**6) -> dict:
    """The answer to the membership query whose ids include FIRST. The nodes are open up to
    number DONE_FROM and merged from there on, unless a node says its own state."""
    nodes = [n if not n or "issueState" in n
             else {"pullState": "OPEN" if i < done_from else "MERGED", **n}
             for i, n in enumerate(nodes, 1)]  # fmt: skip
    return {"match": ["api", "graphql", f"ids[]={first}"],
            "stdout": json.dumps({"data": {"nodes": nodes}})}  # fmt: skip


def techne_rules(**rows: list[tuple[str, int]]) -> list[dict]:
    """One recently pushed repo, techne, with ROWS of (kind, number) per listing: open_issues,
    open_prs, merged_prs, closed_issues. Issue or PR n has node id N_n."""

    def out(name: str) -> str:
        url = "https://github.com/ajbarea/techne/{}/{}".format
        return json.dumps([{"id": f"N_{n}", "url": url(k, n)} for k, n in rows.get(name, [])])

    now = dt.datetime.now(dt.UTC).isoformat()
    return [
        {
            "match": ["repo", "list"],
            "stdout": json.dumps([{"name": "techne", "pushedAt": now, "hasIssuesEnabled": True}]),
        },
        {"match": ["issue", "list", "open"], "stdout": out("open_issues")},
        {"match": ["pr", "list", "open"], "stdout": out("open_prs")},
        {"match": ["pr", "list", "merged"], "stdout": out("merged_prs")},
        {"match": ["issue", "list", "closed"], "stdout": out("closed_issues")},
    ]


@pytest.fixture
def board(gh_stub: GhStub) -> GhStub:
    gh_stub.config(BOARD_TOML)
    gh_stub.rules(board_rules())
    return gh_stub


def test_render_groups_in_status_order(bd):
    items = [
        issue(2, "Merged"),
        item("D1", "Idea", type="DraftIssue", title="a draft"),
        issue(3, "In PR", kind="PullRequest"),
        issue(4, "Live", repo="someone/else"),
        issue(5, None),
        issue(1, "Issue"),
    ]
    text = bd.render(items, "ajbarea")
    assert text.splitlines() == [
        "Idea (1)", "  a draft",
        "Issue (1)", "  techne#1 title 1",
        "In PR (1)", "  techne#3 title 3",
        "Merged (1)", "  techne#2 title 2",
        "Live (1)", "  someone/else#4 title 4",
        "No status (1)", "  techne#5 title 5",
    ]  # fmt: skip


def test_show_prints_the_board(board: GhStub):
    board.rules([listing([issue(1, "Issue")]), *board_rules()])
    proc = run(board, "show")
    assert proc.returncode == 0, proc.stderr
    assert "Issue (1)\n  techne#1 title 1" in proc.stdout


def test_show_reads_every_page_of_the_board(board: GhStub):
    pages = [
        listing([issue(3, "Live")], total=3, after="c2"),
        listing([issue(2, "Merged")], total=3, after="c1", more="c2"),
        listing([issue(1, "Issue")], total=3, more="c1"),
    ]
    board.rules([*pages, CAPPED, *board_rules()])
    proc = run(board, "show")
    assert proc.returncode == 0, proc.stderr
    for line in ("techne#1 title 1", "techne#2 title 2", "techne#3 title 3"):
        assert line in proc.stdout


@pytest.mark.parametrize("command", [["show"], ["init", "--title", "ajsoftworks"]])
def test_a_board_that_cannot_be_read_whole_is_refused(board: GhStub, command: list[str]):
    projects = json.dumps({"projects": [{"number": 7, "title": "ajsoftworks"}]})
    board.rules(
        [
            {"match": ["project", "list"], "stdout": projects},
            listing([issue(1, "Done")], total=2),
            *board_rules(DEFAULT_STATUS),
        ]
    )
    proc = run(board, *command)
    assert proc.returncode == 1 and "has 2 items and GitHub listed 1" in proc.stderr


def test_plan_sync_never_moves_live_and_adds_only_what_it_should(bd):
    def found(n: int, status: str, add: bool = True):
        return bd.Found(f"N_{n}", f"https://github.com/ajbarea/techne/issues/{n}", status, add)

    on_board = {
        "N_1": bd.pb.Item("PVTI_1", "Live", False),
        "N_2": bd.pb.Item("PVTI_2", "Issue", False),
        "N_3": bd.pb.Item("PVTI_3", "In PR", False),
        "N_4": bd.pb.Item("PVTI_4", "Merged", True),
    }
    rows = [
        found(1, "Merged", False),  # Live stays
        found(2, "Issue"),  # unchanged
        found(3, "Merged"),  # moved
        found(3, "Merged"),  # listed twice
        found(4, "Issue"),  # archived, and open again
        found(8, "Issue"),  # added
        found(9, "Merged", False),  # closed, not on the board: left off
    ]
    actions, counts = bd.plan_sync(on_board, rows, {"N_2", "N_4", "N_8"})
    assert actions == [(rows[2], "PVTI_3"), (rows[5], None)]
    assert counts == {"add": 1, "move": 1, "unchanged": 1, "live": 1, "archived": 1}


def test_sync_reads_only_recent_repos_and_reports_counts(board: GhStub):
    now = dt.datetime.now(dt.UTC)
    repos = [
        {
            "name": "techne",
            "pushedAt": (now - dt.timedelta(days=1)).isoformat(),
            "hasIssuesEnabled": True,
        },
        {
            "name": "old",
            "pushedAt": (now - dt.timedelta(days=40)).isoformat(),
            "hasIssuesEnabled": True,
        },
    ]
    lists = techne_rules(
        open_issues=[("issues", 1), ("issues", 2)],
        open_prs=[("pull", 3)],
        merged_prs=[("pull", 4)],
        closed_issues=[("issues", 5), ("issues", 6)],
    )
    nodes = [node("Issue", "PVTI_1"), node(), node(), node("Live", "PVTI_4"),
             node("Issue", "PVTI_5"), node()]  # fmt: skip
    board.rules(
        [
            {"match": ["repo", "list"], "stdout": json.dumps(repos)},
            *lists[1:],
            membership(nodes, "N_1", done_from=4),
            *board_rules(),
        ]
    )
    last_sync(board, now)
    since = (now - dt.timedelta(days=7)).date().isoformat()
    proc = run(board, "sync", "--days", "7")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert proc.stdout.splitlines() == [
        f"sync: 1 repo(s) pushed since {since}; added 2, moved 1, unchanged 1, "
        "kept on Live 1, archived 0, failed 0"
    ]
    queried = {a[a.index("-R") + 1] for a in board.argvs() if "-R" in a}
    assert queried == {"ajbarea/techne"}
    assert sorted(edits(board)) == [("PVTI_2", "o_issue"), ("PVTI_3", "o_pr"),
                                    ("PVTI_5", "o_merged")]  # fmt: skip
    assert any(f"merged:>={since}" in a for a in board.argvs())


@pytest.mark.parametrize(
    ("listed", "status", "state", "edit"),
    [
        # Merged while the listings were read: the open one still holds it.
        ({"open_prs": "pull", "merged_prs": "pull"}, "Merged", {"pullState": "MERGED"}, None),
        ({"open_prs": "pull", "merged_prs": "pull"}, "In PR", {"pullState": "MERGED"}, "o_merged"),
        # Merged or closed after its listing and before the write.
        ({"open_prs": "pull"}, "Merged", {"pullState": "MERGED"}, None),
        ({"open_prs": "pull"}, None, {"pullState": "MERGED"}, None),
        ({"open_issues": "issues"}, "Merged", {"issueState": "CLOSED"}, None),
        # Reopened: a real move back, and never a move on from an old listing.
        ({"open_issues": "issues"}, "Merged", {"issueState": "OPEN"}, "o_issue"),
        ({"open_issues": "issues", "closed_issues": "issues"}, "Merged", {"issueState": "OPEN"},
         "o_issue"),
        ({"closed_issues": "issues"}, "Issue", {"issueState": "OPEN"}, None),
    ],
)  # fmt: skip
def test_sync_goes_by_the_state_at_the_lookup(board: GhStub, listed, status, state, edit):
    rows = techne_rules(**{name: [(kind, 1)] for name, kind in listed.items()})
    nodes = [node(status, "PVTI_1" if status else "") | state]
    board.rules([*rows, membership(nodes, "N_1"), *board_rules()])
    proc = run(board, "sync")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert edits(board) == ([("PVTI_1", edit)] if edit else [])
    assert "added 0" in proc.stdout


@pytest.mark.parametrize("days", ["99999999", "3651", "-1", "x"])
def test_sync_refuses_days_it_cannot_look_back(board: GhStub, days: str):
    proc = run(board, "sync", "--days", days)
    assert proc.returncode == 2 and "argument --days" in proc.stderr
    assert board.calls() == []


def test_sync_stops_at_the_first_repo_when_github_answers_429(board: GhStub):
    rows = techne_rules()
    repo = json.loads(rows[0]["stdout"])[0]
    rows[0]["stdout"] = json.dumps([repo | {"name": f"r{n}"} for n in range(10)])
    why = "HTTP 429: Too Many Requests (https://api.github.com/graphql)\n"
    busy = {"match": ["issue", "list"], "stderr": why, "exit": 1}
    board.rules([busy, *rows, *board_rules()])
    proc = run(board, "sync")
    assert proc.returncode == 1 and "wait up to an hour" in proc.stderr
    assert sum(a[:2] == ["issue", "list"] for a in board.argvs()) == 1


def test_sync_works_on_a_board_of_any_size(board: GhStub):
    """The board holds 2,241 items (#640): sync asks about the items it found, so the size of
    the board does not matter, and a Live item stays Live."""
    rows = techne_rules(open_issues=[("issues", 1)], merged_prs=[("pull", 2), ("pull", 3)])
    nodes = [node(), node("In PR", "PVTI_2"), node("Live", "PVTI_3")]
    board.rules([CAPPED, *rows, membership(nodes, "N_1", done_from=2), *board_rules()])
    proc = run(board, "sync")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "added 1, moved 1, unchanged 0, kept on Live 1" in proc.stdout
    assert sorted(edits(board)) == [("PVTI_1", "o_issue"), ("PVTI_2", "o_merged")]


def test_sync_looks_up_every_item_past_one_batch(board: GhStub):
    """GitHub takes 100 ids in one query; the 101st to 150th are asked for in a second."""
    rows = techne_rules(open_issues=[("issues", n) for n in range(1, 151)])
    first = [node("Issue", f"PVTI_{n}") for n in range(1, 101)]
    second = [node("Issue", f"PVTI_{n}") for n in range(101, 150)] + [node("Idea", "PVTI_150")]
    board.rules([*rows, membership(second, "N_101"), membership(first, "N_1"), *board_rules()])
    proc = run(board, "sync")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "added 0, moved 1, unchanged 149" in proc.stdout
    assert edits(board) == [("PVTI_150", "o_issue")]
    sizes = [sum(x.startswith("ids[]=") for x in a) for a in board.argvs()]
    assert [n for n in sizes if n] == [100, 50]


def test_sync_spreads_a_backlog_over_runs(board: GhStub):
    """GitHub allows 80 content-creating requests a minute and 500 an hour: 80 a run, moves
    before adds, and the output says what is left."""
    rows = techne_rules(open_issues=[("issues", 1), ("issues", 2)],
                        merged_prs=[("pull", n) for n in range(3, 82)])  # fmt: skip
    first = [node(), node(), *(node("In PR", f"PVTI_{n}") for n in range(3, 82))]
    board.rules([*rows, membership(first, "N_1", done_from=3), *board_rules()])
    proc = run(board, "sync")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "added 0, moved 79" in proc.stdout
    assert proc.stdout.splitlines()[1:] == [FIRST, "  left for the next run: 2"]
    assert len(edits(board)) == 79


LIMITED = "GraphQL: API rate limit already exceeded for user ID 1.\n"
SECONDARY = "You have exceeded a secondary rate limit.\n"
RESET = {"match": ["api", "graphql", "query={ rateLimit { resetAt } }"],
         "stdout": '{"data": {"rateLimit": {"resetAt": "2026-12-27T02:22:44Z"}}}'}  # fmt: skip


@pytest.mark.parametrize("answers", [True, False])
def test_sync_stops_at_the_first_refusal_for_the_rate_limit(board: GhStub, answers: bool):
    """It says when the limit resets, asked once, and neither retries nor tries the next repo."""
    now = dt.datetime.now(dt.UTC).isoformat()
    repos = [{"name": n, "pushedAt": now, "hasIssuesEnabled": True} for n in ("a", "b", "c")]
    refused = {"match": ["issue", "list"], "stderr": LIMITED, "exit": 1}
    also = {"match": ["api", "graphql"], "stderr": LIMITED, "exit": 1}
    board.rules([{"match": ["repo", "list"], "stdout": json.dumps(repos)}, refused,
                 RESET if answers else also, *board_rules()])  # fmt: skip
    proc = run(board, "sync")
    assert proc.returncode == 1
    assert "API rate limit already exceeded" in proc.stderr
    when = "it resets at 2026-12-27T02:22:44Z" if answers else "GitHub did not say when it resets"
    assert when in proc.stderr
    assert [a[:2] for a in board.argvs()] == [["repo", "list"], ["issue", "list"],
                                              ["api", "graphql"]]  # fmt: skip


@pytest.mark.parametrize(
    ("why", "headers", "until"),
    [
        (LIMITED, {}, "it resets at 2026-12-27T02:22:44Z"),
        (SECONDARY, {}, "GitHub gave no time: wait up to an hour"),
        # The limits' documented headers, whatever the words say.
        ("Try later\n", {"Retry-After": "60"}, "GitHub asks to wait 60 s"),
        ("Try later\n", {"X-Ratelimit-Remaining": "0", "X-Ratelimit-Reset": "1798338164"},
         "it resets at 2026-12-27T02:22:44Z"),
        # The limit on creating things sends no header: https://github.com/cli/cli/issues/4801
        ("GraphQL: was submitted too quickly (addProjectV2ItemById)\n", {},
         "GitHub gave no time: wait up to an hour"),
    ],
)  # fmt: skip
def test_sync_stops_writing_when_github_limits_the_rate(board: GhStub, why, headers, until):
    rows = techne_rules(merged_prs=[("pull", n) for n in (1, 2, 3)])
    nodes = [node("In PR", f"PVTI_{n}") for n in (1, 2, 3)]
    limited = {"match": ["api", "graphql", "field=F_STATUS"], "exit": 1, "stderr": why,
               "headers": headers}  # fmt: skip
    board.rules([*rows, membership(nodes, "N_1", done_from=1), RESET, limited, *board_rules()])
    proc = run(board, "sync")
    assert proc.returncode == 1
    assert "moved 0" in proc.stdout and "failed 1" in proc.stdout
    assert "left for the next run: 2" in proc.stdout and why.strip() in proc.stdout
    assert until in proc.stdout
    assert edits(board) == [("PVTI_1", "o_merged")]  # one try, no retry


def test_sync_stops_after_the_same_failure_five_times(board: GhStub):
    """GitHub does not list its refusals, so five of the same in a row count as one."""
    rows = techne_rules(merged_prs=[("pull", n) for n in range(1, 10)])
    nodes = [node("In PR", f"PVTI_{n}") for n in range(1, 10)]
    refused = {"match": ["api", "graphql", "field=F_STATUS"], "exit": 1, "stderr": "slow down\n"}
    board.rules([*rows, membership(nodes, "N_1", done_from=1), refused, *board_rules()])
    proc = run(board, "sync")
    assert proc.returncode == 1
    assert "failed 5" in proc.stdout and "left for the next run: 4" in proc.stdout
    assert len(edits(board)) == 5


def test_sync_goes_on_when_the_same_failure_is_not_in_a_row(board: GhStub):
    rows = techne_rules(merged_prs=[("pull", n) for n in range(1, 14)])
    nodes = [node("In PR", f"PVTI_{n}") for n in range(1, 14)]
    bad = [{"match": ["api", "graphql", f"item=PVTI_{n}"], "exit": 1, "stderr": "no\n"}
           for n in range(1, 14, 2)]  # fmt: skip
    board.rules([*rows, membership(nodes, "N_1", done_from=1), *bad, *board_rules()])
    proc = run(board, "sync")
    assert "moved 6" in proc.stdout and "failed 7" in proc.stdout


def test_sync_goes_on_after_failures_that_differ(board: GhStub):
    rows = techne_rules(merged_prs=[("pull", n) for n in range(1, 10)])
    nodes = [node("In PR", f"PVTI_{n}") for n in range(1, 10)]
    bad = [{"match": ["api", "graphql", f"item=PVTI_{n}"], "exit": 1, "stderr": f"no {n}\n"}
           for n in range(1, 8)]  # fmt: skip
    board.rules([*rows, membership(nodes, "N_1", done_from=1), *bad, *board_rules()])
    proc = run(board, "sync")
    assert proc.returncode == 1 and "moved 2" in proc.stdout and "failed 7" in proc.stdout


def wrong_cache(board: GhStub) -> Path:
    cache = Path(board.env["XDG_CACHE_HOME"]) / "techne" / "board-ajbarea-7.json"
    cache.parent.mkdir(parents=True)
    wrong = {"project_id": "PVT_WRONG", "field_id": "F_STATUS",
             "options": {"Merged": "o_merged"}}  # fmt: skip
    cache.write_text(json.dumps(wrong))
    return cache


def test_show_does_not_trust_a_cached_project_id(board: GhStub):
    wrong_cache(board)
    board.rules([listing([issue(1, "Issue")]), *board_rules()])
    proc = run(board, "show")
    assert proc.returncode == 0 and "techne#1 title 1" in proc.stdout, proc.stderr


def test_sync_does_not_trust_a_cached_project_id(board: GhStub):
    """Under a wrong ID every item looks absent, and a Live one would be filed as Merged."""
    cache = wrong_cache(board)
    cache.parent.chmod(0o500)  # and the cache cannot be corrected on disk
    rows = techne_rules(merged_prs=[("pull", 1), ("pull", 2)])
    nodes = [node("Live", "PVTI_1"), node("In PR", "PVTI_2")]
    board.rules([*rows, membership(nodes, "N_1", done_from=1), *board_rules()])
    try:
        proc = run(board, "sync")
    finally:
        cache.parent.chmod(0o700)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "added 0, moved 1, unchanged 0, kept on Live 1" in proc.stdout
    assert edits(board) == [("PVTI_2", "o_merged")]
    assert sum("owner=ajbarea" in a for a in board.argvs()) == 1
    # `gh project field-list` costs 101 points, a query for the one field 1
    assert not any(a[0] == "project" for a in board.argvs())


FIRST = "  no earlier good sync on record: looked back 60 days"


def last_file(stub: GhStub) -> Path:
    return Path(stub.env["XDG_STATE_HOME"]) / "techne" / "board-ajbarea-7-last-sync"


def last_sync(stub: GhStub, when: dt.datetime | str) -> None:
    last_file(stub).parent.mkdir(parents=True, exist_ok=True)
    last_file(stub).write_text(when if isinstance(when, str) else when.isoformat())


def searched_since(stub: GhStub) -> int:
    """How many days back the sync searched for merged PRs."""
    (since,) = {x.split(">=")[1] for a in stub.argvs() for x in a if x.startswith("merged:>=")}
    return (dt.datetime.now(dt.UTC).date() - dt.date.fromisoformat(since)).days


@pytest.mark.parametrize(
    ("ago", "days", "back", "note"),
    [
        (0, 3, 3, None),
        (20, 3, 20, None),  # an outage of 20 days is caught up
        (20, 30, 30, None),
        (90, 3, 60, "  the last good sync was 90 days ago: looked back 60 days"),
        (90, 70, 70, "  the last good sync was 90 days ago: looked back 70 days"),
        (-5, 3, 3, None),  # a clock that was wrong
        (None, 3, 60, FIRST),
        ("not a time", 3, 60, FIRST),
        ("2026-12-01T00:00:00", 3, 60, FIRST),  # no zone
    ],
)
def test_sync_looks_back_to_its_last_good_run(board: GhStub, ago, days, back, note):
    now = dt.datetime.now(dt.UTC)
    if ago is not None:
        last_sync(board, now - dt.timedelta(days=ago) if isinstance(ago, int) else ago)
    repos = [{"name": n, "pushedAt": (now - dt.timedelta(days=d)).isoformat(),
              "hasIssuesEnabled": True}
             for n, d in (("techne", 0), ("then", back - 1), ("before", back + 1))]  # fmt: skip
    rows = techne_rules()
    rows[0]["stdout"] = json.dumps(repos)
    board.rules([*rows, *board_rules()])
    proc = run(board, "sync", "--days", str(days))
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert searched_since(board) == back
    assert proc.stdout.splitlines()[1:] == ([note] if note else [])
    assert {a[a.index("-R") + 1] for a in board.argvs() if "-R" in a} == {
        "ajbarea/techne", "ajbarea/then"}  # fmt: skip
    assert dt.datetime.fromisoformat(last_file(board).read_text()) >= now


@pytest.mark.parametrize("unfinished", ["failed", "left"])
def test_a_sync_that_did_not_finish_is_not_the_last_good_one(board: GhStub, unfinished: str):
    old = (dt.datetime.now(dt.UTC) - dt.timedelta(days=20)).isoformat()
    last_sync(board, old)
    count = 90 if unfinished == "left" else 1
    rows = techne_rules(merged_prs=[("pull", n) for n in range(1, count + 1)])
    nodes = [node("In PR", f"PVTI_{n}") for n in range(1, count + 1)]
    bad = {"match": ["api", "graphql", "item=PVTI_1"], "exit": 1, "stderr": "no\n"}
    extra = [bad] if unfinished == "failed" else []
    board.rules([*rows, membership(nodes, "N_1", done_from=1), *extra, *board_rules()])
    run(board, "sync")
    assert last_file(board).read_text() == old


def test_sync_says_when_it_cannot_remember_the_run(board: GhStub):
    last_file(board).parent.parent.mkdir(parents=True, exist_ok=True)
    last_file(board).parent.write_text("a file where the folder should be")
    board.rules([*techne_rules(), *board_rules()])
    proc = run(board, "sync")
    assert proc.returncode == 1 and "could not record this run" in proc.stdout


def test_sync_leaves_archived_items_alone_and_names_the_open_ones(board: GhStub):
    rows = techne_rules(open_issues=[("issues", 1)], merged_prs=[("pull", 2)])
    nodes = [node("Merged", "PVTI_1", archived=True), node("Live", "PVTI_2", archived=True)]
    board.rules([*rows, membership(nodes, "N_1", done_from=2), *board_rules()])
    proc = run(board, "sync")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "archived 2" in proc.stdout.splitlines()[0]
    assert proc.stdout.splitlines()[1:] == [
        FIRST,
        "  archived but open https://github.com/ajbarea/techne/issues/1",
    ]
    assert edits(board) == []


def test_sync_says_nothing_of_an_archived_pr_merged_since_its_listing(board: GhStub):
    nodes = [node("In PR", "PVTI_1", archived=True) | {"pullState": "MERGED"}]
    board.rules([*techne_rules(open_prs=[("pull", 1)]), membership(nodes, "N_1"), *board_rules()])
    proc = run(board, "sync")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert proc.stdout.splitlines()[1:] == [FIRST] and edits(board) == []


@pytest.mark.parametrize(
    ("nodes", "why"),
    [
        ([node("Live", "PVTI_1"), node(more=True)], "is on more projects than GitHub lists"),
        ([node("Live", "PVTI_1"), None], "GitHub could not show"),
        ([node("Live", "PVTI_1")], "asked GitHub about 2 items and it answered for 1"),
    ],
)
def test_sync_writes_nothing_when_an_item_cannot_be_looked_up(board: GhStub, nodes, why):
    """An item that may be on the board, Live, must not be filed as if it were absent."""
    rows = techne_rules(open_issues=[("issues", 1), ("issues", 2)])
    board.rules([*rows, membership(nodes, "N_1"), *board_rules()])
    proc = run(board, "sync")
    assert proc.returncode == 1 and why in proc.stderr
    assert edits(board) == []


@pytest.mark.parametrize("which", ["issues", "prs", "merged", "closed", "repos"])
def test_a_listing_that_reached_its_limit_fails(board: GhStub, which: str):
    """gh stops at --limit, and GitHub's search at 1,000 results, without a word."""
    now = dt.datetime.now(dt.UTC).isoformat()
    rows = techne_rules()
    count = 1000
    if which == "repos":
        rows[0]["stdout"] = json.dumps(
            [{"name": f"r{n}", "pushedAt": now, "hasIssuesEnabled": True} for n in range(count)]
        )
    else:
        rule = rows[1 + ["issues", "prs", "merged", "closed"].index(which)]
        count = 50_000 if which in ("issues", "prs") else count
        rule["stdout"] = json.dumps([{"id": f"N_{n}", "url": f"u{n}"} for n in range(count)])
    board.rules([*rows, *board_rules()])
    proc = run(board, "sync")
    assert proc.returncode == 1
    assert f"stopped at {count} rows" in proc.stdout + proc.stderr
    assert edits(board) == []


def test_sync_reads_only_the_prs_of_a_repo_without_issues(board: GhStub):
    """gh refuses to list the issues of a repo that has them turned off, on every run."""
    rows = techne_rules(open_prs=[("pull", 1)], merged_prs=[("pull", 2)])
    repo = json.loads(rows[0]["stdout"])[0] | {"hasIssuesEnabled": False}
    rows[0]["stdout"] = json.dumps([repo])
    off = {"match": ["issue", "list"], "stderr": "the repository has disabled issues\n", "exit": 1}
    nodes = [node("Issue", "PVTI_1"), node("In PR", "PVTI_2")]
    board.rules([off, *rows, membership(nodes, "N_1", done_from=2), *board_rules()])
    proc = run(board, "sync")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert sorted(edits(board)) == [("PVTI_1", "o_pr"), ("PVTI_2", "o_merged")]
    listed = next(a for a in board.argvs() if a[:2] == ["repo", "list"])
    assert "hasIssuesEnabled" in listed[listed.index("--json") + 1]
    assert last_file(board).exists()


def test_sync_counts_a_failing_repo_and_goes_on(board: GhStub):
    now = dt.datetime.now(dt.UTC).isoformat()
    board.rules(
        [
            {
                "match": ["repo", "list"],
                "stdout": json.dumps([{"name": "a", "pushedAt": now, "hasIssuesEnabled": True}]),
            },
            {"match": ["issue", "list"], "stderr": "the repo has disabled issues\n", "exit": 1},
            *board_rules(),
        ]
    )
    proc = run(board, "sync")
    assert proc.returncode == 1
    assert "failed 1" in proc.stdout and "a: the repo has disabled issues" in proc.stdout


# As gh prints them: Go's network errors, gh's own words for no connection, GitHub's own outage.
API = 'Post "https://api.github.com/graphql": '
OFFLINE = [
    f"{API}dial tcp 48.202.248.39:443: connect: network is unreachable",
    f"{API}dial tcp 48.202.248.39:443: i/o timeout",
    'Get "https://api.github.com/user": dial tcp: lookup api.github.com: no such host',
    f"{API}net/http: TLS handshake timeout",
    f"{API}read tcp 10.0.0.2:5->48.202.248.39:443: read: connection reset by peer",
    "error connecting to api.github.com",
    "non-200 OK status code: 502 Bad Gateway body: ",
    "HTTP 503: Service Unavailable (https://api.github.com/graphql)",
    "gh: Server Error (HTTP 502)",
    "gh: HTTP 502",
    "read tcp 10.0.0.2:5->48.202.248.39:443: read: connection reset by peer",
    "stream error: stream ID 1; CANCEL; received from peer",
    "unexpected EOF",
]


@pytest.mark.parametrize("why", OFFLINE)
def test_a_lost_connection_is_told_from_a_refusal(pb, why):
    budget = pb.Budget(1)
    assert isinstance(pb.refusal(why + "\n", {}, budget), pb.Unreachable)
    for refused in ("HTTP 404: Not Found", "HTTP 401: Bad credentials", "issue 502 not found",
                    "the repo has disabled issues", "HTTP 422: title: dial tcp",
                    f"{API}tls: failed to verify certificate: x509: unknown authority",
                    f'{API}net/http: invalid header field value for "Authorization"'):  # fmt: skip
        assert not isinstance(pb.refusal(refused, {}, budget), pb.Unreachable), refused
    for status, kind in (
        ("502", True),
        ("503", True),
        ("504", True),
        ("500", False),
        ("200", False),
    ):
        got = pb.refusal("gh: Something went wrong", {":status": status}, budget)
        assert isinstance(got, pb.Unreachable) is kind, status
    assert isinstance(pb.refusal(why, {"retry-after": "5"}, budget), pb.RateLimited)


@pytest.mark.parametrize(
    ("ago", "why", "code"),
    [
        (20, OFFLINE[0], 0),  # the next run catches up
        (59, OFFLINE[0], 0),
        (61, OFFLINE[0], 1),  # it lasts
        (None, OFFLINE[0], 1),  # no sync ever worked
        (-30, OFFLINE[0], 1),  # a time that has not come says nothing
        (20, "the repo has disabled issues", 1),
    ],
)
@pytest.mark.parametrize("call", ["issue", "repo"])  # one repo's listing, or the first call of all
def test_a_lost_connection_fails_the_sync_only_when_it_lasts(board: GhStub, ago, why, code, call):
    if ago is not None:
        last_sync(board, dt.datetime.now(dt.UTC) - dt.timedelta(minutes=ago))
        old = last_file(board).read_text()
    lost = {"match": [call, "list"], "stderr": f"{why}\n", "exit": 1}
    board.rules([lost, *techne_rules(), *board_rules()])
    proc = run(board, "sync")
    assert proc.returncode == code, proc.stdout + proc.stderr
    assert why in proc.stdout + proc.stderr  # said either way
    if ago is not None:
        assert last_file(board).read_text() == old  # so the next run looks back past this one


@pytest.mark.parametrize(
    ("after", "alone"),
    [
        ({"match": ["api", "graphql"], "stderr": f"{OFFLINE[0]}\n", "exit": 1}, 0),
        ({"match": ["pr", "list", "-R", "ajbarea/then"], "stderr": "HTTP 429\n", "exit": 1}, 1),
        ({"match": ["api", "graphql"], "stdout": '{"data": {}}'}, 1),
    ],
)
def test_a_refusal_is_told_whatever_ends_the_run_after_it(board: GhStub, after, alone):
    last_sync(board, dt.datetime.now(dt.UTC))
    now = dt.datetime.now(dt.UTC).isoformat()
    repos = {"match": ["repo", "list"], "stdout": json.dumps(
        [{"name": n, "pushedAt": now, "hasIssuesEnabled": n == "techne"}
         for n in ("techne", "then")])}  # fmt: skip
    no = {"match": ["issue", "list"], "stderr": "HTTP 403: Forbidden\n", "exit": 1}
    for rules, code in (([repos, no, after], 1), ([repos, after], alone)):
        board.rules([*rules, *techne_rules(), *board_rules()])
        proc = run(board, "sync")
        assert proc.returncode == code, proc.stdout + proc.stderr
        assert ("failed techne: HTTP 403" in proc.stdout) is (no in rules)


@pytest.mark.parametrize(("hang", "reads_made", "filed"), [(11, 13, 2), (40, 15, 0), (2, 6, 2)])
def test_repos_that_hang_never_spend_the_time_the_rest_needs(
    bd, pb, monkeypatch, capsys, hang, reads_made, filed
):
    """HANG repos hang and two answer: the run always ends by itself, and files what it read."""
    clock = [0.0]
    monkeypatch.setattr(pb.time, "monotonic", lambda: clock[0])
    names = [f"r{n:02}" for n in range(hang + 2)]
    reads, wrote = [], []

    def found(slug, issues, since, budget):
        reads.append(slug)
        name = slug.split("/")[1]
        if name < f"r{hang:02}":
            clock[0] += budget.timeout(bd.LIST_TIMEOUT)
            raise pb.Unreachable("timed out")
        return [bd.Found(name, name, "Issue", True)]

    def lookup(ids, asked, budget, cap):
        budget.timeout(cap)  # raises once the time is spent, as a real call does
        return {}, set(asked)

    def write(board, ids, actions, budget):
        budget.timeout()
        wrote.extend(actions)
        return {"add": len(actions), "move": 0}, [], 0

    monkeypatch.setattr(bd, "look_back", lambda *a: (dt.datetime.now(dt.UTC), None))
    monkeypatch.setattr(bd, "recent_repos", lambda *a: [(n, True) for n in names])
    monkeypatch.setattr(bd, "repo_found", found)
    monkeypatch.setattr(pb, "board_ids", lambda *a, **k: None)
    monkeypatch.setattr(pb, "items_on_board", lookup)
    monkeypatch.setattr(bd, "write_all", write)
    monkeypatch.setattr(bd, "synced_lately", lambda board: True)
    assert bd.cmd_sync(pb.Board("o", 1), types.SimpleNamespace(days=3)) == 0
    assert len(wrote) == filed and f"failed {hang + 2 - filed}\n" in capsys.readouterr().out
    assert len(reads) == reads_made


def test_a_write_that_lost_the_connection_is_left_to_the_next_run(board: GhStub):
    last_sync(board, dt.datetime.now(dt.UTC))
    rows = techne_rules(merged_prs=[("pull", 1), ("pull", 2)])
    nodes = [node("In PR", "PVTI_1"), node("In PR", "PVTI_2")]
    lost, no = ({"match": ["api", "graphql", f"item=PVTI_{n}"], "exit": 1, "stderr": f"{why}\n"}
                for n, why in ((1, OFFLINE[0]), (2, "no")))  # fmt: skip
    for bad, code in (([lost], 0), ([lost, no], 1)):
        board.rules([*rows, membership(nodes, "N_1", done_from=1), *bad, *board_rules()])
        proc = run(board, "sync")
        assert proc.returncode == code and f"failed {len(bad)}" in proc.stdout, proc.stdout


def test_a_repo_that_lost_the_connection_is_read_once_more(board: GhStub):
    lost = {"match": ["issue", "list"], "stderr": f"{OFFLINE[0]}\n", "exit": 1}
    board.rules([lost, *techne_rules(), *board_rules()])
    run(board, "sync")
    assert sum(a[:2] == ["issue", "list"] for a in board.argvs()) == 2
    board.rules([{**lost, "stderr": "no\n"}, *techne_rules(), *board_rules()])
    before = len(board.argvs())
    run(board, "sync")
    assert sum(a[:2] == ["issue", "list"] for a in board.argvs()[before:]) == 1


@pytest.mark.parametrize("command", [["show"], ["idea", "a thought"]])
def test_only_a_sync_forgives_a_lost_connection(board: GhStub, command: list[str]):
    last_sync(board, dt.datetime.now(dt.UTC))
    board.rules([{"match": ["api"], "stderr": f"{OFFLINE[0]}\n", "exit": 1},
                 {"match": ["project"], "stderr": f"{OFFLINE[0]}\n", "exit": 1}])  # fmt: skip
    assert run(board, *command).returncode == 1


def test_idea_adds_a_draft_as_idea(board: GhStub):
    board.rules(
        [
            {"match": ["project", "item-create"], "stdout": json.dumps({"id": "PVTI_D"})},
            *board_rules(),
        ]
    )
    proc = run(board, "idea", "Cache the board", "--body", "why")
    assert proc.returncode == 0, proc.stderr
    create = next(a for a in board.argvs() if a[:2] == ["project", "item-create"])
    assert create[create.index("--title") + 1] == "Cache the board"
    assert create[create.index("--body") + 1] == "why"
    assert edits(board) == [("PVTI_D", "o_idea")]


def test_live_sets_live(board: GhStub):
    proc = run(board, "live", "https://github.com/ajbarea/techne/pull/7")
    assert proc.returncode == 0, proc.stderr
    assert edits(board) == [("PVTI_7", "o_live")]


def test_live_refuses_a_non_item_url(board: GhStub):
    proc = run(board, "live", "https://github.com/ajbarea/techne")
    assert proc.returncode == 1 and "not a GitHub issue or pull request URL" in proc.stderr
    assert board.calls() == []


@pytest.mark.parametrize("command", [["show"], ["sync"], ["idea", "x"], ["live", "u"]])
def test_without_board_config_commands_stop(gh_stub: GhStub, command: list[str]):
    proc = run(gh_stub, *command)
    assert proc.returncode == 1 and "no [board] table" in proc.stderr
    assert gh_stub.calls() == []


def test_status_plan_keeps_ids_and_reports_drops(bd):
    current = [{"id": f"o{i}", "name": n} for i, n in enumerate(bd.pb.STATUSES)]
    assert bd.status_plan(current) is None
    new, dropped = bd.status_plan([{"id": "o_t", "name": "Todo"}, {"id": "o_i", "name": "Issue"}])
    assert [o["name"] for o in new] == list(bd.pb.STATUSES)
    assert new[1] == {"id": "o_i", "name": "Issue", "color": "BLUE",
                      "description": "Filed as an issue"}  # fmt: skip
    assert "id" not in new[0] and dropped == ["Todo"]


DEFAULT_STATUS = {"Todo": "o_t", "In Progress": "o_p", "Done": "o_d"}


def init_rules(projects: list[dict], items: list[dict]) -> list[dict]:
    written = {"data": {"updateProjectV2Field": {"projectV2Field": {"options": [
        {"id": f"n{i}", "name": n} for i, n in enumerate(["Idea", "Issue", "In PR", "Merged",
                                                          "Live"])]}}}}  # fmt: skip
    return [
        {"match": ["project", "list"], "stdout": json.dumps({"projects": projects})},
        {"match": ["project", "create"], "stdout": json.dumps({"number": 9, "id": "PVT_9"})},
        listing(items),
        {"match": ["api", "graphql", "--input"], "stdout": json.dumps(written)},
        *board_rules(DEFAULT_STATUS),
    ]


def test_init_creates_the_board_and_sets_the_five_statuses(gh_stub: GhStub):
    gh_stub.config('github_user = "ajbarea"\n')
    gh_stub.rules(init_rules([{"number": 3, "title": "other"}], []))
    proc = run(gh_stub, "init", "--title", "ajsoftworks")
    assert proc.returncode == 0, proc.stderr
    create = next(a for a in gh_stub.argvs() if a[:2] == ["project", "create"])
    assert create[:6] == ["project", "create", "--owner", "ajbarea", "--title", "ajsoftworks"]
    call = next(c for c in gh_stub.calls() if "updateProjectV2Field" in c["stdin"])
    body = json.loads(call["stdin"])
    assert "updateProjectV2Field" in body["query"]
    assert body["variables"]["field"] == "F_STATUS"
    assert [o["name"] for o in body["variables"]["options"]] == [
        "Idea", "Issue", "In PR", "Merged", "Live"]  # fmt: skip
    assert '[board]\nowner = "ajbarea"\nnumber = 9\n' in proc.stdout
    assert "Item closed" in proc.stdout and "Pull request merged" in proc.stdout
    assert not (gh_stub.home / ".claude" / "techne.toml").read_text().count("[board]")


def test_init_reuses_an_existing_board_and_keeps_used_options(gh_stub: GhStub):
    gh_stub.config(BOARD_TOML)
    gh_stub.rules(init_rules([{"number": 7, "title": "ajsoftworks"}], [issue(1, "Done")]))
    proc = run(gh_stub, "init", "--title", "ajsoftworks")
    assert proc.returncode == 1
    assert "1 item(s) have a Status that init would remove" in proc.stderr
    argvs = gh_stub.argvs()
    assert not any(a[:2] == ["project", "create"] for a in argvs)
    assert not any("updateProjectV2Field" in c["stdin"] for c in gh_stub.calls())


def test_init_leaves_a_board_already_set_up(gh_stub: GhStub):
    gh_stub.config(BOARD_TOML)
    rules = init_rules([{"number": 7, "title": "ajsoftworks"}], [])
    gh_stub.rules([r for r in rules if r["match"][:2] != ["project", "field-list"]] + board_rules())
    proc = run(gh_stub, "init", "--title", "ajsoftworks")
    assert proc.returncode == 0, proc.stderr
    assert "Status already holds Idea, Issue, In PR, Merged, Live" in proc.stdout
    assert not any(a[:2] == ["api", "graphql"] for a in gh_stub.argvs())


def test_init_names_a_config_error_instead_of_asking_for_github_user(bd, tmp_path, monkeypatch):
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / "techne.toml").write_text('github_user = "u"\nx = 07\n')
    monkeypatch.setenv("HOME", str(tmp_path))
    with pytest.raises(bd.pb.BoardError, match=r"is not valid TOML.*pass --owner"):
        bd.configured_owner()


BOARD_IDS = {"project_id": "PVT_7", "field_id": "F", "options": {"Merged": "o_merged"}}


@pytest.fixture
def asked(pb, monkeypatch: pytest.MonkeyPatch):
    """project_board with its process call replaced: ANSWERS holds what each call prints, or a
    refusal's (stderr, headers, perhaps the HTTP status), in turn; CALLS what each was given."""
    fake = types.SimpleNamespace(answers=[], calls=[])

    def run_gh(args, budget, stdin, cap):
        fake.calls.append((args, cap))
        answer = fake.answers.pop(0)
        body, err, headers, *status = (answer, "", {}) if isinstance(answer, str) else ("", *answer)
        head = "".join(f"{k}: {v}\n" for k, v in headers.items())
        out = (
            f"HTTP/2.0 {status[0] if status else '200 OK'}\n{head}\n{body}"
            if "--include" in args
            else body
        )
        return subprocess.CompletedProcess(args, 1 if err else 0, out, err)

    monkeypatch.setattr(pb, "_run_gh", run_gh)
    monkeypatch.setattr(pb, "board_ids", lambda *a, **k: pb.BoardIds(**BOARD_IDS))
    return fake


SEND = ["api", "graphql", "--include", "-f"]


def test_the_queries_are_sent_as_plain_strings(pb, asked):
    """gh's -F would read a value as a number, a boolean or a file; -f sends it as it is."""
    ids, budget = pb.BoardIds(**BOARD_IDS), pb.Budget(60)
    asked.answers = [
        json.dumps({"data": {"nodes": [node("Live", "PVTI_1") | {"issueState": "OPEN"}]}}),
        json.dumps({"data": {"resource": node("Live", "PVTI_1")}}),
        json.dumps({"data": {"addProjectV2ItemById": {"item": {"id": "PVTI_2"}}}}),
    ]
    items = {"N_1": pb.Item("PVTI_1", "Live", False)}
    assert pb.items_on_board(ids, ["N_1"], budget, 33.0) == (items, {"N_1"})
    assert pb.on_board(pb.Board("ajbarea", 7), "https://x/1", budget) is True
    assert pb.add_node(ids, "N_2", budget) == "PVTI_2"
    assert asked.calls == [
        ([*SEND, f"query={pb.MEMBERSHIPS}", "-f", "ids[]=N_1"], 33.0),
        ([*SEND, f"query={pb.MEMBERSHIP}", "-f", "url=https://x/1"], pb.GH_TIMEOUT),
        ([*SEND, f"query={pb.ADD}", "-f", "project=PVT_7", "-f", "content=N_2"], pb.GH_TIMEOUT),
    ]
    # An archived item is on the board: GitHub must be asked for those too.
    assert all(q.count("includeArchived: true") == 2 for q in (pb.MEMBERSHIP, pb.MEMBERSHIPS))


def test_an_add_that_returns_no_item_is_refused(pb, asked):
    asked.answers = ['{"data": {"addProjectV2ItemById": null}}']
    with pytest.raises(pb.BoardError) as exc:
        pb.add_node(pb.BoardIds(**BOARD_IDS), "N_2", pb.Budget(60))
    assert str(exc.value) == "GitHub added the item and returned no item id"


def test_a_blank_line_in_an_answer_is_part_of_it(pb, asked):
    """Only the first blank line ends the headers."""
    asked.answers = ['{"data":\n\n{"x": 1}}']
    assert pb.graphql("{ x }", [], pb.Budget(60)) == {"x": 1}


def test_an_item_on_too_many_projects_is_named(pb, asked):
    budget = pb.Budget(60)
    asked.answers = [
        json.dumps({"data": {"nodes": [node(more=True)]}}),
        json.dumps({"data": {"resource": node(more=True)}}),
    ]
    why = "is on more projects than GitHub lists at once"
    with pytest.raises(pb.BoardError) as by_id:
        pb.items_on_board(pb.BoardIds(**BOARD_IDS), ["N_1"], budget, 33.0)
    assert str(by_id.value) == f"the issue or PR with ID N_1 {why}"
    with pytest.raises(pb.BoardError) as by_url:
        pb.on_board(pb.Board("ajbarea", 7), "https://x/1", budget)
    assert str(by_url.value) == f"https://x/1 {why}"


@pytest.mark.parametrize("printed", ["", "[]"])
def test_a_graphql_answer_that_is_no_object_is_refused(pb, asked, printed: str):
    asked.answers = [printed]
    with pytest.raises(pb.BoardError) as exc:
        pb.graphql("{ x }", [], pb.Budget(60))
    assert str(exc.value) == "`gh api graphql` printed no JSON"


@pytest.mark.parametrize(
    ("why", "headers", "limited"),
    [
        ("Could not resolve", {"X-Ratelimit-Remaining": "12", "X-Ratelimit-Reset": "1"}, False),
        ("Try later", {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "0"},
         "Try later (it resets at 1970-01-01T00:00:00Z)"),
        ("Try later", {"X-RateLimit-Remaining": "0"},
         "Try later (GitHub gave no time: wait up to an hour)"),
        ("Try later", {"retry-after": "7"}, "Try later (GitHub asks to wait 7 s)"),
        # HTTP allows a date here too, and its colons are part of the value.
        ("Try later", {"Retry-After": "Fri, 01 Jan 2027 00:05:00 GMT"},
         "Try later (GitHub asks to wait until Fri, 01 Jan 2027 00:05:00 GMT)"),
        ("Was Submitted Too Quickly", {},
         "Was Submitted Too Quickly (GitHub gave no time: wait up to an hour)"),
        ("non-200 OK status code: 429 Too Many Requests", {},
         "non-200 OK status code: 429 Too Many Requests"
         " (GitHub gave no time: wait up to an hour)"),
        ("no issue 429 (HTTP 404)", {}, False),
    ],
)  # fmt: skip
def test_a_refusal_is_a_rate_limit_by_its_headers_first(pb, asked, why, headers, limited):
    asked.answers = [(why, headers)]
    with pytest.raises(pb.BoardError) as exc:
        pb.graphql("{ x }", [], pb.Budget(60))
    assert isinstance(exc.value, pb.RateLimited) is bool(limited)
    assert str(exc.value) == (limited or why)
    assert len(asked.calls) == 1


def test_a_refusal_with_status_429_is_a_rate_limit(pb, asked):
    asked.answers = [("Try later", {"A": "b", "C": "d"}, "429 Too Many Requests")]
    with pytest.raises(pb.RateLimited) as exc:
        pb.graphql("{ x }", [], pb.Budget(60))
    assert str(exc.value) == "Try later (GitHub gave no time: wait up to an hour)"


def test_set_status_tries_again_only_when_new_ids_could_help(pb, asked):
    board, budget = pb.Board("ajbarea", 7), pb.Budget(60)
    ok = '{"data": {}}'
    asked.answers = [("no such option", {}), ok]
    pb.set_status(board, "PVTI_1", "Merged", budget)
    one = [*SEND, f"query={pb.SET_STATUS}", "-f", "project=PVT_7", "-f", "item=PVTI_1",
           "-f", "field=F", "-f", "option=o_merged"]  # fmt: skip
    assert asked.calls == [(one, pb.GH_TIMEOUT)] * 2
    fresh = pb.BoardIds(**BOARD_IDS)
    for why, ids in ((pb.SCOPE_FIX, None), ("Too fast: rate limit, secondary rate limit", None),
                     ("no such option", fresh)):  # fmt: skip
        asked.calls.clear()
        asked.answers = [(why, {}), ok]
        with pytest.raises(pb.BoardError):
            pb.set_status(board, "PVTI_1", "Merged", budget, ids)
        assert len(asked.calls) == 1


def test_the_reset_time_is_asked_from_graphql(pb, asked):
    asked.answers = ['{"data": {"rateLimit": {"resetAt": "T"}}}', "", '{"data": null}']
    said = [pb.limit_reset(pb.Budget(60)) for _ in range(3)]
    assert said == ["it resets at T", *["GitHub did not say when it resets"] * 2]
    query = ["api", "graphql", "-f", "query={ rateLimit { resetAt } }"]
    assert asked.calls == [(query, pb.GH_TIMEOUT)] * 3


def test_the_ids_are_asked_for_the_configured_board_and_its_status_field(board: GhStub):
    board.rules([*techne_rules(), *board_rules()])
    assert run(board, "sync").returncode == 0
    (asked,) = [a for a in board.argvs() if "owner=ajbarea" in a]
    query = " ".join(next(a for a in asked if a.startswith("query=")).split())
    assert "repositoryOwner(login: $owner)" in query
    assert 'projectV2(number: 7) { id field(name: "Status")' in query
    assert "{ id options { id name } }" in query


@pytest.mark.parametrize(
    ("project", "why"),
    [
        (None, "GitHub shows no project ajbarea#7"),
        ({"id": "PVT_7", "field": None}, "board ajbarea#7 has no Status field"),
        ({"id": "PVT_7", "field": {}}, "board ajbarea#7 has no Status field"),
    ],
)
def test_a_board_without_ids_is_named(board: GhStub, project, why: str):
    answer = {"data": {"repositoryOwner": {"projectV2": project}}}
    ids = {"match": ["api", "graphql", "owner=ajbarea"], "stdout": json.dumps(answer)}
    board.rules([*techne_rules(), ids, *board_rules()])
    proc = run(board, "sync")
    assert proc.returncode == 1 and why in proc.stderr
    assert edits(board) == []
