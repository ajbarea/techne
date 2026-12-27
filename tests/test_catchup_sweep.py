"""Unit tests for techne:catchup's sweep.

The failure this skill cannot recover from is a false all-clear: reporting
"nothing to catch up on" while a blocking comment sits unread. Most of what
follows guards a path that would produce one quietly.
"""

from __future__ import annotations

import itertools
import json
import re
import shutil
import subprocess
import sys

import pytest
from conftest import ROOT, SWEEP_SCRIPT

ME = "ajbarea"


def item(number=1, title="A PR", url="https://example/1", state="OPEN"):
    return {"number": number, "title": title, "url": url, "state": state}


# ----------------------------------------------------------- first_line --


def test_an_empty_body_yields_an_empty_string(sw):
    assert sw.first_line(None) == ""
    assert sw.first_line("   \n\n") == ""


def test_only_the_first_line_is_kept(sw):
    assert sw.first_line("Heading\nrest of the body\n") == "Heading"


def test_a_long_line_is_truncated_with_an_ellipsis(sw):
    assert sw.first_line("x" * 250) == "x" * 200 + "…"


def test_a_line_at_the_limit_is_not_marked_truncated(sw):
    assert sw.first_line("x" * 200) == "x" * 200


# --------------------------------------------------------- PR accessors --


def test_checks_state_is_none_when_nothing_has_run(sw):
    assert sw._checks_state({}) is None
    assert sw._checks_state({"commits": {"nodes": []}}) is None
    no_rollup = {"commits": {"nodes": [{"commit": {"statusCheckRollup": None}}]}}
    assert sw._checks_state(no_rollup) is None


def test_checks_state_reads_the_head_commit_rollup(sw):
    pr = {"commits": {"nodes": [{"commit": {"statusCheckRollup": {"state": "FAILURE"}}}]}}
    assert sw._checks_state(pr) == "FAILURE"


def test_a_direct_review_request_is_recognised(sw):
    pr = {"reviewRequests": {"nodes": [{"requestedReviewer": {"__typename": "User", "login": ME}}]}}
    assert sw._review_request(pr, ME)["review_requested_from_me"] is True


def test_someone_elses_review_request_is_not_mine(sw):
    pr = {
        "reviewRequests": {
            "nodes": [{"requestedReviewer": {"__typename": "User", "login": "someone"}}]
        }
    }
    out = sw._review_request(pr, ME)
    assert out["review_requested_from_me"] is False
    assert out["review_requested_from_teams"] == []


def test_a_team_request_is_surfaced_by_slug(sw):
    pr = {
        "reviewRequests": {
            "nodes": [{"requestedReviewer": {"__typename": "Team", "slug": "reviewers"}}]
        }
    }
    assert sw._review_request(pr, ME)["review_requested_from_teams"] == ["reviewers"]


def test_a_missing_review_request_block_is_not_an_error(sw):
    assert sw._review_request({}, ME) == {
        "review_requested_from_me": False,
        "review_requested_from_teams": [],
    }


def test_viewer_reviews_counts_only_mine(sw):
    nodes = [
        {"reviews": {"nodes": [{"author": {"login": ME}}, {"author": {"login": "other"}}]}},
        {"reviews": {"nodes": [{"author": None}, {"author": {"login": ME}}]}},
    ]
    assert sw._viewer_reviews(nodes, ME) == 2


def test_states_are_tallied_so_a_scan_total_is_not_an_open_count(sw):
    nodes = [{"state": "OPEN"}, {"state": "MERGED"}, {"state": "OPEN"}]
    assert sw._tally_states(nodes) == {"OPEN": 2, "MERGED": 1}


# -------------------------------------------------------------- collect --


def base_repo(prs=None, issues=None):
    return {
        "pullRequests": {"nodes": prs or []},
        "issues": {"nodes": issues or []},
    }


def pr_node(**over):
    node = {
        **item(),
        "createdAt": "2026-09-01T00:00:00Z",
        "author": {"login": "someone"},
        "mergedAt": None,
        "closedAt": None,
        "mergedBy": None,
        "comments": {"nodes": []},
        "reviews": {"nodes": []},
        "reviewThreads": {"nodes": []},
        "timelineItems": {"nodes": []},
    }
    node.update(over)
    return node


def kinds(events):
    return [e["kind"] for e in events]


def test_an_opened_pr_becomes_an_event(sw):
    events = sw.collect(base_repo(prs=[pr_node()]), ME)
    assert kinds(events) == ["pr_opened"]
    assert events[0]["actor"] == "someone"
    assert events[0]["is_self"] is False


def test_my_own_activity_is_flagged_as_mine(sw):
    events = sw.collect(base_repo(prs=[pr_node(author={"login": ME})]), ME)
    assert events[0]["is_self"] is True


def test_a_deleted_account_does_not_crash_the_sweep(sw):
    events = sw.collect(base_repo(prs=[pr_node(author=None)]), ME)
    assert events[0]["actor"] == "ghost"


def test_a_close_is_not_attributed_to_the_author(sw):
    """The closer is not in the payload. Naming the author would report the
    wrong person having closed someone's PR."""
    node = pr_node(closedAt="2026-09-02T00:00:00Z", state="CLOSED")
    closed = [e for e in sw.collect(base_repo(prs=[node]), ME) if e["kind"] == "pr_closed"]
    assert closed[0]["actor"] == "ghost"


def test_a_merge_is_attributed_to_whoever_merged_it(sw):
    node = pr_node(mergedAt="2026-09-03T00:00:00Z", mergedBy={"login": "maintainer"})
    merged = [e for e in sw.collect(base_repo(prs=[node]), ME) if e["kind"] == "pr_merged"]
    assert merged[0]["actor"] == "maintainer"


