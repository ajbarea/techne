"""Unit tests for techne:catchup's sweep.

The failure this skill cannot recover from is a false all-clear: reporting
"nothing to catch up on" while a blocking comment sits unread. Most of what
follows guards a path that would produce one quietly.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import time

import pytest
from conftest import ROOT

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


def page(nodes):
    return {"nodes": nodes[-20:]}


def reported(sw, monkeypatch, capsys, repo, *argv):
    """What main() prints for `repo`, the payload GitHub answers with."""
    monkeypatch.setattr(sw, "graphql", lambda *_, **__: repo)
    monkeypatch.setattr(sw, "run", lambda cmd, **_: ME if cmd[2] == "user" else "null")
    monkeypatch.setattr(sys, "argv", ["sweep.py", "o/n", "--window-days", "36500", *argv])
    sw.main()
    return json.loads(capsys.readouterr().out)


def standing(sw, monkeypatch, capsys, given=(), requested=(), **over):
    """The `open_prs` entry main() prints for one open PR of mine, on a sweep with no new event:
    my latest comment, on another PR, is newer than every review."""
    node = {
        **pr_node(author={"login": ME}, updatedAt="2026-09-20T00:00:00Z"),
        "isDraft": False,
        "mergeable": "MERGEABLE",
        "reviews": page(list(given)),
        "verdicts": page([r for r in given if r["state"] not in ("COMMENTED", "PENDING")]),
        "reviewRequests": page([{"requestedReviewer": r} for r in requested]),
        **over,
    }
    mine = {"createdAt": "2026-09-28T00:00:00Z", "author": {"login": ME}, "body": "done"}
    other = pr_node(number=2, state="MERGED", comments={"nodes": [mine]})
    out = reported(sw, monkeypatch, capsys, base_repo(prs=[node, other]))
    assert out["events"] == []
    return out["open_prs"][0] | {"cut_off": [lst for c in out["cut_off"] for lst in c["lists"]]}


def verdicts(pr):
    return [(r["who"], r["state"], r["when"][8:10]) for r in pr["reviewers"]]


@pytest.mark.parametrize("decision", DECISIONS)
def test_a_quiet_sweep_still_says_who_asked_for_changes(sw, monkeypatch, capsys, decision):
    pr = standing(
        sw,
        monkeypatch,
        capsys,
        given=[review("ann", "CHANGES_REQUESTED", 5), review("bob", "COMMENTED", 6)],
        reviewThreads=page([thread(False), thread(True)]),
        reviewDecision=decision,
    )
    assert pr["reviewDecision"] == decision
    assert verdicts(pr) == [("ann", "CHANGES_REQUESTED", "05"), ("bob", "COMMENTED", "06")]
    assert (pr["unresolved_threads"], pr["cut_off"]) == (1, [])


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


def test_a_bot_and_a_reviewer_asked_again_are_marked(sw, monkeypatch, capsys):
    reviews = [review("copilot", "COMMENTED", 1, "Bot"), review("ann", "CHANGES_REQUESTED", 2)]
    pr = standing(
        sw, monkeypatch, capsys, given=reviews, requested=[{"login": "ann"}, {"login": "new"}]
    )
    marks = {r["who"]: (r["bot"], r["re_requested"]) for r in pr["reviewers"]}
    assert marks == {"copilot": (True, False), "ann": (False, True)}


def test_a_request_to_a_team_does_not_mark_a_deleted_account(sw, monkeypatch, capsys):
    team = {"__typename": "Team", "slug": "core"}  # a team has no login, nor has the account
    pr = standing(sw, monkeypatch, capsys, given=[review(None, "APPROVED", 1)], requested=[team])
    assert pr["reviewers"][0]["re_requested"] is False


def test_a_verdict_older_than_a_page_of_comments_still_stands(sw, monkeypatch, capsys):
    reviews = [review("ann", "CHANGES_REQUESTED", 1)] + [review("bob", "COMMENTED", 2)] * 20
    pr = standing(sw, monkeypatch, capsys, given=reviews)
    assert ("ann", "CHANGES_REQUESTED", "01") in verdicts(pr)
    assert pr["cut_off"] == ["reviews"]


@pytest.mark.parametrize(
    ("surface", "size"),
    [
        ("comments", 20),
        ("reviews", 20),
        ("verdicts", 20),
        ("reviewThreads", 20),
        ("reviewRequests", 20),
    ],
)
def test_a_full_page_is_named_as_cut_off(sw, monkeypatch, capsys, surface, size):
    said = {**review("ann", "APPROVED", 1), "createdAt": "2026-09-01T00:00:00Z", **thread(True)}
    for count, want in ((size, [surface]), (size - 1, [])):
        full = {surface: {"nodes": [said] * count}}
        assert standing(sw, monkeypatch, capsys, **full)["cut_off"] == want


def test_a_thread_longer_than_a_page_is_cut_off_too(sw, monkeypatch, capsys):
    reply = {"createdAt": "2026-09-01T00:00:00Z", "author": None, "body": ""}
    long = {"isResolved": False, "comments": page([reply] * 20)}
    assert standing(sw, monkeypatch, capsys, reviewThreads=page([long]))["cut_off"] == [
        "reviewThreads"
    ]


def issue_node(**over):
    node = {**item(4, "An issue", "https://example/4"), "author": None, "closedAt": None}
    node |= {"createdAt": "2026-09-01T00:00:00Z", "updatedAt": "2026-09-09T00:00:00Z"}
    return {**node, "assignees": page([]), "comments": page([]), **over}


CLOSED = {"state": "CLOSED", "closedAt": "2026-09-08T00:00:00Z"}
MERGED = {"state": "MERGED", "mergedAt": "2026-09-08T00:00:00Z"}
TALK = {**review("ann", "COMMENTED", 2), "createdAt": "2026-09-02T00:00:00Z"}


@pytest.mark.parametrize(
    ("kind", "node", "lists"),
    [
        ("issue", issue_node(comments=page([TALK] * 22)), ["comments"]),
        ("issue", issue_node(**CLOSED, comments=page([TALK] * 22)), ["comments"]),
        ("pr", pr_node(**MERGED, reviews=page([TALK] * 47)), ["reviews"]),
        ("pr", pr_node(**CLOSED, comments=page([TALK] * 22)), ["comments"]),
        ("pr", pr_node(**CLOSED, reviewThreads=page([thread(True)] * 22)), ["reviewThreads"]),
    ],
)
def test_every_scanned_item_says_which_lists_were_cut_off(
    sw, monkeypatch, capsys, kind, node, lists
):
    """An old request for changes on a merged PR is as easily lost as one on an open PR."""
    quiet = {"prs": [pr_node(number=8, **MERGED)], "issues": [issue_node(number=9)]}
    quiet["prs" if kind == "pr" else "issues"].append(node)
    out = reported(sw, monkeypatch, capsys, base_repo(**quiet))
    about = {k: node[k] for k in ("number", "state", "title", "url")}
    assert out["cut_off"] == [{"item_type": kind, **about, "lists": lists}]


# ---------------------------------------------------------------- scan --


def answers(sw, monkeypatch, *replies):
    """Have `gh api graphql` give `replies` in turn; returns the page sizes each call asked for."""
    asked, left = [], list(replies)

    def run(cmd, **_):
        given = dict(arg.split("=", 1) for arg in cmd if "=" in arg)
        asked.append(tuple(int(given[k]) for k in ("prs", "issues", "nested")))
        reply = left.pop(0)
        if reply is None:
            return json.dumps({"data": {"repository": base_repo()}})
        raise SystemExit(f"catchup: `gh api graphql` failed: {reply}")

    monkeypatch.setattr(sw, "run", run)
    return asked


LIMIT = "Resource limits for this query exceeded"


def test_a_query_github_can_answer_is_asked_once_in_full(sw, monkeypatch):
    asked = answers(sw, monkeypatch, None)
    _, pages, refused = sw.scan("o", "n", 50, 50)
    assert (asked, refused) == ([(50, 50, 20)], None)
    assert pages == {"prs": 50, "issues": 50, "nested": 20}


@pytest.mark.parametrize("reply", [LIMIT, "gh: HTTP 502", "unexpected end of JSON input"])
def test_a_query_too_heavy_for_github_is_asked_again_with_smaller_pages(sw, monkeypatch, reply):
    asked = answers(sw, monkeypatch, reply, None)
    _, pages, refused = sw.scan("o", "n", 50, 1)
    assert asked == [(50, 1, 20), (25, 1, 10)]
    assert pages == {"prs": 25, "issues": 1, "nested": 10}
    assert refused in reply


@pytest.mark.parametrize(
    ("replies", "calls"), [([LIMIT, LIMIT], 2), ([LIMIT, "HTTP 502"], 2), (["HTTP 401"], 1)]
)
def test_a_failure_that_smaller_pages_do_not_cure_exits_with_its_reason(
    sw, monkeypatch, replies, calls
):
    asked = answers(sw, monkeypatch, *replies)
    with pytest.raises(SystemExit, match=replies[-1]):
        sw.scan("o", "n", 50, 50)
    assert len(asked) == calls


def test_a_missing_gh_is_not_called_a_refusal(sw, monkeypatch, tmp_path):
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(SystemExit) as exc:
        sw.scan("o", "n", 50, 50)
    assert "refused" not in str(exc.value)


# A refusal GitHub gave on 2026-12-26, while `gh api rate_limit` still showed 4481 points left.
OUT_OF_POINTS = """HTTP/2.0 200 OK
X-Ratelimit-Limit: 5000
X-Ratelimit-Remaining: 0
X-Ratelimit-Reset: 1798338164
X-Ratelimit-Resource: graphql

