#!/usr/bin/env python3
"""Collect every comment, review, and state change on one repo, as JSON.

One GraphQL call covers all four surfaces (issue comments, PR comments, review
verdicts, inline review threads) plus the state changes that carry no comment.
The per-PR REST loop this replaces cost two calls per open PR.

Usage:
    sweep.py [<repo>] [--since ISO8601] [--window-days N] [--prs N] [--issues N]
             [--max-events N]

<repo> is "owner/name", a bare name resolved to a sister's checkout in
~/.claude/techne.toml, or a path to a clone or to any directory inside one.
Without it, the current directory's repo is swept.
Clones nested beneath a path argument are reported, not swept.
Writes JSON to stdout; diagnostics to stderr.
"""

import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True  # the plugin cache stays as installed
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "_shared"))
import doctor_lib  # noqa: E402  # ty: ignore[import-not-found]
import techne_config as tc  # noqa: E402  # ty: ignore[import-not-found]

# Stock macOS python3 is 3.9; stop with the fix before the 3.11-only imports below.
doctor_lib.require_python((3, 11), "catchup", "/techne:setup")

from datetime import UTC, datetime, timedelta  # noqa: E402

TECHNE_TOML = tc.techne_toml()

# GitHub caps a GraphQL page at 100 nodes. These defaults cover months of
# activity on a working repo while keeping the query well under the 500k-node
# cost ceiling; raise with --prs/--issues for a backlog sweep.
DEFAULT_PRS = 50
DEFAULT_ISSUES = 50
NESTED_PAGE = 20
REQUESTS_PAGE = 20

# What GitHub answers when a query takes too long: its resource limit, or a gateway timeout.
TOO_MUCH = re.compile(r"Resource limits for this query exceeded|HTTP 50[24]|unexpected end of JSON")

# No participation and no --since means there is no anchor to work from. Two
# weeks is long enough to cover a holiday and short enough to stay readable.
FALLBACK_WINDOW_DAYS = 14

# An anchor older than this stops being a catch-up and becomes a history dump.
MAX_WINDOW_DAYS = 30

# Nested-clone scan. Depth 4 reaches a repo parked a few folders down without
# walking a monorepo; the ignore list skips the trees that hold no clone of
# ours but do hold thousands of directories. Finding this many clones stops the
# walk going deeper -- it deliberately does not truncate the result, because a
# clone left out of the report is the false all-clear the scan exists to catch.
NESTED_MAX_DEPTH = 4
NESTED_STOP_DESCENT_AFTER = 10
IGNORE_DIRS = {
    "node_modules",
    "venv",
    ".venv",
    "vendor",
    "target",
    "dist",
    "build",
    ".tox",
    "site-packages",
    "__pycache__",
}

# GitHub computes `mergeable` lazily, so the first query returns UNKNOWN and
# the answer lands a second or two later.
MERGEABLE_ATTEMPTS = 3
MERGEABLE_DELAY_S = 1.5

# A busy repo can emit thousands of events. Conversational events carry the
# signal and are kept in full; bulk state changes are collapsed to counts past
# this many, because the report renders them as one collapsed line anyway.
MAX_STATE_EVENTS = 25

# Events that represent someone saying something, as opposed to a state flip.
SIGNAL_KINDS = {"comment", "review", "inline_comment", "pr_opened", "issue_opened"}

# Total events returned. A repo the user does not participate in can produce
# hundreds of unrelated comments; anything addressed to them is kept regardless
# of this cap, and the remainder is filled newest-first.
MAX_EVENTS = 80