def test_a_merged_pr_does_not_also_report_as_closed(sw):
    node = pr_node(mergedAt="2026-09-03T00:00:00Z", closedAt="2026-09-03T00:00:00Z")
    assert "pr_closed" not in kinds(sw.collect(base_repo(prs=[node]), ME))


def test_a_comment_mentioning_me_is_marked(sw):
    node = pr_node(
        comments={
            "nodes": [
                {
                    "createdAt": "2026-09-04T00:00:00Z",
                    "author": {"login": "reviewer"},
                    "body": f"@{ME} can you look at this?",
                }
            ]
        }
    )
    comment = next(e for e in sw.collect(base_repo(prs=[node]), ME) if e["kind"] == "comment")
    assert comment["mentions_me"] is True
    assert comment["body"].startswith(f"@{ME}")


def test_a_comment_not_mentioning_me_is_not_marked(sw):
    node = pr_node(
        comments={
            "nodes": [
                {"createdAt": "2026-09-04T00:00:00Z", "author": {"login": "x"}, "body": "looks ok"}
            ]
        }
    )
    comment = next(e for e in sw.collect(base_repo(prs=[node]), ME) if e["kind"] == "comment")
    assert comment["mentions_me"] is False


# Every value GitHub gives reviewDecision. None of them says what each reviewer said (#338).
DECISIONS = [None, "REVIEW_REQUIRED", "APPROVED", "CHANGES_REQUESTED"]


@pytest.mark.parametrize("decision", DECISIONS)
def test_no_review_decision_hides_a_review_or_inline_comment(sw, decision):
    node = pr_node(
        reviewDecision=decision,
        reviews={
            "nodes": [
                {
                    "submittedAt": "2026-09-05T00:00:00Z",
                    "state": "CHANGES_REQUESTED",
                    "author": {"login": "reviewer"},
                    "body": "Please fix the split.",
                }
            ]
        },
        reviewThreads={
            "nodes": [
                {
                    "isResolved": False,
                    "comments": {
                        "nodes": [
                            {
                                "createdAt": "2026-09-05T00:01:00Z",
                                "author": {"login": "reviewer"},
                                "body": "This leaks the test set.",
                                "path": "train.py",
                                "line": 12,
                            }
                        ]
                    },
                }
            ]
        },
    )
    events = {e["kind"]: e for e in sw.collect(base_repo(prs=[node]), ME)}
    assert events["review"]["review_state"] == "CHANGES_REQUESTED"
    assert events["review"]["body"] == "Please fix the split."
    inline = events["inline_comment"]
    assert (inline["path"], inline["line"], inline["resolved"]) == ("train.py", 12, False)
    assert inline["body"] == "This leaks the test set."


def test_an_event_without_a_timestamp_is_dropped(sw):
    node = pr_node(createdAt=None)
    assert sw.collect(base_repo(prs=[node]), ME) == []


# ------------------------------------------------------ standing reviews --


def review(who, state, day, typename="User"):
    author = {"__typename": typename, "login": who} if who else None
    when = f"2026-09-{day:02d}T00:00:00Z" if day else None  # a pending review has no time
    return {"submittedAt": when, "state": state, "author": author, "body": ""}


def thread(resolved):
    return {"isResolved": resolved, "comments": {"nodes": []}}


def page(nodes, size=50):
    """What GitHub returns for `last: size`: the newest nodes, and how many there are in all."""
    return {"totalCount": len(nodes), "nodes": nodes[-size:]}


def standing(sw, monkeypatch, capsys, given=(), threads=(), requested=(), **over):
    """The `open_prs` entry main() prints for one open PR of mine, on a sweep with no new event:
    my latest comment, on another PR, is newer than every review."""
    verdicts = [r for r in given if r["state"] not in ("COMMENTED", "PENDING")]
    node = {
        **pr_node(author={"login": ME}, updatedAt="2026-09-20T00:00:00Z"),
        "isDraft": False,
        "mergeable": "MERGEABLE",
        "comments": page([]),
        "reviews": page(list(given)),
        "verdicts": page(verdicts),
        "reviewThreads": page(list(threads)),
        "reviewRequests": page(
            [{"requestedReviewer": r if isinstance(r, dict) else {"login": r}} for r in requested]
        ),
        **over,
    }
    mine = {"createdAt": "2026-09-28T00:00:00Z", "author": {"login": ME}, "body": "done"}
    other = pr_node(number=2, state="MERGED", comments={"nodes": [mine]})
    monkeypatch.setattr(sw, "resolve_repo", lambda _: ("o/n", None))
    monkeypatch.setattr(sw, "graphql", lambda *_: base_repo(prs=[node, other]))
    monkeypatch.setattr(sw, "run", lambda cmd, **_: ME if cmd[2] == "user" else "null")
    monkeypatch.setattr(sys, "argv", ["sweep.py", "o/n", "--window-days", "36500"])
    sw.main()
    out = json.loads(capsys.readouterr().out)
    assert out["events"] == []
    return out["open_prs"][0]


def verdicts(pr):
    return [(r["who"], r["state"], r["when"][8:10]) for r in pr["reviewers"]]


@pytest.mark.parametrize("decision", DECISIONS)
def test_a_quiet_sweep_still_says_who_asked_for_changes(sw, monkeypatch, capsys, decision):
    pr = standing(
        sw,
        monkeypatch,
        capsys,
        given=[review("ann", "CHANGES_REQUESTED", 5), review("bob", "COMMENTED", 6)],
        threads=[thread(False), thread(True)],
        reviewDecision=decision,
    )
    assert pr["reviewDecision"] == decision
    assert verdicts(pr) == [("ann", "CHANGES_REQUESTED", "05"), ("bob", "COMMENTED", "06")]
    assert (pr["reviews"], pr["unresolved_threads"]) == (2, 1)
    assert pr["reviews_partial"] is False


