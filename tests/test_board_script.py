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

import pytest
from conftest import BOARD_SCRIPT, BOARD_TOML, GhStub, board_rules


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


def membership(nodes: list, first: str) -> dict:
    """The answer to the membership query whose ids include FIRST."""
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
        {"match": ["repo", "list"], "stdout": json.dumps([{"name": "techne", "pushedAt": now}])},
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


def edits(stub: GhStub) -> list[tuple[str, str]]:
    return [
        (a[a.index("--id") + 1], a[a.index("--single-select-option-id") + 1])
        for a in stub.argvs()
        if a[:2] == ["project", "item-edit"]
    ]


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
    actions, counts = bd.plan_sync(on_board, rows)
    assert actions == [(rows[2], "PVTI_3"), (rows[5], None)]
    assert counts == {"add": 1, "move": 1, "unchanged": 1, "live": 1, "archived": 1}


def test_sync_reads_only_recent_repos_and_reports_counts(board: GhStub):
    now = dt.datetime.now(dt.UTC)
    repos = [
        {"name": "techne", "pushedAt": (now - dt.timedelta(days=1)).isoformat()},
        {"name": "old", "pushedAt": (now - dt.timedelta(days=40)).isoformat()},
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
            membership(nodes, "N_1"),
            *board_rules(),
        ]
    )
    proc = run(board, "sync", "--days", "7")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert proc.stdout.splitlines() == [
        "sync: 1 repo(s) pushed in the last 7 day(s); added 2, moved 1, unchanged 1, "
        "kept on Live 1, archived 0, failed 0"
    ]
    queried = {a[a.index("-R") + 1] for a in board.argvs() if "-R" in a}
    assert queried == {"ajbarea/techne"}
    assert sorted(edits(board)) == [("PVTI_2", "o_issue"), ("PVTI_3", "o_pr"),
                                    ("PVTI_5", "o_merged")]  # fmt: skip
    since = (now - dt.timedelta(days=7)).date().isoformat()
    assert any(f"merged:>={since}" in a for a in board.argvs())


def test_sync_works_on_a_board_of_any_size(board: GhStub):
    """The board holds 2,241 items (#640): sync asks about the items it found, so the size of
    the board does not matter, and a Live item stays Live."""
    rows = techne_rules(open_issues=[("issues", 1)], merged_prs=[("pull", 2), ("pull", 3)])
    nodes = [node(), node("In PR", "PVTI_2"), node("Live", "PVTI_3")]
    board.rules([CAPPED, *rows, membership(nodes, "N_1"), *board_rules()])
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
    sizes = [sum(x.startswith("ids[]=") for x in a) for a in board.argvs() if "graphql" in a]
    assert sizes == [100, 50]


def test_sync_spreads_a_backlog_over_runs(board: GhStub):
    """GitHub allows 80 content-creating requests a minute and 500 an hour: 80 a run, moves
    before adds, and the output says what is left."""
    rows = techne_rules(open_issues=[("issues", 1), ("issues", 2)],
                        merged_prs=[("pull", n) for n in range(3, 82)])  # fmt: skip
    first = [node(), node(), *(node("In PR", f"PVTI_{n}") for n in range(3, 82))]
    board.rules([*rows, membership(first, "N_1"), *board_rules()])
    proc = run(board, "sync")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "added 0, moved 79" in proc.stdout
    assert proc.stdout.splitlines()[1:] == ["  left for the next run: 2"]
    assert len(edits(board)) == 79


LIMITED = "GraphQL: API rate limit already exceeded for user ID 1.\n"
SECONDARY = "You have exceeded a secondary rate limit.\n"
RESET = {"match": ["api", "graphql", "query={ rateLimit { resetAt } }"],
         "stdout": '{"data": {"rateLimit": {"resetAt": "2026-12-27T02:22:44Z"}}}'}  # fmt: skip


@pytest.mark.parametrize("answers", [True, False])
def test_sync_stops_at_the_first_refusal_for_the_rate_limit(board: GhStub, answers: bool):
    """It says when the limit resets, asked once, and neither retries nor tries the next repo."""
    now = dt.datetime.now(dt.UTC).isoformat()
    repos = [{"name": n, "pushedAt": now} for n in ("a", "b", "c")]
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


@pytest.mark.parametrize("why", [LIMITED, SECONDARY])
def test_sync_stops_writing_when_github_limits_the_rate(board: GhStub, why: str):
    rows = techne_rules(merged_prs=[("pull", n) for n in (1, 2, 3)])
    nodes = [node("In PR", f"PVTI_{n}") for n in (1, 2, 3)]
    limited = {"match": ["project", "item-edit"], "exit": 1, "stderr": why}
    board.rules([*rows, membership(nodes, "N_1"), RESET, limited, *board_rules()])
    proc = run(board, "sync")
    assert proc.returncode == 1
    assert "moved 0" in proc.stdout and "failed 1" in proc.stdout
    assert "left for the next run: 2" in proc.stdout and why.strip() in proc.stdout
    assert ("it resets at 2026-12-27T02:22:44Z" in proc.stdout) is (why == LIMITED)
    assert edits(board) == [("PVTI_1", "o_merged")]  # one try, no retry


def test_sync_leaves_archived_items_alone_and_names_the_open_ones(board: GhStub):
    rows = techne_rules(open_issues=[("issues", 1)], merged_prs=[("pull", 2)])
    nodes = [node("Merged", "PVTI_1", archived=True), node("Live", "PVTI_2", archived=True)]
    board.rules([*rows, membership(nodes, "N_1"), *board_rules()])
    proc = run(board, "sync")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "archived 2" in proc.stdout.splitlines()[0]
    assert proc.stdout.splitlines()[1:] == [
        "  archived but open https://github.com/ajbarea/techne/issues/1"
    ]
    assert edits(board) == []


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


