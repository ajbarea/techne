"""Price Claude Code sessions at Anthropic's list prices, as PREREGISTRATION-step1.md fixes them.

    uv run python quality/step1/cost.py SESSION.jsonl [SESSION.jsonl ...]

One finished job is its sessions plus their subagents: pass every main transcript of the job
together, and each `<session>/subagents/*.jsonl` is read with it. A message is counted once,
however many transcript lines or files repeat it. Prints tokens by type and the cost as JSON.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import sys
from collections import defaultdict

# research(2026-12): USD per million tokens, platform.claude.com/docs/en/about-claude/pricing
# as read on 2026-12-21: input, 5-minute cache write, 1-hour cache write, cache read, output.
PRICES = {
    "claude-fable-5-2": (8, 10, 16, 0.20, 40),
    "claude-fable-5-1": (10, 12.5, 20, 0.25, 50),
    "claude-fable-5": (10, 12.5, 20, 1, 50),
    "claude-opus-5-5": (4, 5, 8, 0.20, 20),
    "claude-opus-5": (5, 6.25, 10, 0.50, 25),
    "claude-opus-4-8": (5, 6.25, 10, 0.50, 25),
    "claude-sonnet-5-5": (2, 2.5, 4, 0.10, 10),
    "claude-sonnet-5": (2, 2.5, 4, 0.20, 10),
    "claude-haiku-5-5": (0.10, 0.125, 0.20, 0.01, 0.50),
    "claude-haiku-4-5": (1, 1.25, 2, 0.10, 5),
    "claude-haiku-4-5-20251001": (1, 1.25, 2, 0.10, 5),
}
# Haiku 5.5 charges a whole request more once its prompt, cached tokens included, is longer
# than this. Each request is priced on its own.
LONG_PROMPT = 100_000
LONG_PRICES = {"claude-haiku-5-5": (0.50, 0.625, 1, 0.05, 2.50)}
FAST_MULTIPLIER = 2  # fast mode doubles every price of the models that have it
FAST_MODELS = {"claude-fable-5-2", "claude-opus-5-5", "claude-opus-5"}
US_MULTIPLIER = 1.1  # inference_geo "us"
WEB_SEARCH = 10 / 1000
TYPES = ("input", "cache_write_5m", "cache_write_1h", "cache_read", "output")


def tokens(usage: dict) -> dict[str, int]:
    """USAGE's token counts by price type. A cache write with no lifetime given is taken as
    5 minutes, the API's default."""
    split = usage.get("cache_creation") or {}
    written = usage.get("cache_creation_input_tokens") or 0
    hour = split.get("ephemeral_1h_input_tokens") or 0
    return {
        "input": usage.get("input_tokens") or 0,
        "cache_write_5m": written - hour,
        "cache_write_1h": hour,
        "cache_read": usage.get("cache_read_input_tokens") or 0,
        "output": usage.get("output_tokens") or 0,
    }


def request_cost(model: str, usage: dict) -> float:
    """The list price of one API request."""
    count = tokens(usage)
    prompt = sum(n for kind, n in count.items() if kind != "output")
    prices = PRICES.get(model)
    if prices is None:
        raise ValueError(f"no list price for model {model!r}: add it to PRICES")
    if model in LONG_PRICES and prompt > LONG_PROMPT:
        prices = LONG_PRICES[model]
    usd = sum(count[kind] * price for kind, price in zip(TYPES, prices, strict=True)) / 1e6
    if usage.get("speed") == "fast":
        if model not in FAST_MODELS:
            raise ValueError(f"no fast-mode price for model {model!r}")
        usd *= FAST_MULTIPLIER
    if usage.get("inference_geo") == "us":
        usd *= US_MULTIPLIER
    return usd


def requests(usage: dict) -> list[dict]:
    """The API requests a USAGE record covers.

    `iterations`, when they cover the record, are its requests; a compaction's tokens appear
    only there. A session's result event lists just its last request; its totals then stand as
    one request, which can only overstate a long-prompt price. Anything else is a shape this
    does not know, so it is an error."""
    shared = {k: usage.get(k) for k in ("speed", "inference_geo")}
    whole, parts = tokens(usage), usage.get("iterations") or [usage]
    listed = {kind: sum(tokens(p)[kind] for p in parts) for kind in TYPES}
    if any(listed[kind] < whole[kind] for kind in TYPES):
        if any(listed[kind] > whole[kind] for kind in TYPES):
            raise ValueError(f"iterations {listed} neither cover nor fit in the totals {whole}")
        parts = [usage]
    return [{**p, **shared} for p in parts]


def all_tokens(usage: dict) -> dict[str, int]:
    """Every token USAGE was charged for, by price type."""
    counts = [tokens(p) for p in requests(usage)]
    return {kind: sum(c[kind] for c in counts) for kind in TYPES}


def usage_cost(model: str, usage: dict) -> float:
    """The list price of a USAGE record, each request by its own prompt length."""
    usd = sum(request_cost(p.get("model") or model, p) for p in requests(usage))
    searches = (usage.get("server_tool_use") or {}).get("web_search_requests") or 0
    return usd + searches * WEB_SEARCH


def messages(paths: list[pathlib.Path]) -> dict[str, tuple[str, dict]]:
    """message id -> (model, usage) over PATHS. A message written in several lines keeps the
    line with the most output, so a partial count never replaces the final one."""
    found: dict[str, tuple[str, dict]] = {}
    for path in paths:
        # Not splitlines(): it also breaks on U+2028 and U+0085, which JSON allows in a string.
        for number, line in enumerate(path.read_text(encoding="utf-8").split("\n"), 1):
            if not line.strip():
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path}:{number} is not JSON: {exc}") from exc
            if not isinstance(record, dict) or record.get("type") != "assistant":
                continue
            message = record.get("message") or {}
            model, usage = message.get("model"), message.get("usage")
            if not model or model == "<synthetic>" or not usage:
                continue  # Claude Code's own notices: no request was made
            key = message["id"]
            held = found.get(key)
            if held is None or usage.get("output_tokens", 0) > held[1].get("output_tokens", 0):
                found[key] = (model, usage)
    return found


def with_subagents(sessions: list[pathlib.Path]) -> list[pathlib.Path]:
    """SESSIONS and every subagent transcript below them, each file once."""
    paths = []
    for session in sessions:
        paths += [session, *sorted((session.with_suffix("") / "subagents").rglob("*.jsonl"))]
    return list(dict.fromkeys(p.resolve() for p in paths))


def job(sessions: list[pathlib.Path]) -> dict:
    """One job's cost and tokens, in all and by model."""
    files = with_subagents(sessions)
    by_model: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for model, usage in messages(files).values():
        row = by_model[model]
        row["messages"] += 1
        row["usd"] += usage_cost(model, usage)
        for kind, n in all_tokens(usage).items():
            row[kind] += n
    if not by_model:
        raise ValueError(f"no priced message in {', '.join(str(p) for p in files)}")
    keys = ("usd", "messages", *TYPES)
    return {
        **{k: sum(row[k] for row in by_model.values()) for k in keys},
        "files": len(files),
        "models": {m: {k: row[k] for k in keys} for m, row in sorted(by_model.items())},
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n", 1)[0])
    ap.add_argument("sessions", type=pathlib.Path, nargs="+", help="the job's main transcripts")
    args = ap.parse_args(argv)
    try:
        print(json.dumps(job(args.sessions), indent=1))
    except (OSError, ValueError) as exc:
        print(f"cost.py: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