@pytest.mark.parametrize(
    ("said", "want", "commented"),
    [
        (["APPROVED", "COMMENTED"], ("APPROVED", "01"), "02"),
        (["CHANGES_REQUESTED", "COMMENTED", "COMMENTED"], ("CHANGES_REQUESTED", "01"), "03"),
        (["COMMENTED", "COMMENTED"], ("COMMENTED", "02"), None),
        (["COMMENTED", "APPROVED"], ("APPROVED", "02"), None),
        (["CHANGES_REQUESTED", "COMMENTED", "APPROVED"], ("APPROVED", "03"), None),
        (["APPROVED", "CHANGES_REQUESTED"], ("CHANGES_REQUESTED", "02"), None),
        # A dismissed review withdraws the verdict; it does not bring an older one back.
        (["CHANGES_REQUESTED", "DISMISSED"], ("DISMISSED", "02"), None),
        (["DISMISSED", "CHANGES_REQUESTED"], ("CHANGES_REQUESTED", "02"), None),
    ],
)
def test_a_reviewers_last_verdict_stands_and_a_later_comment_is_noted(
    sw, monkeypatch, capsys, said, want, commented
):
    reviews = [review("ann", state, day) for day, state in enumerate(said, 1)]
    pr = standing(sw, monkeypatch, capsys, given=reviews)
    assert verdicts(pr) == [("ann", *want)]
    since = pr["reviewers"][0]["commented_since"]
    assert (since and since[8:10]) == commented


def test_a_conversation_comment_after_a_verdict_is_noted_too(sw, monkeypatch, capsys):
    reviews = [review("ann", "APPROVED", 2), review("bob", "APPROVED", 5)]
    said = [("ann", 1), ("ann", 4), ("ann", 3), ("bob", 3), ("eve", 6), (None, 7)]
    comments = [
        {**review(who, "", day), "createdAt": f"2026-09-{day:02d}T00:00:00Z"} for who, day in said
    ]
    pr = standing(sw, monkeypatch, capsys, given=reviews, comments=page(comments))
    since = {r["who"]: r["commented_since"] for r in pr["reviewers"]}
    assert since == {"ann": "2026-09-04T00:00:00Z", "bob": None}


def test_reviewers_are_listed_by_the_time_of_their_verdict(sw, monkeypatch, capsys):
    said = [("ann", "COMMENTED", 1), ("bob", "APPROVED", 2), ("ann", "APPROVED", 3)]
    pr = standing(sw, monkeypatch, capsys, given=[review(*r) for r in said])
    assert [r["who"] for r in pr["reviewers"]] == ["bob", "ann"]


def test_two_deleted_accounts_do_not_answer_for_each_other(sw, monkeypatch, capsys):
    reviews = [review(None, "CHANGES_REQUESTED", 1), review(None, "APPROVED", 2)]
    # The PR's own author is deleted too, which must not make these the author's own.
    pr = standing(sw, monkeypatch, capsys, given=reviews, author=None)
    assert verdicts(pr) == [("ghost", "CHANGES_REQUESTED", "01"), ("ghost", "APPROVED", "02")]


def test_the_authors_replies_and_a_pending_review_are_no_ones_verdict(sw, monkeypatch, capsys):
    """GitHub records an author's reply to an inline comment as a review of their own PR."""
    reviews = [review(ME, "COMMENTED", 3), review("ann", "PENDING", None)]
    pr = standing(sw, monkeypatch, capsys, given=reviews)
    assert pr["reviewers"] == []
    assert pr["reviews"] == 1


def test_a_bot_and_a_reviewer_asked_again_are_marked(sw, monkeypatch, capsys):
    reviews = [review("copilot", "COMMENTED", 1, "Bot"), review("ann", "CHANGES_REQUESTED", 2)]
    pr = standing(sw, monkeypatch, capsys, given=reviews, requested=["ann", "new"])
    marks = {r["who"]: (r["bot"], r["re_requested"]) for r in pr["reviewers"]}
    assert marks == {"copilot": (True, False), "ann": (False, True)}


def test_a_request_to_a_team_does_not_mark_a_deleted_account(sw, monkeypatch, capsys):
    team = {"__typename": "Team", "slug": "core"}  # a team has no login, nor has the account
    pr = standing(
        sw, monkeypatch, capsys, given=[review(None, "APPROVED", 1)], requested=[team, "ann"]
    )
    assert pr["reviewers"][0]["re_requested"] is False


def test_a_verdict_older_than_a_page_of_comments_still_stands(sw, monkeypatch, capsys):
    reviews = [review("ann", "CHANGES_REQUESTED", 1)] + [review("bob", "COMMENTED", 2)] * 50
    pr = standing(sw, monkeypatch, capsys, given=reviews)
    assert ("ann", "CHANGES_REQUESTED", "01") in verdicts(pr)
    assert pr["reviews_partial"] is True


@pytest.mark.parametrize(
    "surface", ["comments", "reviews", "verdicts", "reviewThreads", "reviewRequests"]
)
def test_a_surface_longer_than_its_page_is_said_to_be_partial(sw, monkeypatch, capsys, surface):
    full = {"totalCount": 51, "nodes": []}
    pr = standing(sw, monkeypatch, capsys, **{surface: full})
    assert pr["reviews_partial"] is True


APPROVED = review("ann", "APPROVED", 1)
# Every value of each, and one GitHub may add. Only the first group is documented as mergeable;
# BEHIND is refused under strict branch rules, and hides a failing required check.
MERGE_STATES = {
    **dict.fromkeys(["CLEAN", "HAS_HOOKS", "UNSTABLE"], True),
    **dict.fromkeys(["UNKNOWN", None], None),
    **dict.fromkeys(["BEHIND", "BLOCKED", "DIRTY", "DRAFT", "SOMETHING_NEW"], False),
}
MERGEABLE = {"MERGEABLE": True, "UNKNOWN": None, None: None, "CONFLICTING": False}


