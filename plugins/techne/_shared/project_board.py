"""A GitHub Projects board that tracks work across repos: Idea, Issue, In PR, Merged, Live.

The board is named by a `[board]` table in ~/.claude/techne.toml (`owner`, `number`); without
one every caller does nothing. All GitHub access goes through `gh project`, each call bounded
by a shared Budget. The board's node IDs are cached under ~/.cache/techne. Imports on python3
3.9 (stock macOS), where the PostToolUse hook loads it; reading the config needs tomllib (3.11),
so below that the board is never configured.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:  # loaded by file path: techne_config sits beside this file
    sys.path.append(_HERE)
import techne_config as tc  # noqa: E402

STATUSES = ("Idea", "Issue", "In PR", "Merged", "Live")
STATUS_FIELD = "Status"
GH_TIMEOUT = 10.0
SCOPE_FIX = (
    "gh token lacks the 'project' scope; the user runs: gh auth refresh -h github.com -s project"
)

ITEM_URL = re.compile(r"https://github\.com/([A-Za-z0-9-]+)/([A-Za-z0-9._-]+)/(issues|pull)/(\d+)")
# gh in command position: after ( or {, the env, command, exec, nohup or time wrappers, and
# VAR=value assignments.
_GH = r"^\s*(?:[({]\s*)*(?:(?:env|command|exec|nohup|time)\s+|[A-Za-z_][A-Za-z0-9_]*=\S*\s+)*gh\s+"
_CREATE = re.compile(_GH + r"(?:issue|pr)\s+(?:create|new)(?=[\s)}]|$)")
_API = re.compile(_GH + r"api(?:\s|$)")
_HEREDOC = re.compile(r"(?<!<)<<(-?)\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\2")
_SEPARATORS = ("&&", "||", ";", "|", "&", "\n")
_API_PATH = re.compile(r"""(?:^|[\s'"/])repos/[^/\s'"]+/[^/\s'"]+/(?:issues|pulls)/?(?:$|[\s'"])""")
_METHOD = re.compile(r"""(?:-X\s*|--method[=\s]+)['"]?([A-Za-z]+)""")
_FIELDS = re.compile(r"(?:^|\s)(?:-[fF]|--field|--raw-field|--input)(?:[=\s]|$)")


class BoardError(Exception):
    """A gh call or the board's setup failed; the message is one short reason."""


class TomlError(BoardError):
    """techne.toml is there but cannot be read or is not valid TOML, so no [board] is known."""


class Unreachable(BoardError):
    """GitHub could not be reached, or its servers were down: the same call may work soon."""


class RateLimited(BoardError):
    """GitHub refuses this account's calls for now, so a caller asks for nothing more."""


@dataclass(frozen=True)
class Board:
    owner: str
    number: int


@dataclass(frozen=True)
class BoardIds:
    project_id: str
    field_id: str
    options: dict  # Status option name -> option ID


@dataclass(frozen=True)
class Item:
    """An issue's or PR's item on the board."""

    id: str
    status: str | None
    archived: bool


class Budget:
    """One deadline shared by every gh call of a run."""

    def __init__(self, seconds: float) -> None:
        self.deadline = time.monotonic() + seconds

    def left(self) -> float:
        return self.deadline - time.monotonic()

    def timeout(self, cap: float = GH_TIMEOUT) -> float:
        left = self.left()
        if left <= 0:
            raise BoardError("ran out of time")
        return min(cap, left)


def load_board(path: Path | None = None) -> Board | None:
    """The configured board, or None when techne.toml or its [board] table is absent, or when
    this python3 cannot read it (one TOML reader, so a config means the same everywhere).

    Raises BoardError when [board] is there but malformed, TomlError when the file is there but
    cannot be read or is not TOML (the hook stays quiet on it; /techne:board names it)."""
    path = path or tc.techne_toml()
    try:
        cfg = tc.load(path)
    except tc.NeedsTomllib:
        return None
    except tc.ConfigError as exc:
        raise TomlError(str(exc)) from exc
    table = (cfg or {}).get("board")
    if not isinstance(table, dict):
        return None
    owner, number = table.get("owner"), table.get("number")
    if not isinstance(owner, str) or not owner or isinstance(number, bool):
        raise BoardError(f'[board] in {path} needs owner = "<login>" and number = <int>')
    if not isinstance(number, int) or number < 1:
        raise BoardError(f'[board] in {path} needs owner = "<login>" and number = <int>')
    return Board(owner, number)


def _without_heredocs(command: str) -> str:
    """COMMAND with each heredoc body dropped, so the text it feeds a command is not read as
    commands."""
    kept: list[str] = []
    end: tuple[str, bool] | None = None
    for line in command.split("\n"):
        if end is not None:
            word, dash = end
            if (line.lstrip("\t") if dash else line) == word:
                end = None
            continue
        kept.append(line)
        heredoc = _HEREDOC.search(line)
        if heredoc:
            end = (heredoc.group(3), heredoc.group(1) == "-")
    return "\n".join(kept)


def _segments(command: str) -> list[str]:
    """The simple commands of COMMAND, split on &&, ||, ;, |, & and newlines outside quotes."""
    text = _without_heredocs(command)
    parts: list[str] = []
    start = i = 0
    quote = ""
    while i < len(text):
        ch = text[i]
        if quote:
            if ch == "\\" and quote == '"':
                i += 2
                continue
            if ch == quote:
                quote = ""
        elif ch in "'\"":
            quote = ch
        elif ch == "\\":
            i += 2
            continue
        else:
            sep = next((s for s in _SEPARATORS if text.startswith(s, i)), None)
            if sep:
                parts.append(text[start:i])
                i += len(sep)
                start = i
                continue
        i += 1
    parts.append(text[start:])
    return parts


def creates_item(command: str) -> bool:
    """True when the shell command opens an issue or a PR: `gh issue create` or `gh pr create`
    (or their alias `new`), or a `gh api` POST to repos/<owner>/<repo>/issues or /pulls."""
    for segment in _segments(command):
        if _CREATE.search(segment):
            return True
        if _API.search(segment) and _API_PATH.search(segment):
            method = _METHOD.search(segment)
            if method:
                if method.group(1).upper() == "POST":
                    return True
            elif _FIELDS.search(segment):  # gh api posts when given fields and no method
                return True
    return False


def created_urls(output: str, owner: str) -> list[tuple[str, str]]:
    """[(url, "Issue" | "In PR")] for each issue or PR that OUTPUT reports created in a repo of
    OWNER.

    gh prints a created item's URL on a line of its own, and a `gh api` POST answers with one
    JSON object; only those count, so a URL quoted in a body or a listing is never taken."""
    text = output.strip()
    candidates: list[str] = []
    if text[:1] in ("[", "{"):
        try:
            data = json.loads(text)
        except ValueError:
            data = None
        if data is not None:
            if isinstance(data, dict) and isinstance(data.get("html_url"), str):
                candidates.append(data["html_url"])
            text = ""
    if text:
        candidates = [line.strip() for line in text.splitlines()]
    found: list[tuple[str, str]] = []
    for url in candidates:
        m = ITEM_URL.fullmatch(url)
        if not m or m.group(1).lower() != owner.lower():
            continue
        entry = (url, "Issue" if m.group(3) == "issues" else "In PR")
        if entry not in found:
            found.append(entry)
    return found


def _run_gh(
    args: list[str], budget: Budget, stdin: str | None, cap: float
) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            ["gh", *args],
            input=stdin,
            stdin=None if stdin is not None else subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=budget.timeout(cap),
            env={**os.environ, "GH_PROMPT_DISABLED": "1", "NO_COLOR": "1"},
        )
    except FileNotFoundError as exc:
        raise BoardError("gh is not on PATH") from exc
    except subprocess.TimeoutExpired as exc:
        raise Unreachable(f"`gh {' '.join(args[:2])}` timed out") from exc
    except OSError as exc:
        raise BoardError(f"gh could not run ({exc})") from exc


def gh(args: list[str], budget: Budget, stdin: str | None = None, cap: float = GH_TIMEOUT) -> str:
    """gh's stdout, or BoardError with one short reason."""
    proc = _run_gh(args, budget, stdin, cap)
    if proc.returncode != 0:
        raise refusal(proc.stderr or proc.stdout, {}, budget)
    return proc.stdout


# The limit on creating things sends no header and is in no list of GitHub's; gh's maintainers
# say to look for its message (https://github.com/cli/cli/issues/4801).
_SECONDARY = ("secondary rate limit", "submitted too quickly")
_TOO_MANY = re.compile(r"(?:HTTP|status code:) 429\b")  # as gh prints the status of an answer
# How gh's first line reads when no answer came (Go names the call and its URL, gh the host, a
# body cut short neither), or when GitHub's own servers were down. Bound to its ends: a title may
# hold any words. A bad certificate or token will not mend by itself.
_UNREACHABLE = re.compile(
    r'^[A-Z][a-z]+ "https://[^"]*": (?!tls: |net/http: invalid )|^error connecting to '
    r"|^read tcp |^stream error: |^unexpected EOF$"
    r"|^(?:(?:gh: )?HTTP|non-200 OK status code:) 50[234]\b|\(HTTP 50[234]\)$"
)


def refusal(message: str, headers: dict[str, str], budget: Budget) -> BoardError:
    """The error for a call GitHub or gh refused. A rate limit is known by the headers GitHub
    documents for it (":status" is the answer's own), and by its message where gh shows no
    headers or GitHub sends none."""
    why = reason(message)
    wait = headers.get("retry-after")
    if wait:
        wait = f"{wait} s" if wait.isdigit() else f"until {wait}"  # HTTP allows a date too
        return RateLimited(f"{why} (GitHub asks to wait {wait})")
    spent = headers.get("x-ratelimit-remaining") == "0"
    reset = headers.get("x-ratelimit-reset")
    if spent and reset and reset.isdigit():
        when = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(int(reset)))
        return RateLimited(f"{why} (it resets at {when})")
    secondary = spent or any(words in message.lower() for words in _SECONDARY)
    if "rate limit" in message.lower() and not secondary:
        return RateLimited(f"{why} ({limit_reset(budget)})")
    if secondary or headers.get(":status") == "429" or _TOO_MANY.search(message):
        return RateLimited(f"{why} (GitHub gave no time: wait up to an hour)")
    down = headers.get(":status") in ("502", "503", "504")
    return Unreachable(why) if down or _UNREACHABLE.search(why) else BoardError(why)


def limit_reset(budget: Budget) -> str:
    """When the GraphQL points come back, asked once. GitHub answers this query when it refuses
    every other one, while the REST `rate_limit` endpoint can still show points left."""
    try:
        query = "query={ rateLimit { resetAt } }"
        proc = _run_gh(["api", "graphql", "-f", query], budget, None, GH_TIMEOUT)
        return f"it resets at {json.loads(proc.stdout)['data']['rateLimit']['resetAt']}"
    except (BoardError, ValueError, KeyError, TypeError):
        return "GitHub did not say when it resets"


def reason(stderr: str) -> str:
    low = stderr.lower()
    if "scope" in low and "project" in low:
        return SCOPE_FIX
    lines = [line.strip() for line in stderr.splitlines() if line.strip()]
    return lines[0][:200] if lines else "gh failed"


def gh_json(args: list[str], budget: Budget, cap: float = GH_TIMEOUT):
    """A `gh project` command's --format json output, parsed."""
    out = gh([*args, "--format", "json"], budget, cap=cap)
    try:
        return json.loads(out)
    except ValueError as exc:
        raise BoardError(f"`gh {' '.join(args[:2])}` printed no JSON") from exc


def cache_file(board: Board) -> Path:
    base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "techne" / f"board-{board.owner.lower()}-{board.number}.json"


def forget_ids(board: Board) -> None:
    try:
        cache_file(board).unlink()
    except OSError:
        pass


# One point, where `gh project view` and `gh project field-list` cost 104 between them.
BOARD_IDS = """
query($owner: String!) {
  repositoryOwner(login: $owner) { ... on ProjectV2Owner { projectV2(number: %d) {
    id field(name: "%s") { ... on ProjectV2SingleSelectField { id options { id name } } }
  } } }
}
"""


def board_ids(board: Board, budget: Budget, refresh: bool = False) -> BoardIds:
    """The project, Status field and option IDs, from the cache or from GitHub (then cached)."""
    path = cache_file(board)
    if not refresh:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return BoardIds(data["project_id"], data["field_id"], dict(data["options"]))
        except (OSError, ValueError, KeyError, TypeError):
            pass
    query = BOARD_IDS % (board.number, STATUS_FIELD)
    data = graphql(query, [f"owner={board.owner}"], budget)
    project = (data.get("repositoryOwner") or {}).get("projectV2")
    if not project:
        raise BoardError(f"GitHub shows no project {board.owner}#{board.number}")
    status = project.get("field")
    if not status:
        raise BoardError(f"board {board.owner}#{board.number} has no {STATUS_FIELD} field")
    ids = BoardIds(
        str(project["id"]),
        str(status["id"]),
        {str(o["name"]): str(o["id"]) for o in status.get("options") or []},
    )
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(f".{os.getpid()}.tmp")  # sessions may write at once
        tmp.write_text(
            json.dumps(
                {"project_id": ids.project_id, "field_id": ids.field_id, "options": ids.options}
            ),
            encoding="utf-8",
        )
        os.replace(tmp, path)
    except OSError:
        pass  # an uncached board still works, one lookup slower
    return ids


def status_field(fields: dict) -> dict | None:
    for f in fields.get("fields") or []:
        if isinstance(f, dict) and f.get("name") == STATUS_FIELD:
            return f
    return None


SET_STATUS = """
mutation($project: ID!, $item: ID!, $field: ID!, $option: String!) {
  updateProjectV2ItemFieldValue(input: {
    projectId: $project, itemId: $item, fieldId: $field, value: {singleSelectOptionId: $option}
  }) { projectV2Item { id } }
}
"""


def set_status(
    board: Board, item_id: str, status: str, budget: Budget, ids: BoardIds | None = None
) -> None:
    """Set the item's Status. Without IDS it uses the cached ones, and looks them up again once
    when they turn out stale."""
    for refresh in (False, True) if ids is None else (True,):
        use = ids or board_ids(board, budget, refresh=refresh)
        option = use.options.get(status)
        if option is None:
            if refresh:
                raise BoardError(
                    f"board has no {STATUS_FIELD} option '{status}'; run /techne:board init"
                )
            continue
        fields = [f"project={use.project_id}", f"item={item_id}", f"field={use.field_id}"]
        try:
            graphql(SET_STATUS, [*fields, f"option={option}"], budget)
            return
        except BoardError as exc:
            if refresh or str(exc) == SCOPE_FIX or isinstance(exc, RateLimited):
                raise


def add_item(board: Board, url: str, budget: Budget) -> str:
    """The board item ID for the issue or PR at URL, adding it when absent (gh is idempotent)."""
    item = gh_json(
        ["project", "item-add", str(board.number), "--owner", board.owner, "--url", url], budget
    )
    item_id = item.get("id") if isinstance(item, dict) else None
    if not isinstance(item_id, str):
        raise BoardError("`gh project item-add` returned no item id")
    return item_id


ADD = """
mutation($project: ID!, $content: ID!) {
  addProjectV2ItemById(input: {projectId: $project, contentId: $content}) { item { id } }
}
"""


def add_node(ids: BoardIds, node_id: str, budget: Budget) -> str:
    """The board item ID for the issue or PR with NODE_ID, adding it when absent: one request,
    where add_item takes four. IDS must be fresh: a wrong project ID adds it to another board."""
    data = graphql(ADD, [f"project={ids.project_id}", f"content={node_id}"], budget)
    item_id = ((data.get("addProjectV2ItemById") or {}).get("item") or {}).get("id")
    if not isinstance(item_id, str):
        raise BoardError("GitHub added the item and returned no item id")
    return item_id


def file_item(board: Board, url: str, status: str, budget: Budget) -> str:
    item_id = add_item(board, url, budget)
    set_status(board, item_id, status, budget)
    return item_id


STATUS_VALUE = (
    f'fieldValueByName(name: "{STATUS_FIELD}")'
    " { ... on ProjectV2ItemFieldSingleSelectValue { name } }"
)
_PROJECT_ITEMS = (
    "projectItems(first: 50, includeArchived: true) { pageInfo { hasNextPage }"
    f" nodes {{ id isArchived project {{ id }} {STATUS_VALUE} }} }}"
)
_ON_BOTH = f"... on Issue {{ {_PROJECT_ITEMS} }} ... on PullRequest {{ {_PROJECT_ITEMS} }}"
MEMBERSHIP = f"query($url: URI!) {{ resource(url: $url) {{ {_ON_BOTH} }} }}"
# The two states are different types in GitHub's schema, so one name cannot hold both.
_STATE = "... on Issue { issueState: state } ... on PullRequest { pullState: state }"
MEMBERSHIPS = f"query($ids: [ID!]!) {{ nodes(ids: $ids) {{ {_STATE} {_ON_BOTH} }} }}"
IDS_PER_QUERY = 100  # the most `nodes` takes


def graphql(query: str, fields: list[str], budget: Budget, cap: float = GH_TIMEOUT) -> dict:
    """The `data` of a GraphQL answer; FIELDS are gh's key=value pairs. The answer's headers
    tell a rate limit from another refusal."""
    args = ["api", "graphql", "--include", "-f", f"query={query}"]
    for field in fields:
        args += ["-f", field]
    proc = _run_gh(args, budget, None, cap)
    head, _, body = proc.stdout.partition("\n\n")
    if proc.returncode != 0:
        status, _, rest = head.partition("\n")
        lines = (line.partition(":") for line in rest.splitlines())
        headers = {name.lower(): value.strip() for name, _, value in lines}
        headers[":status"] = status.partition(" ")[2][:3]
        raise refusal(proc.stderr or body, headers, budget)
    try:
        return json.loads(body).get("data") or {}
    except (ValueError, AttributeError) as exc:
        raise BoardError("`gh api graphql` printed no JSON") from exc


def item_on(node: dict, project_id: str, what: str) -> Item | None:
    """NODE's item on the project, or None when it has none there. Raises when GitHub listed
    only some of NODE's projects and this one is not among them."""
    found = node.get("projectItems") or {}
    for item in found.get("nodes") or []:
        if item and (item.get("project") or {}).get("id") == project_id:
            status = (item.get("fieldValueByName") or {}).get("name")
            return Item(str(item.get("id")), status, bool(item.get("isArchived")))
    if (found.get("pageInfo") or {}).get("hasNextPage"):
        raise BoardError(f"{what} is on more projects than GitHub lists at once")
    return None


def on_board(board: Board, url: str, budget: Budget) -> bool:
    """Whether the issue or PR at URL is already an item of BOARD (archived ones included)."""
    data = graphql(MEMBERSHIP, [f"url={url}"], budget)
    project_id = board_ids(board, budget).project_id
    return item_on(data.get("resource") or {}, project_id, url) is not None


def items_on_board(
    ids: BoardIds, node_ids: list[str], budget: Budget, cap: float
) -> tuple[dict[str, Item], set[str]]:
    """({node ID: its item on the board}, the node IDs that are open) for the issues and PRs
    NODE_IDS, archived items included; one not on the board has no item. It costs one API point
    per 100, whatever the size of the board. Raises unless GitHub answered for every one. IDS
    must be fresh: under a wrong project ID every item looks absent."""
    found: dict[str, Item] = {}
    open_ids: set[str] = set()
    for start in range(0, len(node_ids), IDS_PER_QUERY):
        batch = node_ids[start : start + IDS_PER_QUERY]
        data = graphql(MEMBERSHIPS, [f"ids[]={i}" for i in batch], budget, cap)
        nodes = data.get("nodes") or []
        if len(nodes) != len(batch):
            raise BoardError(
                f"asked GitHub about {len(batch)} items and it answered for {len(nodes)}"
            )
        for node_id, node in zip(batch, nodes):  # noqa: B905  # strict= needs 3.10
            if not node:
                raise BoardError(f"GitHub could not show the issue or PR with ID {node_id}")
            item = item_on(node, ids.project_id, f"the issue or PR with ID {node_id}")
            if item:
                found[node_id] = item
            if "OPEN" in (node.get("issueState"), node.get("pullState")):
                open_ids.add(node_id)
    return found, open_ids


def file_new_item(board: Board, url: str, status: str, budget: Budget) -> bool:
    """Add the issue or PR at URL with STATUS, unless it is on the board already: an existing
    item keeps its Status. True when it was added."""
    if on_board(board, url, budget):
        return False
    file_item(board, url, status, budget)
    return True
