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


def _query_refused(exc: Exception) -> bool:
    """The source refused this one query: it had no word to search for, or drew an HTTP 400."""
    return type(exc).__name__ == "QueryError" or getattr(exc, "status", None) == 400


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
        attempted, down = 0, ""
        for query in queries:
            attempted += 1
            try:
                answer = source.search(query, limit)
            except Exception as exc:  # any adapter bug or API change is reported, not raised
                known = type(exc).__name__ in ("SourceError", "ScholarlyError", "QueryError")
                error = str(exc) if known else f"{type(exc).__name__}: {exc}"
                if _query_refused(exc):
                    refused.append(f"query {query!r} refused: {error}")
                    continue
                down = error  # the host would answer the next query the same way
                break
            found += answer
            records.extend((query, r) for r in answer)
        relaxed = sum(r.match == "relaxed" for r in found)
        # The records already found are in the pool, so a source that went down later answered.
        if found:
            status = "relaxed" if relaxed == len(found) else "ok"
        elif down or (refused and len(refused) == attempted):
            status = "failed"
        else:
            status = "empty"
        note = "; ".join(filter(None, [*refused, down]))
        if note and status != "failed":
            note = f"partial: {note}"
        coverage.append(Coverage(source.name, status, attempted, len(found), note, relaxed))
    return records, coverage


def _load_adapters() -> None:
    from heuresis.sources import papers, patents, products  # noqa: F401  # register on import


_load_adapters()