@pytest.mark.parametrize(
    ("case", "answer"),
    [
        ({"given": [APPROVED]}, True),
        ({"given": [APPROVED, review("bob", "COMMENTED", 2)]}, True),
        ({"given": [APPROVED, review("bob", "DISMISSED", 2)]}, True),
        ({"given": [APPROVED], "requested": ["new"]}, True),  # GitHub's word says if it needs them
        ({"given": [APPROVED], "threads": [thread(True)]}, True),
        ({"given": [APPROVED], "comments": {"totalCount": 51, "nodes": []}}, None),
        ({"given": [APPROVED], "reviewRequests": {"totalCount": 21, "nodes": []}}, None),
        ({}, False),
        ({"given": [review("ann", "COMMENTED", 1)]}, False),
        ({"given": [review("ann", "DISMISSED", 1)]}, False),
        ({"given": [review("robot", "APPROVED", 1, "Bot")]}, False),
        ({"given": [APPROVED, review("bob", "CHANGES_REQUESTED", 2)]}, False),
        ({"given": [APPROVED, review("robot", "CHANGES_REQUESTED", 2, "Bot")]}, False),
        ({"given": [APPROVED], "requested": ["ann"]}, False),
        ({"given": [APPROVED, review("bob", "COMMENTED", 2)], "requested": ["bob"]}, False),
        ({"given": [APPROVED], "threads": [thread(False)]}, False),
        ({"given": [APPROVED], "isDraft": True}, False),
    ],
)
def test_ready_to_merge_needs_github_and_the_reviewers_to_agree(
    sw, monkeypatch, capsys, case, answer
):
    """`answer` is for a PR GitHub lets merge. One no is a no, else one unknown is unknown."""
    monkeypatch.setattr(sw, "_settle_mergeable", lambda *_: [])
    got, want = {}, {}
    for cell in itertools.product(DECISIONS, MERGE_STATES, MERGEABLE):
        decision, state, mergeable = cell
        over = {"reviewDecision": decision, "mergeStateStatus": state, "mergeable": mergeable}
        got[cell] = standing(sw, monkeypatch, capsys, **case, **over)["ready_to_merge"]
        parts = [answer, decision in (None, "APPROVED"), MERGE_STATES[state], MERGEABLE[mergeable]]
        want[cell] = False if False in parts else None if None in parts else True
    assert got == want


# --------------------------------------------------------------- QUERY --


def parse_selection(tokens):
    """[(alias, field, arguments, selection)] up to the closing brace, which it consumes. The
    selection of a plain value is None."""
    fields = []
    while (alias := tokens.pop(0)) != "}":
        name, args = alias, []
        if alias == "...":
            assert tokens.pop(0) == "on"
            name = tokens.pop(0)
        elif tokens[0] == ":":
            tokens.pop(0)
            name = tokens.pop(0)
        if tokens[0] == "(":
            while (token := tokens.pop(0)) != ")":
                args.append(token)
        inner = None
        if tokens[0] == "{":
            tokens.pop(0)
            inner = parse_selection(tokens)
        fields.append((alias, name, " ".join(args), inner))
    return fields


def answer_query(selection, raw, variables):
    """What GitHub returns for `selection`: only what it names. A list in `raw` is a connection,
    oldest first, and a field `raw` does not hold is null."""
    out = {}
    for alias, name, args, inner in selection:
        if alias == "...":
            if raw["__typename"] == name:
                out |= answer_query(inner, raw, variables)
            continue
        value = raw.get(name)
        paged = re.search(r"\b(first|last) : \$?(\w+)", args)
        if paged:
            if states := re.search(r"states : \[ ([^]]*) \]", args):
                value = [v for v in value if v["state"] in states[1].split()]
            if "direction : DESC" in args:
                value = value[::-1]
            size = int(variables.get(paged[2], paged[2]))
            nodes = value[:size] if paged[1] == "first" else value[-size:]
            value = {"totalCount": len(value), "nodes": nodes}
        if inner is not None and isinstance(value, list):
            value = [answer_query(inner, v, variables) for v in value]
        elif inner is not None and value is not None:
            value = answer_query(inner, value, variables)
        out[alias] = value
    return out


def expected(raw, name=""):
    """What the sweep should be given of `raw`, written out here rather than read from QUERY."""
    if isinstance(raw, list):
        cuts = {
            "pullRequests": raw[:0:-1],  # newest first, without the one past the scan
            "issues": raw[:0:-1],
            "commits": raw[-1:],
            "assignees": raw[:10],
            "reviewRequests": raw[:20],
            "thread comments": raw[:50],
        }
        nodes = cuts.get(name, raw[-50:])
        return {"totalCount": len(raw), "nodes": [expected(v) for v in nodes]}
    if not isinstance(raw, dict):
        return raw
    out = {k: expected(v, f"thread {k}" if "isResolved" in raw else k) for k, v in raw.items()}
    if "reviews" in raw:
        kept = [r for r in raw["reviews"] if r["state"] not in ("COMMENTED", "PENDING")]
        out["verdicts"] = expected(kept)
    return out