@pytest.mark.parametrize("which", ["issues", "merged", "repos"])
def test_a_listing_that_reached_its_limit_fails(board: GhStub, which: str):
    """gh stops at --limit, and GitHub's search at 1,000 results, without a word."""
    now = dt.datetime.now(dt.UTC).isoformat()
    rows = techne_rules()
    count = 1000
    if which == "repos":
        rows[0]["stdout"] = json.dumps([{"name": f"r{n}", "pushedAt": now} for n in range(count)])
    else:
        count = 50_000 if which == "issues" else count
        rule = rows[1] if which == "issues" else rows[3]
        rule["stdout"] = json.dumps([{"id": f"N_{n}", "url": f"u{n}"} for n in range(count)])
    board.rules([*rows, *board_rules()])
    proc = run(board, "sync")
    assert proc.returncode == 1
    assert f"stopped at {count} rows" in proc.stdout + proc.stderr
    assert edits(board) == []


def test_sync_counts_a_failing_repo_and_goes_on(board: GhStub):
    now = dt.datetime.now(dt.UTC).isoformat()
    board.rules(
        [
            {"match": ["repo", "list"], "stdout": json.dumps([{"name": "a", "pushedAt": now}])},
            {"match": ["issue", "list"], "stderr": "the repo has disabled issues\n", "exit": 1},
            *board_rules(),
        ]
    )
    proc = run(board, "sync")
    assert proc.returncode == 1
    assert "failed 1" in proc.stdout and "a: the repo has disabled issues" in proc.stdout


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
        {"match": ["api", "graphql"], "stdout": json.dumps(written)},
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
    """project_board with its gh replaced: ANSWERS holds what each call prints, or raises, in
    turn, and CALLS what each was given."""

    fake = types.SimpleNamespace(answers=[], calls=[])

    def gh(args, budget, stdin=None, cap=pb.GH_TIMEOUT):
        fake.calls.append((args, cap))
        answer = fake.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(pb, "gh", gh)
    monkeypatch.setattr(pb, "board_ids", lambda *a, **k: pb.BoardIds(**BOARD_IDS))
    return fake


def test_the_membership_queries_are_sent_as_plain_strings(pb, asked):
    """gh's -F would read a value as a number, a boolean or a file; -f sends it as it is."""
    board, budget = pb.Board("ajbarea", 7), pb.Budget(60)
    asked.answers = [
        json.dumps({"data": {"nodes": [node("Live", "PVTI_1")]}}),
        json.dumps({"data": {"resource": node("Live", "PVTI_1")}}),
    ]
    assert pb.items_on_board(board, ["N_1"], budget, 33.0) == {
        "N_1": pb.Item("PVTI_1", "Live", False)
    }
    assert pb.on_board(board, "https://x/1", budget) is True
    send = ["api", "graphql", "-f"]
    assert asked.calls == [
        ([*send, f"query={pb.MEMBERSHIPS}", "-f", "ids[]=N_1"], 33.0),
        ([*send, f"query={pb.MEMBERSHIP}", "-f", "url=https://x/1"], pb.GH_TIMEOUT),
    ]


def test_an_item_on_too_many_projects_is_named(pb, asked):
    board, budget = pb.Board("ajbarea", 7), pb.Budget(60)
    asked.answers = [
        json.dumps({"data": {"nodes": [node(more=True)]}}),
        json.dumps({"data": {"resource": node(more=True)}}),
    ]
    why = "is on more projects than GitHub lists at once"
    with pytest.raises(pb.BoardError) as by_id:
        pb.items_on_board(board, ["N_1"], budget, 33.0)
    assert str(by_id.value) == f"the issue or PR with ID N_1 {why}"
    with pytest.raises(pb.BoardError) as by_url:
        pb.on_board(board, "https://x/1", budget)
    assert str(by_url.value) == f"https://x/1 {why}"


@pytest.mark.parametrize("printed", ["", "[]"])
def test_a_graphql_answer_that_is_no_object_is_refused(pb, asked, printed: str):
    asked.answers = [printed]
    with pytest.raises(pb.BoardError) as exc:
        pb.graphql("{ x }", [], pb.Budget(60))
    assert str(exc.value) == "`gh api graphql` printed no JSON"


def test_set_status_tries_again_only_when_new_ids_could_help(pb, asked):
    board, budget = pb.Board("ajbarea", 7), pb.Budget(60)
    asked.answers = [pb.BoardError("no such option"), "{}"]
    pb.set_status(board, "PVTI_1", "Merged", budget)
    assert len(asked.calls) == 2
    for final in (pb.BoardError(pb.SCOPE_FIX), pb.RateLimited("rate limit")):
        asked.calls.clear()
        asked.answers = [final, "{}"]
        with pytest.raises(pb.BoardError):
            pb.set_status(board, "PVTI_1", "Merged", budget)
        assert len(asked.calls) == 1


def test_the_reset_time_is_asked_from_graphql(pb, monkeypatch: pytest.MonkeyPatch):
    calls = []
    answers = ['{"data": {"rateLimit": {"resetAt": "T"}}}', "", '{"data": null}']

    def run_gh(args, budget, stdin, cap):
        calls.append(args)
        return subprocess.CompletedProcess(args, 0, answers.pop(0), "")

    monkeypatch.setattr(pb, "_run_gh", run_gh)
    said = [pb.limit_reset(pb.Budget(60)) for _ in range(3)]
    assert said == ["it resets at T", *["GitHub did not say when it resets"] * 2]
    assert calls == [["api", "graphql", "-f", "query={ rateLimit { resetAt } }"]] * 3
