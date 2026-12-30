#!/usr/bin/env python3
"""The techne board: one GitHub Projects board for every repo an owner has, by Status.

  show                     the board grouped by Status: Idea, Issue, In PR, Merged, Live
  sync [--days N]          add open issues, open PRs and recently merged PRs of recently
                           pushed repos, and move items whose state changed (never off Live);
                           looks back N days, or to the last good sync when that is longer ago
  idea TITLE [--body B]    add a draft item with Status Idea
  live URL                 set an issue or PR to Live (after a deploy)
  init --title T [--owner O]
                           create the board if missing, set its Status options, and print
                           the [board] table for ~/.claude/techne.toml

Every command but init needs a [board] table (owner, number) in ~/.claude/techne.toml.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path

sys.dont_write_bytecode = True  # the plugin cache stays as installed
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "_shared"))
import doctor_lib  # noqa: E402  # ty: ignore[import-not-found]
import project_board as pb  # noqa: E402  # ty: ignore[import-not-found]
import techne_config as tc  # noqa: E402  # ty: ignore[import-not-found]

doctor_lib.require_python((3, 11), "board", "/techne:setup")


# gh cuts a listing off at --limit, and GitHub's search at 1,000 results, without a word: a
# listing that reached its limit is refused.
SEARCH_LIMIT = 1000
LIST_LIMIT = 50_000  # the most items a project holds
LIST_TIMEOUT = 60.0
RUN_SECONDS = 120.0
# GitHub allows 80 content-creating requests a minute and 500 an hour: four runs an hour stay
# under both, and what is left waits for the next run.
WRITES_PER_RUN = 80
SAME_FAILURES = 5  # GitHub does not list its refusals: this many of one in a row end the writing
MOST_DAYS = 60  # how far a sync looks back to its last good run
QUIET = dt.timedelta(hours=1)  # how long a lost connection is no failure
LONG_SECONDS = 1200.0  # a sync, or a read of the whole board: 500 pages when it is full
BOARD_PAGE = f"""
query($project: ID!, $after: String) {{
  node(id: $project) {{
    ... on ProjectV2 {{
      items(first: 100, after: $after) {{
        totalCount
        pageInfo {{ hasNextPage endCursor }}
        nodes {{
          id
          content {{
            __typename
            ... on Issue {{ url number title repository {{ nameWithOwner }} }}
            ... on PullRequest {{ url number title repository {{ nameWithOwner }} }}
            ... on DraftIssue {{ title }}
          }}
          {pb.STATUS_VALUE}
        }}
      }}
    }}
  }}
}}
"""
OTHER = "No status"
COLORS = {"Idea": "GRAY", "Issue": "BLUE", "In PR": "YELLOW", "Merged": "PURPLE", "Live": "GREEN"}
DESCRIPTIONS = {
    "Idea": "Not filed yet",
    "Issue": "Filed as an issue",
    "In PR": "A pull request is open",
    "Merged": "Merged or closed",
    "Live": "Deployed",
}
DEFAULT_OPTIONS = {"Todo", "In Progress", "Done"}  # a new project's Status options
UPDATE_STATUS = """
mutation($field: ID!, $options: [ProjectV2SingleSelectFieldOptionInput!]) {
  updateProjectV2Field(input: {fieldId: $field, singleSelectOptions: $options}) {
    projectV2Field { ... on ProjectV2SingleSelectField { options { id name } } }
  }
}
"""
WORKFLOWS = """\
Built-in workflows: GitHub's API cannot set them, so set two by hand. Open the board, then
the menu (...) at the top right, then Workflows. For each of these two, click it, click Edit,
set Status to Merged, then click Save and turn on workflow:
  - Item closed
  - Pull request merged"""


@dataclass(frozen=True)
class Found:
    """An issue or PR a repo listed, and the Status it should have. One with ADD false is moved
    when it is on the board and never added to it."""

    id: str
    url: str
    status: str
    add: bool


def board_items(board: pb.Board, budget: pb.Budget) -> list[dict]:
    """Every item on the board but the archived ones: {id, status, content}. One API point per
    100 items; `gh project item-list` spends 101, for the values of every field."""
    project = pb.board_ids(board, budget, refresh=True).project_id
    items: list[dict] = []
    after: list[str] = []
    while True:
        data = pb.graphql(BOARD_PAGE, [f"project={project}", *after], budget, LIST_TIMEOUT)
        page = (data.get("node") or {}).get("items") or {}
        for node in page.get("nodes") or []:
            content = dict(node.get("content") or {})
            content["type"] = content.pop("__typename", None)
            content["repository"] = (content.get("repository") or {}).get("nameWithOwner")
            status = (node.get("fieldValueByName") or {}).get("name")
            items.append({"id": node.get("id"), "status": status, "content": content})
        info = page.get("pageInfo") or {}
        if not info.get("hasNextPage"):
            break
        after = [f"after={info['endCursor']}"]
    total = page.get("totalCount")
    if not isinstance(total, int) or total > len(items):
        raise pb.BoardError(
            f"the board has {total} items and GitHub listed {len(items)}; run it again"
        )
    return items


def label(item: dict, owner: str) -> str:
    content = item.get("content") or {}
    if content.get("type") in ("Issue", "PullRequest"):
        repo = str(content.get("repository") or "")
        if repo.lower().startswith(owner.lower() + "/"):
            repo = repo.split("/", 1)[1]
        return f"{repo}#{content.get('number')} {content.get('title') or ''}".rstrip()
    return str(content.get("title") or item.get("title") or "(untitled)")


def render(items: list[dict], owner: str) -> str:
    groups: dict[str, list[str]] = {s: [] for s in (*pb.STATUSES, OTHER)}
    for item in items:
        status = item.get("status")
        key = status if isinstance(status, str) and status in pb.STATUSES else OTHER
        groups[key].append(label(item, owner))
    lines: list[str] = []
    for status, entries in groups.items():
        if status == OTHER and not entries:
            continue
        lines.append(f"{status} ({len(entries)})")
        lines += [f"  {e}" for e in sorted(entries, key=str.lower)]
    return "\n".join(lines)


def plan_sync(
    on_board: dict[str, pb.Item], found: list[Found], open_ids: set[str]
) -> tuple[list[tuple[Found, str | None]], dict[str, int]]:
    """Which of FOUND to add or move, given the ones ON_BOARD ({node id: item}).

    Returns ([(found, item id or None to add)], counts). A Live or archived item never moves.
    A row whose issue or PR was merged, closed or reopened since it was listed is passed over:
    another row holds it under its new state, now or at the next sync. Only a PR closed without
    a merge is in no listing: its card stays In PR."""
    counts = {"add": 0, "move": 0, "unchanged": 0, "live": 0, "archived": 0}
    actions: list[tuple[Found, str | None]] = []
    seen: set[str] = set()
    for row in found:
        if row.id in seen or (row.status != "Merged") != (row.id in open_ids):
            continue
        seen.add(row.id)
        item = on_board.get(row.id)
        if item is None:
            if row.add:
                counts["add"] += 1
                actions.append((row, None))
        elif item.archived:
            counts["archived"] += 1
        elif item.status == "Live":
            counts["live"] += 1
        elif item.status == row.status:
            counts["unchanged"] += 1
        else:
            counts["move"] += 1
            actions.append((row, item.id))
    return actions, counts


def gh_rows(args: list[str], limit: int, budget: pb.Budget) -> list[dict]:
    """The rows a gh list command prints, refused when the list was cut off at LIMIT."""
    out = pb.gh([*args, "--limit", str(limit)], budget, cap=LIST_TIMEOUT)
    rows = json.loads(out or "[]")
    if len(rows) >= limit:
        raise pb.BoardError(
            f"`gh {' '.join(args[:2])}` stopped at {limit} rows, so some may be missing"
        )
    return rows


def days(text: str) -> int:
    """The --days of a sync; a much larger number reaches back before the first date there is."""
    if not 0 <= int(text) <= 3650:
        raise argparse.ArgumentTypeError(f"{text} is not between 0 and 3650")
    return int(text)


def last_sync_file(board: pb.Board) -> Path:
    base = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(base) / "techne" / f"board-{board.owner.lower()}-{board.number}-last-sync"


def last_sync(board: pb.Board) -> dt.datetime | None:
    """When the last good sync was, or None: none yet, or not a time with a zone."""
    try:
        last = dt.datetime.fromisoformat(last_sync_file(board).read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None
    return last if last.tzinfo else None


def look_back(board: pb.Board, days: int, now: dt.datetime) -> tuple[dt.datetime, str | None]:
    """The time a sync looks back to, and what to say about it: DAYS ago, or the last sync that
    finished when that is longer ago, so changes made while syncs failed are caught up. It goes
    back at most MOST_DAYS, or DAYS when that is more."""
    asked = now - dt.timedelta(days=days)
    most = min(asked, now - dt.timedelta(days=MOST_DAYS))
    back = f"looked back {(now - most).days} days"
    last = last_sync(board)
    if last is None:
        return most, f"no earlier good sync on record: {back}"
    if last < most:
        return most, f"the last good sync was {(now - last).days} days ago: {back}"
    return min(asked, last), None


def synced_lately(board: pb.Board) -> bool:
    """Whether a sync finished within QUIET. The next one looks back past a lost connection, so
    until then it is no failure."""
    last = last_sync(board)
    return last is not None and dt.timedelta(0) <= dt.datetime.now(dt.UTC) - last <= QUIET


def record_sync(board: pb.Board, now: dt.datetime) -> None:
    path = last_sync_file(board)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(now.isoformat(), encoding="utf-8")
    os.replace(tmp, path)


def recent_repos(owner: str, cutoff: dt.datetime, budget: pb.Budget) -> list[tuple[str, bool]]:
    """(name, whether it has issues) for each repo pushed to since CUTOFF."""
    args = ["repo", "list", owner, "--no-archived", "--json", "name,pushedAt,hasIssuesEnabled"]
    repos = []
    for repo in gh_rows(args, SEARCH_LIMIT, budget):  # --no-archived makes it a search
        pushed = repo.get("pushedAt")
        if not isinstance(pushed, str) or not pushed:
            continue
        when = dt.datetime.fromisoformat(pushed.replace("Z", "+00:00"))
        if when >= cutoff:
            repos.append((str(repo["name"]), bool(repo["hasIssuesEnabled"])))
    return sorted(repos)


def repo_found(slug: str, issues: bool, since: str, budget: pb.Budget) -> list[Found]:
    """One repo's open issues and PRs, PRs merged since SINCE, and issues closed since SINCE
    (moved to Merged only when already on the board). gh refuses to list the issues of a repo
    that has them turned off, so with ISSUES false only the PRs are read."""
    merged, closed = f"merged:>={since}", f"closed:>={since}"
    queries = [
        (["issue", "list", "--state", "open"], LIST_LIMIT, "Issue", True),
        (["pr", "list", "--state", "open"], LIST_LIMIT, "In PR", True),
        (["pr", "list", "--state", "merged", "--search", merged], SEARCH_LIMIT, "Merged", True),
        (["issue", "list", "--state", "closed", "--search", closed], SEARCH_LIMIT, "Merged", False),
    ]
    found = []
    for args, limit, status, add in queries:
        if args[0] == "issue" and not issues:
            continue
        rows = gh_rows([*args, "-R", slug, "--json", "id,url"], limit, budget)
        found += [Found(str(r["id"]), str(r["url"]), status, add) for r in rows]
    return found


def cmd_show(board: pb.Board, _args: argparse.Namespace) -> int:
    print(render(board_items(board, pb.Budget(LONG_SECONDS)), board.owner))
    return 0


def write_all(
    board: pb.Board, ids: pb.BoardIds, actions: list[tuple[Found, str | None]], budget: pb.Budget
) -> tuple[dict[str, int], list[tuple[str, pb.BoardError]], int]:
    """Do ACTIONS, moves before adds. Returns (how many of each were done, each URL that failed
    with its error, how many were left for the next run)."""
    done = {"add": 0, "move": 0}
    failures: list[tuple[str, pb.BoardError]] = []
    writes = tried = same = 0
    before = ""
    for row, item_id in sorted(actions, key=lambda action: action[1] is None):
        writes += 2 if item_id is None else 1  # an add is filed, then given its Status
        if writes > WRITES_PER_RUN:
            break
        tried += 1
        try:
            item = pb.add_node(ids, row.id, budget) if item_id is None else item_id
            pb.set_status(board, item, row.status, budget, ids)
        except pb.BoardError as exc:
            failures.append((row.url, exc))
            same = same + 1 if str(exc) == before else 1
            before = str(exc)
            # GitHub may ban a client that goes on.
            if isinstance(exc, pb.RateLimited) or same == SAME_FAILURES:
                break
        else:
            done["add" if item_id is None else "move"] += 1
            same = 0
    return done, failures, len(actions) - tried


def cmd_sync(board: pb.Board, args: argparse.Namespace) -> int:
    budget = pb.Budget(LONG_SECONDS)
    now = dt.datetime.now(dt.UTC)
    start, note = look_back(board, args.days, now)
    since = start.date().isoformat()
    repos = recent_repos(board.owner, start, budget)
    found: list[Found] = []
    refused: list[str] = []
    lost: dict[str, tuple[bool, pb.Unreachable]] = {}

    def read(name: str, issues: bool) -> None:
        try:
            found.extend(repo_found(f"{board.owner}/{name}", issues, since, budget))
            lost.pop(name, None)
        except pb.RateLimited:
            raise
        except pb.Unreachable as exc:
            lost[name] = (issues, exc)
        except (pb.BoardError, ValueError, KeyError) as exc:
            lost.pop(name, None)
            refused.append(f"{name}: {exc}")

    try:
        for name, issues in repos:
            if budget.left() > LONG_SECONDS / 4:  # looking up and writing need the rest
                read(name, issues)
            else:
                lost[name] = (issues, pb.Unreachable("not read: other repos took the time"))
        for name, (issues, _) in list(lost.items()):  # once more: most outages last seconds
            if budget.left() < LONG_SECONDS / 2:
                break
            read(name, issues)
        # Ask about the items found, not for the whole board: its size then costs nothing, and an
        # item is absent only when GitHub says so, under a project ID read for this run.
        ids = pb.board_ids(board, budget, refresh=True)
        on_board, open_ids = pb.items_on_board(
            ids, list(dict.fromkeys(row.id for row in found)), budget, LIST_TIMEOUT
        )
    except (pb.BoardError, ValueError, KeyError) as exc:
        for line in [*refused, *(f"{name}: {why}" for name, (_, why) in lost.items())]:
            print(f"  failed {line}")
        if refused and isinstance(exc, pb.Unreachable):  # the refusal is a failure by itself
            raise pb.BoardError(str(exc)) from exc
        raise
    offline = [f"{name}: {exc}" for name, (_, exc) in lost.items()]
    actions, counts = plan_sync(on_board, found, open_ids)
    done, failed, left = write_all(board, ids, actions, budget)
    for url, exc in failed:
        (offline if isinstance(exc, pb.Unreachable) else refused).append(f"{url}: {exc}")
    if not refused and not offline and not left:
        try:
            record_sync(board, now)
        except OSError as exc:
            refused.append(f"could not record this run, so the next looks back further: {exc}")
    print(
        f"sync: {len(repos)} repo(s) pushed since {since}; "
        f"added {done['add']}, moved {done['move']}, unchanged {counts['unchanged']}, "
        f"kept on Live {counts['live']}, archived {counts['archived']}, "
        f"failed {len(refused) + len(offline)}"
    )
    if note:
        print(f"  {note}")
    if left:
        print(f"  left for the next run: {left}")
    for row in found:
        if row.status == "Merged" or row.id not in open_ids:  # merged or closed since its listing
            continue
        if row.id in on_board and on_board[row.id].archived:
            print(f"  archived but open {row.url}")
    for line in [*refused, *offline]:
        print(f"  failed {line}")
    return 1 if refused or (offline and not synced_lately(board)) else 0


def cmd_idea(board: pb.Board, args: argparse.Namespace) -> int:
    budget = pb.Budget(RUN_SECONDS)
    create = ["project", "item-create", str(board.number), "--owner", board.owner]
    create += ["--title", args.title]
    if args.body:
        create += ["--body", args.body]
    item = pb.gh_json(create, budget)
    item_id = item.get("id") if isinstance(item, dict) else None
    if not isinstance(item_id, str):
        raise pb.BoardError("`gh project item-create` returned no item id")
    pb.set_status(board, item_id, "Idea", budget)
    print(f"idea: added '{args.title}' as Idea")
    return 0


def cmd_live(board: pb.Board, args: argparse.Namespace) -> int:
    if not pb.ITEM_URL.fullmatch(args.url):
        raise pb.BoardError(f"{args.url} is not a GitHub issue or pull request URL")
    pb.file_item(board, args.url, "Live", pb.Budget(RUN_SECONDS))
    print(f"live: {args.url} is Live")
    return 0


def status_plan(options: list[dict]) -> tuple[list[dict], list[str]] | None:
    """(the Status options to write, existing option names it drops), or None when the field
    already holds exactly STATUSES in order. An option whose name stays keeps its ID, so the
    items set to it keep their value."""
    names = [str(o.get("name")) for o in options]
    if tuple(names) == pb.STATUSES:
        return None
    ids = {str(o.get("name")): str(o.get("id")) for o in options}
    new = []
    for name in pb.STATUSES:
        option = {"name": name, "color": COLORS[name], "description": DESCRIPTIONS[name]}
        if name in ids:
            option = {"id": ids[name], **option}
        new.append(option)
    return new, [n for n in names if n not in pb.STATUSES]


def written_options(response: dict) -> tuple:
    """The option names an updateProjectV2Field response reports."""
    node = response.get("data") or {}
    for key in ("updateProjectV2Field", "projectV2Field"):
        node = node.get(key) or {}
    return tuple(o.get("name") for o in node.get("options") or [])


def configured_owner() -> str | None:
    try:
        board = pb.load_board()
    except pb.BoardError:
        board = None
    if board:
        return board.owner
    try:
        cfg = tc.load()
    except tc.ConfigError as exc:
        raise pb.BoardError(f"{exc}; fix it, or pass --owner") from exc
    return tc.github_user(cfg) if cfg else None


def cmd_init(args: argparse.Namespace) -> int:
    owner = args.owner or configured_owner()
    if not owner:
        raise pb.BoardError("pass --owner, or set github_user in ~/.claude/techne.toml")
    budget = pb.Budget(RUN_SECONDS)
    listed = pb.gh_json(["project", "list", "--owner", owner, "--limit", "100"], budget)
    same = [
        p
        for p in listed.get("projects") or []
        if isinstance(p, dict) and p.get("title") == args.title and not p.get("closed")
    ]
    if len(same) > 1:
        numbers = ", ".join(str(p.get("number")) for p in same)
        raise pb.BoardError(f"{owner} has several open projects titled {args.title}: {numbers}")
    if same:
        number = int(same[0]["number"])
        print(f"init: {owner} already has project {number}, {args.title}")
    else:
        made = pb.gh_json(["project", "create", "--owner", owner, "--title", args.title], budget)
        number = int(made["number"])
        print(f"init: created project {number}, {args.title}")
    board = pb.Board(owner, number)
    fields = pb.gh_json(["project", "field-list", str(number), "--owner", owner], budget)
    status = pb.status_field(fields)
    if status is None:
        raise pb.BoardError(f"project {number} has no {pb.STATUS_FIELD} field")
    plan = status_plan(list(status.get("options") or []))
    if plan is None:
        print(f"init: {pb.STATUS_FIELD} already holds {', '.join(pb.STATUSES)}")
    else:
        options, dropped = plan
        if dropped:
            in_use = [i for i in board_items(board, budget) if i.get("status") in dropped]
            if in_use:
                raise pb.BoardError(
                    f"{len(in_use)} item(s) have a {pb.STATUS_FIELD} that init would remove "
                    f"({', '.join(dropped)}); move them to one of {', '.join(pb.STATUSES)} first"
                )
        body = json.dumps(
            {"query": UPDATE_STATUS, "variables": {"field": status["id"], "options": options}}
        )
        out = json.loads(pb.gh(["api", "graphql", "--input", "-"], budget, stdin=body))
        if written_options(out) != pb.STATUSES:
            raise pb.BoardError(f"GitHub did not take the {pb.STATUS_FIELD} options: {out}")
        print(f"init: {pb.STATUS_FIELD} is now {', '.join(pb.STATUSES)}")
    pb.forget_ids(board)
    print(f'\nAdd to ~/.claude/techne.toml:\n\n[board]\nowner = "{owner}"\nnumber = {number}\n')
    print(WORKFLOWS)
    return 0


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="board.py", description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("show", help="the board grouped by Status")
    sync = sub.add_parser("sync", help="add recent issues and PRs, move changed ones")
    sync.add_argument("--days", type=days, default=14)
    idea = sub.add_parser("idea", help="add a draft item with Status Idea")
    idea.add_argument("title")
    idea.add_argument("--body", default="")
    live = sub.add_parser("live", help="set an issue or PR to Live")
    live.add_argument("url")
    init = sub.add_parser("init", help="create the board and set its Status options")
    init.add_argument("--title", required=True)
    init.add_argument("--owner")
    return p


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    board = None
    try:
        if args.command == "init":
            return cmd_init(args)
        board = pb.load_board()
        if board is None:
            print(
                f"board: no [board] table in {tc.techne_toml()}; run init first",
                file=sys.stderr,
            )
            return 1
        commands = {"show": cmd_show, "sync": cmd_sync, "idea": cmd_idea, "live": cmd_live}
        return commands[args.command](board, args)
    except (pb.BoardError, ValueError, KeyError) as exc:
        print(f"board: {exc}", file=sys.stderr)
        forgiven = args.command == "sync" and isinstance(exc, pb.Unreachable)
        return 0 if forgiven and board and synced_lately(board) else 1


if __name__ == "__main__":
    sys.exit(main())