def without_one(selection, path=""):
    """(label, field, selection) for each field left out of `selection`, and each argument that
    chooses what comes back turned round or left out."""
    for i, (alias, name, args, inner) in enumerate(selection):
        here = f"{path}/{name if alias == '...' else alias}"

        def swap(*new, i=i):
            return [*selection[:i], *new, *selection[i + 1 :]]

        yield here, name, swap()
        listed = re.search(r"states : \[ ([^]]*) \]", args)
        turns = [("first :", "last :"), ("last :", "first :"), ("DESC", "ASC")]
        turns += [(f" {state} ", " ") for state in (listed[1].split() if listed else [])]
        for old, new in turns:
            if old in args:
                changed = (alias, name, args.replace(old, new), inner)
                yield f"{here} with {new or 'no'} for {old}", None, swap(changed)
        for label, field, less in without_one(inner or [], here):
            yield label, field, swap((alias, name, args, less))


def said(who, day, typename="User", **over):
    entry = {**review(who, "", day, typename), "createdAt": f"2026-09-{day:02d}T00:00:00Z"}
    return {**entry, "body": f"{who} on {day}", **over}


def query_repo():
    """A repo on which every part of QUERY shows, and the --prs and --issues that cut it short."""
    ann, core = {"__typename": "User", "login": "ann"}, {"__typename": "Team", "slug": "core"}
    robot = {"__typename": "Bot", "login": "robot"}
    talk = [said("eve", 1)] * 55 + [said("ann", 9)]
    inline = said("bob", 8, path="train.py", line=12)
    quiet = {
        **pr_node(author={"__typename": "User", "login": ME}, updatedAt="2026-09-20T00:00:00Z"),
        "isDraft": False,
        "reviewDecision": "APPROVED",
        "mergeable": "MERGEABLE",
        "mergeStateStatus": "CLEAN",
        **{k: [] for k in ("commits", "comments", "reviews", "reviewThreads", "reviewRequests")},
    }
    checks = [{"commit": {"statusCheckRollup": {"state": s}}} for s in ("SUCCESS", "FAILURE")]
    busy = {
        "commits": checks,
        "reviewRequests": [{"requestedReviewer": r} for r in [ann, core, robot] + [core] * 18],
        "comments": talk,
        "reviews": [
            *[said("fay", 1, state="DISMISSED")] * 55,
            said("ann", 1, state="CHANGES_REQUESTED"),
            said("carl", 2, state="DISMISSED"),
            said("dora", 3, state="APPROVED"),
            said("scanner", 3, "Bot", state="APPROVED"),
            *[said("eve", 4, state="COMMENTED")] * 55,
            said("robot", 5, "Bot", state="COMMENTED"),
        ],
        "reviewThreads": [{"isResolved": True, "comments": []}] * 55
        + [{"isResolved": False, "comments": [inline] * 50 + [said("late", 9)]}],
    }
    issue = {
        **item(5, "An issue", "https://example/5"),
        "author": ann,
        "assignees": [{"login": f"helper{n}"} for n in range(11)],
        "comments": talk,
        "createdAt": "2026-09-01T00:00:00Z",
        "updatedAt": "2026-09-09T00:00:00Z",
    }
    merged = {"state": "MERGED", "mergedAt": "2026-09-10T00:00:00Z", "mergedBy": ann}
    raw = {
        "viewerPermission": "WRITE",
        "pullRequests": [  # the least recently updated first
            {**quiet, "number": 9, "title": "Past the scan"},
            quiet,  # nothing on it is partial, so every page's count is read
            {**quiet, **busy, "number": 2},
            {**quiet, **merged, "number": 3},
            {**quiet, "number": 4, "state": "CLOSED", "closedAt": "2026-09-11T00:00:00Z"},
        ],
        "issues": [
            {**issue, "number": 8, "title": "Past the scan"},
            issue,
            {**issue, "number": 6, "state": "CLOSED", "closedAt": "2026-09-12T00:00:00Z"},
        ],
    }
    return raw, ["--prs", "4", "--issues", "2"]


def test_the_sweep_asks_for_everything_it_reads(sw, monkeypatch, capsys):
    """QUERY must bring the report it should, and each part of it, left out in turn, must change
    that report or stop the sweep: otherwise this repo does not show the part is there."""
    raw, limits = query_repo()
    edit = None  # the selection to answer in place of the sweep's own

    def run(cmd, **_):
        if cmd[2] != "graphql":
            return ME if cmd[2] == "user" else "null"
        given = dict(arg.split("=", 1) for arg in cmd if "=" in arg)
        selection = parsed(given["query"]) if edit is None else edit
        return json.dumps({"data": answer_query(selection, {"repository": raw}, given)})

    def parsed(query):
        body = re.sub(r"#.*", "", query).partition("{")[2]
        return parse_selection(re.findall(r"\.\.\.|[$\w]+|[{}()\[\]:]", body))

    def swept():
        try:
            sw.main()
        except (KeyError, TypeError, AttributeError, SystemExit) as exc:
            capsys.readouterr()
            return repr(exc)
        return json.loads(capsys.readouterr().out)

    argv = ["sweep.py", "o/n", "--since", "2026-01-01T00:00:00Z", "--max-events", "999", *limits]
    monkeypatch.setattr(sys, "argv", argv)
    monkeypatch.setattr(sw, "run", run)
    whole = swept()
    with monkeypatch.context() as patch:
        patch.setattr(sw, "graphql", lambda *_: expected(raw))
        assert whole == swept()
    assert isinstance(whole, dict), whole

    code = SWEEP_SCRIPT.read_text(encoding="utf-8").replace(sw.QUERY, "")
    unnoticed = []
    for label, field, less in without_one(parsed(sw.QUERY)):
        edit = less
        # A field whose name the code never quotes is asked for but not read, which is harmless.
        if (field is None or f'"{field}"' in code) and swept() == whole:
            unnoticed.append(label)
    assert unnoticed == []


# ---------------------------------------------------------- find_anchor --


def event(kind, ts, is_self=True):
    return {
        "kind": kind,
        "ts": ts,
        "is_self": is_self,
        "number": 1,
        "title": "t",
        "url": "u",
    }


