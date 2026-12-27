"""Source protocol and registry. A source that fails becomes a coverage line, never a crash."""

from __future__ import annotations

from typing import Protocol

from heuresis.model import Coverage, Record


class Source(Protocol):
    name: str
    group: str

    def available(self) -> tuple[bool, str]: ...

    def search(self, query: str, limit: int) -> list[Record]: ...

    def evidence(self, record: Record) -> str | None: ...


REGISTRY: dict[str, list[Source]] = {"papers": [], "patents": [], "products": []}


def register(source: Source) -> None:
    REGISTRY[source.group].append(source)


def by_name(name: str) -> Source | None:
    return next((s for group in REGISTRY.values() for s in group if s.name == name), None)


# How much of a refused query its note repeats: one that draws a 414 is thousands of characters.
NOTED = 80


def _query_refused(exc: Exception) -> bool:
    """The source refused this one query: it had no word to search for, or drew a 400 or 414."""
    return type(exc).__name__ == "QueryError" or getattr(exc, "status", None) in (400, 414)


def run_queries(
    sources: list[Source], queries: list[str], limit: int
) -> tuple[list[tuple[str, Record]], list[Coverage]]:
    """Each record paired with the query that found it, and one coverage line per source."""
    records: list[tuple[str, Record]] = []
    coverage: list[Coverage] = []
    for source in sources:
        try:
            ok, why = source.available()
        except Exception as exc:  # a broken availability probe is a coverage line, not a crash
            coverage.append(Coverage(source.name, "failed", note=f"{type(exc).__name__}: {exc}"))
            continue
        if not ok:
            coverage.append(Coverage(source.name, "skipped", note=why))
            continue
        found: list[Record] = []
        refused: list[str] = []
        left_out: list[str] = []  # words the source was not asked for
        attempted, down = 0, ""
        for query in queries:
            attempted += 1
            if words := getattr(source, "left_out", None):
                left_out += words(query)
            try:
                answer = source.search(query, limit)
            except Exception as exc:  # any adapter bug or API change is reported, not raised
                known = type(exc).__name__ in ("SourceError", "ScholarlyError", "QueryError")
                error = str(exc) if known else f"{type(exc).__name__}: {exc}"
                if _query_refused(exc):
                    refused.append(f"query {query[:NOTED]!r} refused: {error}")
                    continue
                down = error  # the host would answer the next query the same way
                break
            found += answer
            records.extend((query, r) for r in answer)
        relaxed = sum(r.match == "relaxed" for r in found)
        # The records already found are in the pool, so a source that went down later answered.
        if found:
            status = "relaxed" if relaxed == len(found) else "ok"
        elif down:
            status = "failed"
        elif refused and len(refused) == attempted:
            status = "refused"
        else:
            status = "empty"
        note = "; ".join(filter(None, [*refused, down]))
        if note and status not in ("failed", "refused"):
            note = f"partial: {note}"
        if left_out:
            note = "; ".join(
                filter(None, [note, f"left out: {', '.join(dict.fromkeys(left_out))}"])
            )
        coverage.append(Coverage(source.name, status, attempted, len(found), note, relaxed))
    return records, coverage


def _load_adapters() -> None:
    from heuresis.sources import papers, patents, products  # noqa: F401  # register on import


_load_adapters()
