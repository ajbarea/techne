"""Merge the scouts' outputs into one numbered, deduplicated list for the judge."""

from __future__ import annotations

import dataclasses
import json
import re
import urllib.parse
from pathlib import Path

from heuresis.model import PAPER_SOURCES, Coverage, Record

# Ten records per source keeps the judge's input near 60 records across six to eight sources,
# enough to find the closest rival without burying it. The cap takes records round-robin across
# the queries that found them, so a narrow later query is not cut by a broad first one.
PER_SOURCE_CAP = 10
TRACKING_PREFIX = "utm_"
TRACKING_KEYS = ("ref", "fbclid", "gclid")


def normalize_url(url: str) -> str:
    parts = urllib.parse.urlsplit(url.strip())
    host = parts.netloc.lower().removeprefix("www.")
    query = [
        (k, v)
        for k, v in sorted(urllib.parse.parse_qsl(parts.query))
        if not (k.startswith(TRACKING_PREFIX) or k in TRACKING_KEYS)
    ]
    path = parts.path.rstrip("/")
    if host == "arxiv.org":  # arXiv links a paper by version, OpenAlex links the same paper without
        path = re.sub(r"^(/abs/.+)v\d+$", r"\1", path)
    tail = f"?{urllib.parse.urlencode(query)}" if query else ""
    return f"{host}{path}{tail}" if host else url.strip()


def _round_robin(raws: list[dict]) -> list[dict]:
    """Records grouped by source, each source's queries interleaved, first appearance first."""
    buckets: dict[str, dict[str, list[dict]]] = {}
    for raw in raws:
        by_query = buckets.setdefault(str(raw.get("source")), {})
        by_query.setdefault(str(raw.get("query", "")), []).append(raw)
    ordered = []
    for by_query in buckets.values():
        queues = list(by_query.values())
        for i in range(max(len(q) for q in queues)):
            ordered += [q[i] for q in queues if i < len(q)]
    return ordered


def mark_suspect(coverage: list[Coverage]) -> list[Coverage]:
    """Name a paper source that found nothing in a whole run while another one found papers.

    Paper sources overlap so much that this points at the search, not the literature (#705).
    Applied when coverage is shown, never to a scout file: a later search can still find papers.
    """
    found = sorted({c.source for c in coverage if c.source in PAPER_SOURCES and c.hits})
    note = f"looks broken: every query came back empty while {', '.join(found)} found papers"
    return [
        dataclasses.replace(c, status="suspect", note="; ".join(filter(None, [c.note, note])))
        if found and c.source in PAPER_SOURCES and c.source not in found and c.status == "empty"
        else c
        for c in coverage
    ]


def _keys(record: Record) -> set[str]:
    doi = {f"doi:{record.doi.lower()}"} if record.doi else set()
    return {normalize_url(record.url)} | doi


def _by_address(records: list[Record]) -> list[list[Record]]:
    """Records that share a url or a DOI, together, in the order each was first seen."""
    groups: list[list[Record]] = []
    home: dict[str, list[Record]] = {}
    for record in records:
        keys = _keys(record)
        found = [g for g in groups if any(home.get(key) is g for key in keys)]
        if not found:
            found = [[]]
            groups.append(found[0])
        first, *rest = found
        for group in rest:  # this record shows that they are one work
            first += group
            groups = [g for g in groups if g is not group]
        first.append(record)
        home |= {key: first for r in first for key in _keys(r)}
    return groups


def _fullness(record: Record) -> int:
    return len(" ".join(record.text.split()))


def build(scout_files: list[Path]) -> dict:
    found: list[Record] = []
    coverage: list[Coverage] = []
    queries: dict[str, list[str]] = {}
    for path in scout_files:
        data = json.loads(path.read_text())
        if not isinstance(data, dict) or "group" not in data:
            raise ValueError(f"{path.name}: not a scout file")
        raws = data.get("records", [])
        if not isinstance(raws, list) or not all(isinstance(r, dict) for r in raws):
            raise ValueError("record rejected: not a JSON object")
        queries.setdefault(data["group"], []).extend(data.get("queries", []))
        coverage += [Coverage.from_dict(c) for c in data.get("coverage", [])]
        found += [Record.from_dict(raw) for raw in _round_robin(raws)]
    per_source: dict[str, int] = {}
    records: list[dict] = []
    for group in _by_address(found):
        # The fullest copy whose source has room. It is kept whole, since verify checks a quote
        # from its text against its own evidence_url.
        for record in sorted(group, key=_fullness, reverse=True):
            if per_source.get(record.source, 0) < PER_SOURCE_CAP:
                per_source[record.source] = per_source.get(record.source, 0) + 1
                records.append({**record.to_dict(), "ref": f"r{len(records) + 1}"})
                break
    return {
        "records": records,
        "coverage": [c.to_dict() for c in mark_suspect(coverage)],
        "queries": queries,
    }