@pytest.fixture
def no_commits(fp):
    """`gh api ... | max` prints the bare string null when the user has none."""
    fp.register(["gh", "api", fp.any()], stdout="null")
    return fp


def test_the_latest_comment_anchors_the_window(sw, no_commits):
    events = [event("comment", "2026-09-01T00:00:00Z"), event("comment", "2026-09-05T00:00:00Z")]
    anchor, source, participation = sw.find_anchor(events, "o/n", ME)
    assert anchor == "2026-09-05T00:00:00Z"
    assert source == "your latest comment"
    assert participation == anchor


def test_the_anchor_is_labelled_by_the_action_that_set_it(sw, no_commits):
    events = [event("issue_opened", "2026-09-05T00:00:00Z")]
    _, source, _ = sw.find_anchor(events, "o/n", ME)
    assert source == "the issue you opened"


def test_someone_elses_activity_does_not_anchor(sw, no_commits):
    events = [event("comment", "2026-09-05T00:00:00Z", is_self=False)]
    assert sw.find_anchor(events, "o/n", ME) == (None, None, None)


def test_a_state_change_on_my_own_item_is_not_participation(sw, no_commits):
    """Counting it would silently drop every comment made before it."""
    events = [event("comment", "2026-09-01T00:00:00Z"), event("pr_closed", "2026-09-09T00:00:00Z")]
    anchor, source, _ = sw.find_anchor(events, "o/n", ME)
    assert anchor == "2026-09-01T00:00:00Z"
    assert source == "your latest comment"


def test_a_later_commit_moves_the_anchor_but_not_participation(sw, fp):
    """Pushing is not reading, so the caller needs both numbers."""
    fp.register(["gh", "api", fp.any()], stdout='"2026-09-10T00:00:00Z"')
    events = [event("comment", "2026-09-01T00:00:00Z")]
    anchor, source, participation = sw.find_anchor(events, "o/n", ME)
    assert anchor == "2026-09-10T00:00:00Z"
    assert source == "your latest commit"
    assert participation == "2026-09-01T00:00:00Z"


def test_an_older_commit_does_not_move_the_anchor(sw, fp):
    fp.register(["gh", "api", fp.any()], stdout='"2026-08-01T00:00:00Z"')
    events = [event("comment", "2026-09-01T00:00:00Z")]
    anchor, source, _ = sw.find_anchor(events, "o/n", ME)
    assert anchor == "2026-09-01T00:00:00Z"
    assert source == "your latest comment"


def test_a_commit_alone_still_anchors(sw, fp):
    fp.register(["gh", "api", fp.any()], stdout='"2026-09-10T00:00:00Z"')
    anchor, source, participation = sw.find_anchor([], "o/n", ME)
    assert anchor == "2026-09-10T00:00:00Z"
    assert source == "your latest commit"
    assert participation is None


# -------------------------------------------------------- resolve_repo --


@pytest.fixture
def clone(tmp_path):
    """A directory that answers `git rev-parse --show-toplevel` as itself."""
    root = tmp_path / "myrepo"
    (root / "src").mkdir(parents=True)
    return root


def register_toplevel(fp, path, root):
    fp.register(["git", "-C", str(path), "rev-parse", "--show-toplevel"], stdout=f"{root}\n")


def test_owner_name_is_taken_verbatim_without_touching_git(sw, fp):
    slug, root = sw.resolve_repo("ajbarea/techne")
    assert (slug, root) == ("ajbarea/techne", None)
    assert fp.call_count(["git", fp.any()]) == 0


def test_a_clone_path_resolves_through_gh_not_the_remote_url(sw, fp, clone):
    """A parsed remote yields owner/repo.git, which 404s on every later call."""
    register_toplevel(fp, clone, clone)
    fp.register(
        ["gh", "repo", "view", "--json", "nameWithOwner", "-q", ".nameWithOwner"],
        stdout="ajbarea/myrepo\n",
    )
    slug, root = sw.resolve_repo(str(clone))
    assert slug == "ajbarea/myrepo"
    assert root == clone


def test_a_subdirectory_of_a_clone_still_resolves(sw, fp, clone):
    """Testing for path/.git would fail here; only the toplevel holds it."""
    inner = clone / "src"
    register_toplevel(fp, inner, clone)
    fp.register(
        ["gh", "repo", "view", "--json", "nameWithOwner", "-q", ".nameWithOwner"],
        stdout="ajbarea/myrepo\n",
    )
    slug, root = sw.resolve_repo(str(inner))
    assert (slug, root) == ("ajbarea/myrepo", clone)


def test_a_bare_name_is_looked_up_under_the_workspace_root(sw, fp, clone, monkeypatch):
    monkeypatch.setattr(sw, "named_checkout", lambda name: clone.parent / name)
    register_toplevel(fp, clone, clone)
    fp.register(
        ["gh", "repo", "view", "--json", "nameWithOwner", "-q", ".nameWithOwner"],
        stdout="ajbarea/myrepo\n",
    )
    assert sw.resolve_repo("myrepo")[0] == "ajbarea/myrepo"


def test_an_unresolvable_name_says_where_it_looked(sw, fp, tmp_path, monkeypatch):
    monkeypatch.setattr(sw, "named_checkout", lambda name: tmp_path / name)
    monkeypatch.chdir(tmp_path)
    fp.keep_last_process(True)  # every candidate path is probed, not just one
    fp.register(["git", fp.any()], returncode=128, stderr="not a git repository")
    with pytest.raises(SystemExit, match="cannot resolve repo"):
        sw.resolve_repo("nosuchrepo")


# ------------------------------------------------------- nested_clones --


def make_clone(path):
    (path / ".git").mkdir(parents=True)
    return path