QUERY = """
query($owner:String!, $name:String!, $prs:Int!, $issues:Int!, $nested:Int!, $requests:Int!) {
  repository(owner:$owner, name:$name) {
    viewerPermission
    pullRequests(first:$prs, orderBy:{field:UPDATED_AT, direction:DESC}) {
      nodes {
        number title state isDraft url createdAt updatedAt mergedAt closedAt
        author { login }
        mergedBy { login }
        reviewDecision
        mergeable mergeStateStatus
        commits(last:1) { nodes { commit { statusCheckRollup { state } } } }
        reviewRequests(first:$requests) {
          nodes {
            requestedReviewer {
              __typename
              ... on User { login }
              ... on Bot { login }
              ... on Team { slug }
            }
          }
        }
        comments(last:$nested) { nodes { createdAt author { login } body } }
        reviews(last:$nested) { nodes { submittedAt state author { __typename login } body } }
        verdicts: reviews(last:$nested, states:[APPROVED, CHANGES_REQUESTED, DISMISSED]) {
          nodes { submittedAt state author { __typename login } }
        }
        reviewThreads(last:$nested) {
          nodes {
            isResolved
            comments(last:$nested) {
              nodes { createdAt author { login } body path line }
            }
          }
        }
      }
    }
    issues(first:$issues, orderBy:{field:UPDATED_AT, direction:DESC}) {
      nodes {
        number title state url createdAt updatedAt closedAt
        author { login }
        assignees(first:10) { nodes { login } }
        comments(last:$nested) { nodes { createdAt author { login } body } }
      }
    }
  }
}
"""


def run(cmd, **kw):
    """Run a command, returning stdout. Raises SystemExit with a usable message."""
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, **kw)
    except FileNotFoundError:
        if cmd[0] == "gh":
            message = doctor_lib.missing_message([("gh", "gh")], "/techne:setup")
            head, _, setup = message.rpartition("\n")
            sys.exit(
                f"catchup: {head}\n  After installing, the user signs in with "
                f"`!gh auth login --hostname github.com`.\n{setup}"
            )
        sys.exit(f"catchup: {cmd[0]} not found on PATH. Run /techne:setup to check it.")
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout).strip()
        sys.exit(f"catchup: `{' '.join(cmd)}` failed: {err}")
    return proc.stdout.strip()


def named_checkout(name):
    """Where a bare NAME is: the [[sisters]] entry by that name (its `path`, else
    workspace_root/NAME, from techne_config), else workspace_root/NAME, else NAME beside the
    current folder when techne.toml has no workspace_root or cannot be read. Only that entry is
    read, so a malformed entry elsewhere changes nothing; when it is the one malformed, catchup
    stops and says why rather than guess a folder that may hold another clone."""
    root = Path.cwd().parent
    try:
        cfg = tc.load(TECHNE_TOML)
    except tc.ConfigError as exc:
        print(f"catchup: {exc}; looking for repos beside the current folder", file=sys.stderr)
        return root / name
    if cfg is None:
        return root / name
    try:
        sister = tc.entry_named(cfg, name, TECHNE_TOML)
    except tc.ConfigError as exc:
        sys.exit(f"catchup: {exc}. Fix that entry in {TECHNE_TOML}, or pass owner/name.")
    own = tc.own_path(sister) if sister else None
    if own is not None:  # the sister's own path needs nothing else from techne.toml
        return own
    try:
        root = tc.workspace_root(cfg) or root
    except tc.ConfigError as exc:
        print(f"catchup: {exc}; looking for repos beside the current folder", file=sys.stderr)
    return root / name