{"errors":[{"type":"RATE_LIMIT","message":"API rate limit already exceeded for user ID 1."}]}"""


@pytest.mark.parametrize(
    ("reason", "answer", "calls", "said"),
    [
        (
            "API rate limit already exceeded for user ID 1.",
            OUT_OF_POINTS,
            2,
            time.strftime("again at %H:%M", time.localtime(1798338164)),
        ),
        ("API rate limit exceeded for user ID 1.", "", 2, "for user ID 1."),
        ("You have exceeded a secondary rate limit. Please wait a few minutes", "", 1, "a few min"),
    ],
)
def test_a_rate_limit_exits_with_its_reset_time_and_no_second_try(
    sw, fp, reason, answer, calls, said
):
    """Smaller pages do not bring points back, and a secondary limit is not to be asked again."""
    fp.register(["gh", "api", "graphql", fp.any()], returncode=1, stderr=f"gh: {reason}")
    fp.register(["gh", "api", "-i", "graphql", fp.any()], returncode=1, stdout=answer)
    with pytest.raises(SystemExit) as exc:
        sw.scan("o", "n", 50, 50)
    assert reason in str(exc.value) and said in str(exc.value)
    assert "pullRequests" not in str(exc.value)  # the reason, not the whole query
    assert len(fp.calls) == calls


def test_the_report_says_what_a_smaller_scan_left_out(sw, monkeypatch, capsys):
    pages = {"prs": 1, "issues": 16, "nested": 1}
    comment = {"createdAt": "2026-09-02T00:00:00Z", "author": None, "body": "hm"}
    node = pr_node(isDraft=False, updatedAt="", comments=page([comment]))
    node |= {"verdicts": page([]), "reviewRequests": page([])}
    monkeypatch.setattr(sw, "scan", lambda *_: (base_repo(prs=[node]), pages, LIMIT))
    out = reported(sw, monkeypatch, capsys, None)
    assert out["scan_reduced"] == {"because": LIMIT, "pages": pages}
    assert out["truncated"] is True
    assert (out["counts"]["pr_cap"], out["counts"]["issue_cap"]) == (1, 16)
    assert [c["lists"] for c in out["cut_off"]] == [["comments"]]


# --------------------------------------------------------------- QUERY --


def selected(tokens):
    """{field or alias: its own selection, None for a plain value} up to the closing brace."""
    fields = {}
    while (name := tokens.pop(0)) != "}":
        if name == "...":
            name = f"{tokens.pop(0)} {tokens.pop(0)}"  # "on User"
        if tokens[0] == ":":
            del tokens[:2]  # the alias is the key; the field behind it does not matter here
        fields[name] = selected(tokens) if tokens[0] == "{" and tokens.pop(0) else None
    return fields


def only(value, fields):
    """`value` with nothing in it but what the query names."""
    if isinstance(value, list):
        return [only(v, fields) for v in value]
    if fields is None or value is None:
        return value
    out = {}
    for name, inner in fields.items():
        if not name.startswith("on "):
            out[name] = only(value.get(name), inner)
        elif name == f"on {value['__typename']}":
            out |= only(value, inner)
    return out


def test_the_query_names_every_field_the_sweep_reads(sw, monkeypatch, capsys):
    """The report must be the same from the fields QUERY names as from all there are. This says
    nothing of its arguments: how many, in what order, filtered by what."""

    def said(who, day, typename="User", **over):
        when = f"2026-09-{day:02d}T00:00:00Z"
        author = {"__typename": typename, "login": who}
        return {"createdAt": when, "submittedAt": when, "author": author, "body": who, **over}

    ann = {"__typename": "User", "login": "ann"}
    asked = [ann, {"__typename": "Team", "slug": "core"}, {"__typename": "Bot", "login": "robot"}]
    inline = said("bob", 8, path="train.py", line=12)
    checks = {"commit": {"statusCheckRollup": {"state": "FAILURE"}}}
    given = [
        said("ann", 1, state="CHANGES_REQUESTED"),
        said("robot", 2, "Bot", state="APPROVED"),
        said("scanner", 3, "Bot", state="COMMENTED"),
    ]
    pr = {
        **pr_node(
            author={"login": "dana"}, updatedAt="2026-09-20T00:00:00Z", mergeable="MERGEABLE"
        ),
        **{"isDraft": False, "reviewDecision": "APPROVED", "mergeStateStatus": "CLEAN"},
        "commits": page([checks]),
        "reviewRequests": page([{"requestedReviewer": r} for r in asked]),
        "comments": page([said("ann", 9)]),
        "reviews": page(given),
        "verdicts": page(given[:2]),
        "reviewThreads": page([{"isResolved": True, "comments": page([inline])}]),
    }
    merged = {**pr, "number": 2, "state": "MERGED", "mergedAt": "2026-09-10T00:00:00Z"}
    closed = {**pr, "number": 3, "state": "CLOSED", "closedAt": "2026-09-11T00:00:00Z"}
    issue = {
        **{**item(4, "An issue"), "author": ann, "assignees": page([ann])},
        **{"comments": page([said("eve", 7)]), "closedAt": None},
        **{"createdAt": "2026-09-01T00:00:00Z", "updatedAt": "2026-09-09T00:00:00Z"},
    }
    done = {**issue, "number": 5, "state": "CLOSED", "closedAt": "2026-09-12T00:00:00Z"}
    repo = base_repo(prs=[pr, {**merged, "mergedBy": ann}, closed], issues=[issue, done])
    repo["viewerPermission"] = "WRITE"

    bare = re.sub(r"#.*|\([^()]*\)", "", sw.QUERY)
    query = selected(re.findall(r"\.\.\.|\w+|[{}:]", bare.partition("{")[2]))
    since = ("--since", "2026-01-01T00:00:00Z")
    named = reported(sw, monkeypatch, capsys, only(repo, query["repository"]), *since)
    assert named == reported(sw, monkeypatch, capsys, repo, *since)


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


@pytest.mark.parametrize(
    ("for_you", "limit", "others_shown"),
    [
        pytest.param(3, 5, 2, id="room-left"),
        pytest.param(5, 5, 0, id="exactly-filled"),
        pytest.param(6, 5, 0, id="passed"),
        pytest.param(0, 0, 0, id="limit-zero"),
    ],
)
def test_events_for_you_that_fill_the_limit_leave_the_others_out(sw, for_you, limit, others_shown):
    mine = [
        ev(f"2026-09-{n:02d}T00:00:00Z", mentions=True, number=n) for n in range(1, for_you + 1)
    ]
    others = [ev(f"2026-09-{n:02d}T00:00:00Z", number=n) for n in range(11, 21)]
    reported, _, omitted = sw.select_reported([*mine, *others], set(), limit)
    assert reported == mine + others[len(others) - others_shown :]
    assert omitted == len(others) - others_shown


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