def test_a_clone_one_level_down_is_surfaced(sw, tmp_path):
    outer = make_clone(tmp_path / "outer")
    inner = make_clone(outer / "inner")
    assert sw.nested_clones(outer, outer) == [inner]


def test_the_outer_clone_does_not_report_itself(sw, tmp_path):
    outer = make_clone(tmp_path / "outer")
    assert sw.nested_clones(outer, outer) == []


def test_a_clone_inside_a_clone_is_not_descended_into(sw, tmp_path):
    """Its subtree holds no sibling clone, and walking it is wasted work."""
    outer = make_clone(tmp_path / "outer")
    inner = make_clone(outer / "inner")
    make_clone(inner / "deeper")
    assert sw.nested_clones(outer, outer) == [inner]


def test_dependency_trees_are_not_walked(sw, tmp_path):
    outer = make_clone(tmp_path / "outer")
    make_clone(outer / "node_modules" / "pkg")
    assert sw.nested_clones(outer, outer) == []


def test_hidden_directories_are_not_walked(sw, tmp_path):
    outer = make_clone(tmp_path / "outer")
    make_clone(outer / ".cache" / "pkg")
    assert sw.nested_clones(outer, outer) == []


def test_the_depth_limit_stops_the_walk(sw, tmp_path):
    outer = make_clone(tmp_path / "outer")
    deep = outer
    for part in ("a", "b", "c", "d", "e"):
        deep = deep / part
    make_clone(deep)
    assert sw.nested_clones(outer, outer) == []


def test_no_sibling_clone_is_silently_dropped(sw, tmp_path):
    """NESTED_STOP_DESCENT_AFTER stops the walk going deeper and deliberately
    does not truncate the result: a clone left out of the report is the false
    all-clear this whole function exists to prevent."""
    outer = make_clone(tmp_path / "outer")
    for n in range(sw.NESTED_STOP_DESCENT_AFTER + 5):
        make_clone(outer / f"repo{n:02d}")
    assert len(sw.nested_clones(outer, outer)) == sw.NESTED_STOP_DESCENT_AFTER + 5


# ------------------------------------------------- pre-anchor retention --


def ev(ts, *, is_self=False, mentions=False, number=1, kind="comment"):
    return {
        "ts": ts,
        "kind": kind,
        "is_self": is_self,
        "mentions_me": mentions,
        "number": number,
        "title": "t",
        "url": "u",
    }


def test_a_mention_the_anchor_skipped_is_pulled_back(sw):
    """A commit moved the anchor past a comment the user never read."""
    gap = ev("2026-09-05T00:00:00Z", mentions=True)
    merged, pre = sw.retain_pre_anchor(
        [gap], [], "2026-09-01T00:00:00Z", "2026-09-10T00:00:00Z", set(), False
    )
    assert pre == [gap]
    assert merged == [gap]
    assert gap["before_anchor"] is True


def test_activity_on_my_own_item_is_pulled_back_too(sw):
    gap = ev("2026-09-05T00:00:00Z", number=7)
    _, pre = sw.retain_pre_anchor(
        [gap], [], "2026-09-01T00:00:00Z", "2026-09-10T00:00:00Z", {7}, False
    )
    assert pre == [gap]


def test_unrelated_chatter_in_the_gap_stays_dropped(sw):
    gap = ev("2026-09-05T00:00:00Z", number=99)
    _, pre = sw.retain_pre_anchor(
        [gap], [], "2026-09-01T00:00:00Z", "2026-09-10T00:00:00Z", {7}, False
    )
    assert pre == []


def test_my_own_comment_in_the_gap_is_not_something_to_catch_up_on(sw):
    gap = ev("2026-09-05T00:00:00Z", is_self=True, mentions=True)
    _, pre = sw.retain_pre_anchor(
        [gap], [], "2026-09-01T00:00:00Z", "2026-09-10T00:00:00Z", set(), False
    )
    assert pre == []


def test_nothing_is_pulled_back_when_the_window_was_capped(sw):
    """The gap is already wide there, and window_capped says so."""
    gap = ev("2026-09-05T00:00:00Z", mentions=True)
    _, pre = sw.retain_pre_anchor(
        [gap], [], "2026-09-01T00:00:00Z", "2026-09-10T00:00:00Z", set(), True
    )
    assert pre == []


def test_no_participation_means_no_gap_to_pull_from(sw):
    gap = ev("2026-09-05T00:00:00Z", mentions=True)
    _, pre = sw.retain_pre_anchor([gap], [], None, "2026-09-10T00:00:00Z", set(), False)
    assert pre == []


def test_an_anchor_set_by_participation_leaves_no_gap(sw):
    gap = ev("2026-09-05T00:00:00Z", mentions=True)
    _, pre = sw.retain_pre_anchor(
        [gap], [], "2026-09-10T00:00:00Z", "2026-09-10T00:00:00Z", set(), False
    )
    assert pre == []


def test_retained_events_are_merged_in_time_order(sw):
    gap = ev("2026-09-05T00:00:00Z", mentions=True)
    later = ev("2026-09-20T00:00:00Z")
    merged, _ = sw.retain_pre_anchor(
        [gap], [later], "2026-09-01T00:00:00Z", "2026-09-10T00:00:00Z", set(), False
    )
    assert [e["ts"] for e in merged] == ["2026-09-05T00:00:00Z", "2026-09-20T00:00:00Z"]


# ------------------------------------------------------ event selection --


def test_everything_is_reported_when_under_budget(sw):
    events = [ev(f"2026-09-0{n}T00:00:00Z") for n in range(1, 4)]
    reported, collapsed, omitted = sw.select_reported(events, set(), 80)
    assert len(reported) == 3
    assert collapsed is None
    assert omitted == 0