def git_root(path):
    """Toplevel of the clone containing `path`, or None if there is none.

    Asks git rather than testing `path/.git`, because only the toplevel holds
    that entry: a caller who points at a subdirectory -- the assignment folder
    rather than the repo root -- would otherwise fail to resolve at all.
    """
    try:
        proc = subprocess.run(
            ["git", "-C", str(path), "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
        )
    except FileNotFoundError:
        return None
    return Path(proc.stdout.strip()) if proc.returncode == 0 else None


def nested_clones(root, start):
    """Clones checked out beneath `start` that are not `root` itself.

    A repo living inside another repo's working tree is invisible to git -C,
    which answers for the outer clone. Sweeping the outer repo then reports
    "nothing to catch up on" while the team's actual threads sit one directory
    down -- a false all-clear, which is the one wrong answer a catch-up cannot
    recover from. Surface them so the caller sweeps each.
    """
    found, start = [], Path(start)
    for dirpath, dirnames, _ in os.walk(start):
        here = Path(dirpath)
        if ".git" in dirnames and here != root:
            found.append(here)
            dirnames[:] = []  # a clone's own subtree holds no sibling clone
            continue
        too_deep = len(here.relative_to(start).parts) >= NESTED_MAX_DEPTH
        if too_deep or len(found) >= NESTED_STOP_DESCENT_AFTER:
            dirnames[:] = []
            continue
        dirnames[:] = [d for d in dirnames if d not in IGNORE_DIRS and not d.startswith(".")]
    return found


def resolve_repo(name):
    """Resolve an argument to (owner/name, clone root or None).

    Accepts owner/name, a bare name under workspace_root, a path to a clone or
    to any directory inside one, or nothing (cwd). A name that resolves to no
    clone stops with a message; it never falls back to the cwd's repo. Uses `gh repo view` in the
    clone rather than parsing the remote URL: remotes come in SSH and HTTPS
    forms with an optional .git suffix, and a parse that leaves the suffix
    attached yields owner/repo.git, which 404s on every later call.
    """
    candidates = []
    if name:
        path = Path(name).expanduser()
        if path.exists():
            candidates.append(path)
        elif "/" in name:
            return name, None  # owner/name, not a path on this machine
        else:
            candidates.append(named_checkout(name))
    else:
        candidates.append(Path.cwd())
    for path in candidates:
        root = git_root(path)
        if root:
            slug = run(
                ["gh", "repo", "view", "--json", "nameWithOwner", "-q", ".nameWithOwner"], cwd=root
            )
            return slug, root
    hint = f" (looked in {candidates[0]})" if name else ""
    sys.exit(
        f"catchup: cannot resolve repo {name!r}{hint}. "
        "Pass owner/name explicitly, or run with no argument from inside the clone."
    )


def _accepted_again(reason):
    """When a used-up rate limit resets, as a sentence, or "" when GitHub does not say.

    Read from a refused answer's own headers: `gh api rate_limit` can show thousands of points
    left meanwhile. A secondary limit says how long to wait, and asking again prolongs it.
    """
    if "secondary" in reason:
        return ""
    probe = ["gh", "api", "-i", "graphql", "-f", "query={viewer{login}}"]
    answer = subprocess.run(probe, capture_output=True, text=True).stdout
    reset = re.search(r"(?im)^x-ratelimit-reset: *(\d+)", answer)
    if not reset:
        return ""
    return (
        datetime.fromtimestamp(int(reset[1]))
        .astimezone()
        .strftime(" GitHub accepts queries again at %H:%M %Z.")
    )


def graphql(owner, name, prs, issues, nested):
    given = {"owner": owner, "name": name, "prs": prs, "issues": issues}
    given |= {"nested": nested, "requests": REQUESTS_PAGE}
    fields = [arg for k, v in given.items() for arg in ("-F", f"{k}={v}")]
    try:
        out = run(["gh", "api", "graphql", "-f", f"query={QUERY}", *fields])
    except SystemExit as exc:
        _, failed, reason = str(exc).rpartition(" failed: ")
        if not failed:
            raise
        again = _accepted_again(reason) if "rate limit" in reason else ""
        sys.exit(f"catchup: GitHub refused the query: {reason}{again}")  # without its 60 lines
    payload = json.loads(out)
    if payload.get("errors"):
        sys.exit(
            "catchup: GraphQL error: " + "; ".join(e.get("message", "?") for e in payload["errors"])
        )
    repo = (payload.get("data") or {}).get("repository")
    if repo is None:
        sys.exit(f"catchup: repository {owner}/{name} not found or not visible to this token")
    return repo


def scan(owner, name, prs, issues):
    """The repo, the page sizes it was read with, and why they are smaller than asked, if so.

    A query GitHub finds too heavy is asked once more with smaller pages. Any other failure, and
    a second one, stops the sweep with its reason. So does a rate limit, which smaller pages do
    not lift.
    """
    pages = {"prs": prs, "issues": issues, "nested": NESTED_PAGE}
    try:
        return graphql(owner, name, **pages), pages, None
    except SystemExit as exc:
        refused = TOO_MUCH.search(str(exc))
        if not refused:
            raise
    pages = {page: max(1, size // 2) for page, size in pages.items()}
    return graphql(owner, name, **pages), pages, refused[0]


def first_line(body, limit=200):
    text = (body or "").strip()
    if not text:
        return ""
    line = text.splitlines()[0].strip()
    return line[:limit] + ("…" if len(line) > limit else "")


def collect(repo, me):
    """Flatten the GraphQL payload into a timestamped event list."""
    events = []

    def add(ts, kind, item, actor, body="", **extra):
        if not ts:
            return
        events.append(
            {
                "ts": ts,
                "kind": kind,
                "actor": actor or "ghost",
                "number": item["number"],
                "title": item["title"],
                "url": item["url"],
                "state": item.get("state"),
                "is_self": (actor == me),
                "mentions_me": f"@{me}" in (body or ""),
                "body": first_line(body),
                **extra,
            }
        )

    for pr in repo["pullRequests"]["nodes"]:
        author = (pr.get("author") or {}).get("login")
        add(pr["createdAt"], "pr_opened", pr, author, pr["title"], item_type="pr")
        if pr.get("mergedAt"):
            add(
                pr["mergedAt"],
                "pr_merged",
                pr,
                (pr.get("mergedBy") or {}).get("login"),
                item_type="pr",
            )
        elif pr.get("closedAt"):
            # Closer is not exposed here; do not attribute it to the author.
            add(pr["closedAt"], "pr_closed", pr, None, item_type="pr")
        for c in pr["comments"]["nodes"]:
            add(
                c["createdAt"],
                "comment",
                pr,
                (c.get("author") or {}).get("login"),
                c.get("body"),
                item_type="pr",
            )
        for r in pr["reviews"]["nodes"]:
            add(
                r.get("submittedAt"),
                "review",
                pr,
                (r.get("author") or {}).get("login"),
                r.get("body"),
                item_type="pr",
                review_state=r.get("state"),
            )
        for thread in pr["reviewThreads"]["nodes"]:
            for c in thread["comments"]["nodes"]:
                add(
                    c["createdAt"],
                    "inline_comment",
                    pr,
                    (c.get("author") or {}).get("login"),
                    c.get("body"),
                    item_type="pr",
                    path=c.get("path"),
                    line=c.get("line"),
                    resolved=thread.get("isResolved"),
                )

    for issue in repo["issues"]["nodes"]:
        author = (issue.get("author") or {}).get("login")
        assignees = [a["login"] for a in issue["assignees"]["nodes"]]
        add(
            issue["createdAt"],
            "issue_opened",
            issue,
            author,
            issue["title"],
            item_type="issue",
            assignees=assignees,
        )
        if issue.get("closedAt"):
            # Usually an auto-close from someone else's merge. Attributing it to
            # the author would advance the anchor past their unread comments.
            add(
                issue["closedAt"],
                "issue_closed",
                issue,
                None,
                item_type="issue",
                assignees=assignees,
            )
        for c in issue["comments"]["nodes"]:
            add(
                c["createdAt"],
                "comment",
                issue,
                (c.get("author") or {}).get("login"),
                c.get("body"),
                item_type="issue",
                assignees=assignees,
            )

    events.sort(key=lambda e: e["ts"])
    return events


def _checks_state(pr):
    """SUCCESS/FAILURE/PENDING/None for the head commit's combined checks."""
    nodes = (pr.get("commits") or {}).get("nodes") or []
    if not nodes:
        return None
    rollup = (nodes[0].get("commit") or {}).get("statusCheckRollup")
    return rollup.get("state") if rollup else None


def _settle_mergeable(slug, pr_nodes):
    """Re-poll open PRs whose mergeability GitHub has not computed yet.

    `mergeable` is UNKNOWN until GitHub builds a test merge commit, and it only
    starts building when something asks. The first query therefore returns
    UNKNOWN on exactly the PRs a catch-up most needs to judge -- including one
    that has silently started conflicting -- and settles moments later. Doing
    it here keeps "read the JSON, do not re-fetch" true for the caller.

    Returns the numbers still unresolved, so an unsettled value is reported as
    unknown rather than read as clean.
    """
    pending = [p for p in pr_nodes if p.get("state") == "OPEN" and p.get("mergeable") == "UNKNOWN"]
    for _ in range(MERGEABLE_ATTEMPTS):
        if not pending:
            break
        time.sleep(MERGEABLE_DELAY_S)
        still = []
        for pr in pending:
            try:
                fresh = json.loads(
                    run(
                        [
                            "gh",
                            "pr",
                            "view",
                            str(pr["number"]),
                            "--repo",
                            slug,
                            "--json",
                            "mergeable,mergeStateStatus",
                        ]
                    )
                )
            except SystemExit:
                still.append(pr)  # transient failure must not kill the sweep
                continue
            pr["mergeable"] = fresh.get("mergeable")
            pr["mergeStateStatus"] = fresh.get("mergeStateStatus")
            if pr["mergeable"] == "UNKNOWN":
                still.append(pr)
        pending = still
    return [p["number"] for p in pending]


def _viewer_reviews(pr_nodes, me):
    """How many reviews the user has authored here, across the scanned PRs."""
    return sum(
        1
        for pr in pr_nodes
        for r in pr["reviews"]["nodes"]
        if (r.get("author") or {}).get("login") == me
    )


def _review_request(pr, me):
    """Who a review was explicitly asked of: the user, a team, or nobody.

    Being asked is the signal, and it is forward-looking -- a first review on a
    repo is still a review that was requested. Team requests are reported by
    slug rather than resolved, because membership needs a separate org call the
    token may not carry; a team ask is surfaced for the user to judge.
    """
    direct, teams = False, []
    for node in pr.get("reviewRequests", {}).get("nodes", []):
        r = node.get("requestedReviewer") or {}
        if r.get("__typename") == "User" and r.get("login") == me:
            direct = True
        elif r.get("__typename") == "Team":
            teams.append(r.get("slug"))
    return {
        "review_requested_from_me": direct,
        "review_requested_from_teams": teams,
    }


def _reviewers(pr):
    """What each reviewer last said, oldest first: facts to read, not a verdict on the PR.

    `reviewDecision` can be null or REVIEW_REQUIRED while someone asks for changes, and GitHub's
    own `latestReviews` drops a reviewer who was asked again, so this reads the raw reviews.

    A comment does not replace an approval or a request for changes; `commented_since` has the
    time of the latest one after it, in a review or in the conversation. The author's replies to
    inline comments arrive as reviews and are left out, as is the viewer's own pending review.
    Deleted accounts all have a null author, so each of their reviews is an entry of its own
    rather than one answering for another.
    """
    author = (pr.get("author") or {}).get("login")
    asked = {(n.get("requestedReviewer") or {}).get("login") for n in pr["reviewRequests"]["nodes"]}
    comments = [r for r in pr["reviews"]["nodes"] if r["state"] == "COMMENTED"]
    ordered = sorted(pr["verdicts"]["nodes"] + comments, key=lambda r: r["submittedAt"])
    latest = {}
    for n, review in enumerate(ordered):
        who = review.get("author") or {}
        login = who.get("login")
        if login and login == author:
            continue
        before = latest.get(login)
        if review["state"] == "COMMENTED" and before and before["state"] != "COMMENTED":
            before["commented_since"] = review["submittedAt"]
            continue
        latest[login or n] = {
            "who": login or "ghost",
            "bot": who.get("__typename") == "Bot",
            "state": review["state"],
            "when": review["submittedAt"],
            "commented_since": None,
            "re_requested": bool(login) and login in asked,
        }
    for comment in pr["comments"]["nodes"]:
        entry = latest.get((comment.get("author") or {}).get("login"))
        if entry and comment["createdAt"] > (entry["commented_since"] or entry["when"]):
            entry["commented_since"] = comment["createdAt"]
    return sorted(latest.values(), key=lambda r: r["when"])


def _cut_off(repo, nested):
    """Every scanned item, of any kind and state, with a list whose page came back full: an
    older entry of it may be missing from everything the sweep reports."""
    sizes = {
        "comments": nested,
        "reviews": nested,
        "verdicts": nested,
        "reviewThreads": nested,
        "reviewRequests": REQUESTS_PAGE,
    }

    def full(node):
        lists = [k for k, size in sizes.items() if k in node and len(node[k]["nodes"]) >= size]
        threads = node.get("reviewThreads", {}).get("nodes", [])
        long = any(len(t["comments"]["nodes"]) >= nested for t in threads)
        return [*lists, "reviewThreads"] if long and "reviewThreads" not in lists else lists

    items = [("pr", n) for n in repo["pullRequests"]["nodes"]]
    items += [("issue", n) for n in repo["issues"]["nodes"]]
    return [
        {"item_type": kind, **{k: n[k] for k in ("number", "state", "title", "url")}, "lists": cut}
        for kind, n in items
        if (cut := full(n))
    ]


def _tally_states(nodes):
    """Count nodes by state, so a scan total is never read as an open count."""
    tally = {}
    for n in nodes:
        tally[n["state"]] = tally.get(n["state"], 0) + 1
    return tally


def find_anchor(events, repo_slug, me):
    """Latest moment the user participated: comment, review, or commit.

    Returns (anchor, source, participation) -- the third being the last time
    the user actually read or wrote something here, which a later commit can
    overtake. The caller needs both, because pushing is not reading.
    """
    # Only deliberate actions anchor the window. A state change on an item the
    # user authored is not participation, and counting it silently drops every
    # comment made before it.
    ACTIONS = {"comment", "review", "inline_comment", "pr_opened", "issue_opened", "pr_merged"}
    # Label the anchor by the action that actually set it. Reporting an issue you
    # opened as "your latest comment/review" overstates the sweep: it implies you
    # read the thread, when you may only have filed it and walked away.
    LABELS = {
        "comment": "your latest comment",
        "review": "your latest review",
        "inline_comment": "your latest review comment",
        "pr_opened": "the PR you opened",
        "issue_opened": "the issue you opened",
        "pr_merged": "your latest merge",
    }
    mine = [e for e in events if e["is_self"] and e["kind"] in ACTIONS]
    latest = max(mine, key=lambda e: e["ts"]) if mine else None
    source = LABELS.get(latest["kind"], "your latest activity") if latest else None
    anchor = latest["ts"] if latest else None

    # `gh api --jq` prints a bare string, not JSON, so take it verbatim rather
    # than parsing it.
    commit_ts = run(
        [
            "gh",
            "api",
            f"repos/{repo_slug}/commits",
            "--jq",
            f'[.[] | select(.author.login == "{me}") | .commit.author.date] | max',
        ]
    ).strip('"')
    participation = anchor
    if commit_ts and commit_ts != "null":
        if anchor is None or commit_ts > anchor:
            anchor, source = commit_ts, "your latest commit"
    return anchor, source, participation


def addressed_to(event, my_items):
    """Aimed at the user: a mention, or activity on an item they opened."""
    return event["mentions_me"] or event["number"] in my_items


def retain_pre_anchor(events, new_events, participation, anchor, my_items, capped):
    """Pull back events the anchor skipped over but the user never read.

    A commit can push the anchor past comments made before it: pushing is not
    reading. Anything aimed at the user in that gap is retained rather than
    dropped silently, and marked so the caller can say why it is there.

    Skipped when the window is capped, where the gap is already wide and
    `window_capped` has already said the picture is partial.
    """
    if not (participation and participation < anchor and not capped):
        return new_events, []
    pre_anchor = [
        e
        for e in events
        if participation < e["ts"] <= anchor and not e["is_self"] and addressed_to(e, my_items)
    ]
    for event in pre_anchor:
        event["before_anchor"] = True
    return sorted(new_events + pre_anchor, key=lambda e: e["ts"]), pre_anchor


def select_reported(new_events, my_items, max_events):
    """Choose what survives the event budget. Returns (reported, collapsed, omitted).

    Two separate squeezes, in order. Bulk state flips collapse to a per-kind
    tally first, so a merge storm cannot flood the context. Then, if the result
    is still over budget, anything aimed at the user is kept whole and only the
    rest competes on recency -- a busy upstream repo must not be able to bury
    the one comment that was addressed to them.
    """
    signal = [e for e in new_events if e["kind"] in SIGNAL_KINDS]
    state = [e for e in new_events if e["kind"] not in SIGNAL_KINDS]
    state_collapsed = None
    if len(state) > MAX_STATE_EVENTS:
        by_kind = {}
        for e in state:
            by_kind.setdefault(e["kind"], []).append(e["number"])
        state_collapsed = {
            k: {"count": len(v), "numbers": sorted(set(v))} for k, v in by_kind.items()
        }
        state = state[-MAX_STATE_EVENTS:]
    candidates = sorted(signal + state, key=lambda e: e["ts"])

    if len(candidates) > max_events:
        keep = [e for e in candidates if addressed_to(e, my_items)]
        rest = [e for e in candidates if not addressed_to(e, my_items)]
        budget = max(0, max_events - len(keep))  # may be 0, and rest[-0:] is all of rest
        reported = sorted(keep + rest[len(rest) - budget :], key=lambda e: e["ts"])
    else:
        reported = candidates
    return reported, state_collapsed, len(candidates) - len(reported)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("repo", nargs="?", help="owner/name, a bare repo name, or a path")
    ap.add_argument("--since", help="ISO8601 override for the anchor")
    ap.add_argument("--window-days", type=int, default=MAX_WINDOW_DAYS)
    ap.add_argument("--prs", type=int, default=DEFAULT_PRS)
    ap.add_argument("--issues", type=int, default=DEFAULT_ISSUES)
    ap.add_argument(
        "--max-events",
        type=int,
        default=MAX_EVENTS,
        help="cap on returned events; the cap never drops one addressed to you",
    )
    args = ap.parse_args()

    slug, clone_root = resolve_repo(args.repo)
    owner, name = slug.split("/", 1)
    # Only meaningful when the caller pointed at a directory; an owner/name
    # argument resolves no clone, so there is nothing beneath it to scan.
    nested = (
        [str(c) for c in nested_clones(clone_root, Path(args.repo).expanduser())]
        if clone_root and args.repo and Path(args.repo).expanduser().exists()
        else []
    )
    me = run(["gh", "api", "user", "--jq", ".login"])

    repo, pages, refused = scan(owner, name, args.prs, args.issues)
    events = collect(repo, me)

    # Items the user opened: activity on these is relevant even without a mention.
    my_items = {
        e["number"] for e in events if e["is_self"] and e["kind"] in ("pr_opened", "issue_opened")
    }

    now = datetime.now(UTC)
    floor = (now - timedelta(days=args.window_days)).strftime("%Y-%m-%dT%H:%M:%SZ")

    if args.since:
        anchor, source, capped, participation = args.since, "--since override", False, None
    else:
        anchor, source, participation = find_anchor(events, slug, me)
        capped = False
        if anchor is None:
            anchor = (now - timedelta(days=FALLBACK_WINDOW_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
            source = f"no participation found; last {FALLBACK_WINDOW_DAYS} days"
        elif anchor < floor:
            anchor, source, capped = floor, f"{source} (capped)", True

    # ISO8601 Z strings from the GitHub API are fixed-width UTC, so lexical
    # comparison is chronological. Do not mix in a differently formatted stamp.
    new_events = [e for e in events if e["ts"] > anchor]

    new_events, pre_anchor = retain_pre_anchor(
        events, new_events, participation, anchor, my_items, capped
    )
    reported, state_collapsed, omitted = select_reported(new_events, my_items, args.max_events)

    pr_nodes = repo["pullRequests"]["nodes"]
    mergeable_unresolved = _settle_mergeable(slug, pr_nodes)
    truncated = len(pr_nodes) >= pages["prs"] or len(repo["issues"]["nodes"]) >= pages["issues"]

    json.dump(
        {
            "repo": slug,
            "me": me,
            "anchor": anchor,
            "anchor_source": source,
            "window_capped": capped,
            "truncated": truncated,
            "cut_off": _cut_off(repo, pages["nested"]),
            "scan_reduced": {"because": refused, "pages": pages} if refused else None,
            "nested_clones": nested,
            "mergeable_unresolved": mergeable_unresolved,
            "counts": {
                "new_events": len(new_events),
                "reported": len(reported),
                "pre_anchor_retained": len(pre_anchor),
                "scanned_prs": len(pr_nodes),
                "scanned_prs_by_state": _tally_states(pr_nodes),
                "scanned_issues": len(repo["issues"]["nodes"]),
                "scanned_issues_by_state": _tally_states(repo["issues"]["nodes"]),
                "pr_cap": pages["prs"],
                "issue_cap": pages["issues"],
                "viewer_reviews_in_scan": _viewer_reviews(pr_nodes, me),
                "viewer_permission": repo.get("viewerPermission"),
            },
            "state_changes_collapsed": state_collapsed,
            "events_omitted": omitted,
            "open_prs": [
                {
                    "number": p["number"],
                    "title": p["title"],
                    "author": (p.get("author") or {}).get("login"),
                    "isDraft": p["isDraft"],
                    "reviewDecision": p.get("reviewDecision"),
                    "mergeable": p.get("mergeable"),
                    "mergeStateStatus": p.get("mergeStateStatus"),
                    "checks": _checks_state(p),
                    **_review_request(p, me),
                    "reviewers": _reviewers(p),
                    "unresolved_threads": sum(
                        1 for t in p["reviewThreads"]["nodes"] if not t.get("isResolved")
                    ),
                    "updatedAt": p["updatedAt"],
                    "url": p["url"],
                }
                for p in pr_nodes
                if p["state"] == "OPEN"
            ],
            "open_issues": [
                {
                    "number": i["number"],
                    "title": i["title"],
                    "author": (i.get("author") or {}).get("login"),
                    "assignees": [a["login"] for a in i["assignees"]["nodes"]],
                    "comments": len(i["comments"]["nodes"]),
                    "last_commenter": (
                        ((i["comments"]["nodes"][-1].get("author") or {}).get("login"))
                        if i["comments"]["nodes"]
                        else None
                    ),
                    "createdAt": i["createdAt"],
                    "updatedAt": i["updatedAt"],
                    "url": i["url"],
                }
                for i in repo["issues"]["nodes"]
                if i["state"] == "OPEN"
            ],
            "events": reported,
        },
        sys.stdout,
        indent=2,
    )
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()