def test_a_merge_storm_collapses_to_a_tally(sw):
    state = [
        ev(f"2026-09-{n:02d}T00:00:00Z", kind="pr_merged", number=n)
        for n in range(1, sw.MAX_STATE_EVENTS + 6)
    ]
    reported, collapsed, _ = sw.select_reported(state, set(), 80)
    assert collapsed["pr_merged"]["count"] == sw.MAX_STATE_EVENTS + 5
    assert len(collapsed["pr_merged"]["numbers"]) == sw.MAX_STATE_EVENTS + 5
    assert len(reported) == sw.MAX_STATE_EVENTS


def test_conversation_is_never_collapsed(sw):
    talk = [
        ev(f"2026-09-{n:02d}T00:00:00Z", kind="comment", number=n)
        for n in range(1, sw.MAX_STATE_EVENTS + 6)
    ]
    reported, collapsed, _ = sw.select_reported(talk, set(), 80)
    assert collapsed is None
    assert len(reported) == len(talk)


def test_a_mention_survives_a_flood_of_unrelated_chatter(sw):
    """The one comment that matters must not be buried by a busy upstream."""
    mention = ev("2026-09-01T00:00:00Z", mentions=True, number=1)
    noise = [ev(f"2026-09-{n:02d}T00:00:00Z", number=50 + n) for n in range(2, 20)]
    reported, _, omitted = sw.select_reported([mention, *noise], set(), 5)
    assert mention in reported
    assert len(reported) == 5
    assert omitted == len(noise) + 1 - 5


def test_unaddressed_events_compete_on_recency(sw):
    noise = [ev(f"2026-09-{n:02d}T00:00:00Z", number=50 + n) for n in range(1, 11)]
    reported, _, _ = sw.select_reported(noise, set(), 3)
    assert [e["ts"] for e in reported] == [
        "2026-09-08T00:00:00Z",
        "2026-09-09T00:00:00Z",
        "2026-09-10T00:00:00Z",
    ]


def test_more_addressed_events_than_budget_are_all_still_kept(sw):
    """Being over budget is not a reason to drop something aimed at the user."""
    mine = [ev(f"2026-09-{n:02d}T00:00:00Z", mentions=True, number=n) for n in range(1, 9)]
    reported, _, omitted = sw.select_reported(mine, set(), 3)
    assert len(reported) == 8
    assert omitted == 0


def test_reported_events_come_back_in_time_order(sw):
    events = [ev("2026-09-09T00:00:00Z"), ev("2026-09-02T00:00:00Z", mentions=True)]
    reported, _, _ = sw.select_reported(events, set(), 80)
    assert [e["ts"] for e in reported] == ["2026-09-02T00:00:00Z", "2026-09-09T00:00:00Z"]


def test_missing_gh_names_the_install_and_the_setup_skill(sw, monkeypatch, tmp_path):
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("TECHNE_DOCTOR_OS", "debian")
    with pytest.raises(SystemExit) as exc:
        sw.run(["gh", "api", "user"])
    message = str(exc.value)
    assert "https://cli.github.com" in message
    assert "!gh auth login --hostname github.com" in message
    assert message.rstrip().endswith("everything else this plugin needs.")


def test_missing_gh_leaves_no_bytecode_in_the_plugin(tmp_path):
    plugin = tmp_path / "techne"
    shutil.copytree(
        ROOT / "plugins" / "techne",
        plugin,
        ignore=shutil.ignore_patterns("__pycache__", "evals", "eval-fixtures"),
    )
    script = plugin / "skills" / "catchup" / "scripts" / "sweep.py"
    proc = subprocess.run(
        [sys.executable, str(script), "owner/name"],
        env={"PATH": str(tmp_path), "HOME": str(tmp_path)},
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 1 and "/techne:setup" in proc.stderr, proc.stderr
    assert not list(plugin.rglob("__pycache__"))


@pytest.mark.parametrize(
    "body, expected",
    [('workspace_root = "~/w"\n', "home/w"), ("# workspace_root = '/x'\n", None),
     ("workspace_root = [", None), (None, None)],
)  # fmt: skip
def test_the_workspace_root_is_read_as_toml_with_cwd_as_fallback(
    sw, tmp_path, monkeypatch, body, expected
):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    path = tmp_path / "techne.toml"
    if body is not None:
        path.write_text(body, encoding="utf-8")
    monkeypatch.setattr(sw, "TECHNE_TOML", path)
    monkeypatch.chdir(tmp_path)
    want = tmp_path / expected if expected else tmp_path.parent
    assert sw.named_checkout("r") == want / "r"


def test_an_unreadable_config_says_why_before_falling_back(sw, tmp_path, monkeypatch, capsys):
    path = tmp_path / "techne.toml"
    path.write_text('workspace_root = "/w"\n[board]\nnumber = 07\n', encoding="utf-8")
    monkeypatch.setattr(sw, "TECHNE_TOML", path)
    monkeypatch.chdir(tmp_path)
    assert sw.named_checkout("r") == tmp_path.parent / "r"
    assert "is not valid TOML" in capsys.readouterr().err


def test_a_bare_name_that_is_no_clone_never_falls_back_to_the_cwd_repo(
    sw, fp, clone, tmp_path, monkeypatch
):
    ws = tmp_path / "ws"
    monkeypatch.setattr(sw, "named_checkout", lambda name: ws / name)
    monkeypatch.chdir(clone)
    fp.register(["git", "-C", str(ws / "zzz"), "rev-parse", "--show-toplevel"], returncode=128)
    register_toplevel(fp, clone, clone)  # the cwd is a clone, and must not be used
    fp.register(["gh", "repo", "view", fp.any()], stdout="someone/myrepo\n")
    with pytest.raises(SystemExit, match=r"cannot resolve repo 'zzz'.*run with no argument"):
        sw.resolve_repo("zzz")
