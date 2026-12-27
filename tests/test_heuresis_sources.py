"""Source protocol: failures become coverage lines, never crashes."""

from __future__ import annotations

import pytest
from conftest import ROOT
from heuresis import cli, sources
from heuresis.model import Record
from heuresis.sources import http, papers, patents


class Fake:
    group = "papers"

    def __init__(self, name, results=None, error=None, available=(True, "")):
        self.name, self._results, self._error, self._available = (
            name,
            results or [],
            error,
            available,
        )

    def available(self):
        return self._available

    def search(self, query, limit):
        if self._error:
            raise self._error
        return self._results[:limit]

    def evidence(self, record):
        return None


R = Record(title="T", url="https://a.example/1", source="openalex", kind="paper", text="abstract")


def test_run_queries_collects_records_and_coverage():
    ok = Fake("openalex", [R])
    empty = Fake("arxiv")
    broken = Fake(
        "semantic_scholar", error=http.SourceError("http 429 from api.semanticscholar.org")
    )
    off = Fake("epo", available=(False, "no EPO_OPS_KEY and EPO_OPS_SECRET"))
    records, coverage = sources.run_queries([ok, empty, broken, off], ["q1", "q2"], limit=5)
    assert records == [("q1", R), ("q2", R)]
    lines = {c.source: (c.status, c.queries, c.hits, c.note) for c in coverage}
    assert lines["openalex"] == ("ok", 2, 2, "")
    assert lines["arxiv"] == ("empty", 2, 0, "")
    assert lines["semantic_scholar"][0] == "failed" and "429" in lines["semantic_scholar"][3]
    assert lines["epo"] == ("skipped", 0, 0, "no EPO_OPS_KEY and EPO_OPS_SECRET")


def test_unexpected_exception_is_a_failed_line_not_a_crash():
    weird = Fake("openalex", error=KeyError("results"))
    _, coverage = sources.run_queries([weird], ["q"], limit=5)
    assert coverage[0].status == "failed" and "KeyError" in coverage[0].note


def test_paper_sources_register_in_order():
    assert [s.name for s in sources.REGISTRY["papers"]] == [
        "openalex",
        "semantic_scholar",
        "arxiv",
    ]


def test_semantic_scholar_unavailable_without_key(monkeypatch):
    monkeypatch.delenv("S2_API_KEY", raising=False)
    ok, why = papers.SemanticScholar().available()
    assert not ok and "S2_API_KEY" in why


def test_openalex_converts_records(monkeypatch):
    rows = [
        {
            "title": "T",
            "url": "https://doi.org/10.1/x",
            "source": "openalex",
            "date": "2025",
            "text": "abs",
            "evidence_url": "https://api.openalex.org/works/W1?select=title,abstract_inverted_index",
            "doi": "10.1/x",
        }
    ]
    monkeypatch.setattr(papers.S, "openalex_search", lambda q, **kw: rows)
    out = papers.OpenAlex().search("q", 3)
    assert out[0].kind == "paper" and out[0].doi == "10.1/x"


def test_openalex_evidence_reconstructs_abstract(monkeypatch):
    monkeypatch.setattr(
        papers.S,
        "openalex_work",
        lambda wid, **kw: {"title": "T", "abstract_inverted_index": {"hello": [0], "world": [1]}},
    )
    rec = Record(
        title="T",
        url="u",
        source="openalex",
        kind="paper",
        evidence_url="https://api.openalex.org/works/W1?select=x",
    )
    assert papers.OpenAlex().evidence(rec) == "T hello world"


def test_available_raising_is_a_failed_line_and_the_run_continues():
    class Boom(Fake):
        def available(self):
            raise RuntimeError("gh exploded")

    good = Fake("openalex", [R])
    records, coverage = sources.run_queries([Boom("github"), good], ["q"], limit=5)
    assert records == [("q", R)]
    assert coverage[0].source == "github" and coverage[0].status == "failed"
    assert coverage[0].note == "RuntimeError: gh exploded"
    assert coverage[1].status == "ok"


class FailsSecond(Fake):
    def search(self, query, limit):
        if query == "q2":
            raise http.SourceError("http 500 from x")
        return self._results


def test_a_source_failing_after_hits_is_ok_and_partial():
    records, coverage = sources.run_queries(
        [FailsSecond("openalex", [R])], ["q1", "q2", "q3"], limit=5
    )
    assert records == [("q1", R)]
    c = coverage[0]
    assert (c.status, c.queries, c.hits, c.note) == ("ok", 2, 1, "partial: http 500 from x")


def test_a_source_failing_before_any_hit_is_failed():
    _, coverage = sources.run_queries([FailsSecond("openalex")], ["q1", "q2", "q3"], limit=5)
    assert (coverage[0].status, coverage[0].queries, coverage[0].hits) == ("failed", 2, 0)


class Answers(Fake):
    """A source whose answer per query is a list of records or an exception."""

    def __init__(self, name, *answers):
        super().__init__(name)
        self.answers = iter(answers)

    def search(self, query, limit):
        answer = next(self.answers)
        if isinstance(answer, Exception):
            raise answer
        return answer


LOOSE = Record(title="L", url="https://a.example/2", source="arxiv", kind="paper", match="relaxed")
NO_WORD = papers.S.QueryError("no word to search for")
BAD = http.SourceError("http 400 from x", status=400)
LONG = http.SourceError("http 414 from x", status=414)
DOWN = http.SourceError("http 503 from x", status=503)


@pytest.mark.parametrize(
    ("answers", "line"),
    [
        # A query the source refuses does not stop the ones after it.
        (
            [NO_WORD, [R], [R]],
            ("ok", 3, 2, 0, "partial: query 'q0' refused: no word to search for"),
        ),
        ([[R], BAD, [R]], ("ok", 3, 2, 0, "partial: query 'q1' refused: http 400 from x")),
        ([BAD, [], []], ("empty", 3, 0, 0, "partial: query 'q0' refused: http 400 from x")),
        ([LONG, [R]], ("ok", 2, 1, 0, "partial: query 'q0' refused: http 414 from x")),
        ([BAD], ("refused", 1, 0, 0, "query 'q0' refused: http 400 from x")),
        # A host that is down is not asked again.
        ([[], DOWN, [R]], ("failed", 2, 0, 0, "http 503 from x")),
        (
            [BAD, DOWN, [R]],
            ("failed", 2, 0, 0, "query 'q0' refused: http 400 from x; http 503 from x"),
        ),
        # Papers that lack a word of the query are counted apart, and alone are not `ok`.
        ([[LOOSE, LOOSE], []], ("relaxed", 2, 2, 2, "")),
        ([[LOOSE], [R]], ("ok", 2, 2, 1, "")),
        ([[LOOSE], DOWN], ("relaxed", 2, 1, 1, "partial: http 503 from x")),
        ([], ("empty", 0, 0, 0, "")),
    ],
)
def test_run_queries_reads_each_answer_for_what_it_is(answers: list, line: tuple):
    queries = [f"q{i}" for i in range(len(answers))]
    _, (c,) = sources.run_queries([Answers("arxiv", *answers)], queries, limit=5)
    assert (c.status, c.queries, c.hits, c.relaxed, c.note) == line


@pytest.mark.parametrize("second", [[NO_WORD], [[]], [[LOOSE]], [[R]]])
@pytest.mark.parametrize("first", [[NO_WORD], [[]], [[LOOSE]], [[R]]])
def test_two_runs_of_a_source_read_as_one_run_of_both(first: list, second: list):
    def run(answers: list, queries: list[str]):
        _, (c,) = sources.run_queries([Answers("arxiv", *answers)], queries, limit=5)
        return c

    whole = run([*first, *second], ["one", "two"])
    merged = cli._merge_coverage(run(first, ["one"]), run(second, ["two"]))
    assert (merged.status, merged.queries, merged.hits, merged.relaxed, merged.note) == (
        whole.status,
        whole.queries,
        whole.hits,
        whole.relaxed,
        whole.note,
    )


def test_the_note_repeats_only_the_start_of_a_query_that_was_too_long():
    _, (c,) = sources.run_queries([Answers("arxiv", LONG)], ["w" * 9000], limit=5)
    assert c.note == f"query '{'w' * sources.NOTED}' refused: http 414 from x"


def test_the_words_arxiv_was_not_asked_for_are_named_in_the_coverage(monkeypatch):
    body = (ROOT / "tests" / "fixtures" / "heuresis" / "arxiv_words.xml").read_bytes()
    monkeypatch.setattr(papers.S.polite_http, "fetch", lambda url, **kw: body)
    queries = ["IT governance audit", "compliance as code", "code as IT", "the of"]
    _, (c,) = sources.run_queries([papers.Arxiv()], queries, limit=5)
    assert (c.status, c.queries, c.hits) == ("ok", 4, 6)
    assert c.note == (
        "partial: query 'the of' refused: no word to search for; left out: IT, as, the, of"
    )


def test_a_relaxed_arxiv_answer_reaches_the_records_and_the_coverage(monkeypatch):
    fixtures = ROOT / "tests" / "fixtures" / "heuresis"
    bodies = iter(["arxiv_no_match.xml", "arxiv_words.xml"])
    monkeypatch.setattr(
        papers.S.polite_http, "fetch", lambda url, **kw: (fixtures / next(bodies)).read_bytes()
    )
    records, (c,) = sources.run_queries([papers.Arxiv()], ["federated poisoning zzqqx"], limit=5)
    assert [r.match for _, r in records] == ["relaxed", "relaxed"]
    assert c.line() == "arxiv: relaxed, 1 queries, 2 hits, 2 of them lacking one word of the query"


def test_an_epo_sign_in_refused_with_400_is_not_the_querys_fault(monkeypatch):
    monkeypatch.setenv("EPO_OPS_KEY", "k")
    monkeypatch.setenv("EPO_OPS_SECRET", "s")
    monkeypatch.setattr(patents.Epo, "_token", None)
    asked: list = []

    def post(url, fields, headers=None):
        asked.append(url)
        raise http.SourceError("http 400 from ops.epo.org", status=400)

    monkeypatch.setattr(patents.http, "post_form", post)
    _, (c,) = sources.run_queries([patents.Epo()], ["a", "b", "c"], limit=5)
    assert (c.status, c.queries, len(asked)) == ("failed", 1, 1)


def test_get_follows_a_cross_host_redirect_without_sending_the_key():
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    seen: list[tuple[str, str | None]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/robots.txt":
                self.send_response(404)
                self.end_headers()
                return
            seen.append((self.headers["Host"], self.headers.get("x-api-key")))
            if self.path == "/start":
                self.send_response(302)
                self.send_header("Location", f"http://127.0.0.1:{port}/end")
                self.end_headers()
                return
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"done")

        def log_message(self, format, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        body = http.get(f"http://localhost:{port}/start", {"x-api-key": "K"})
    finally:
        server.shutdown()
        server.server_close()
    assert body == b"done"
    assert seen == [(f"localhost:{port}", "K"), (f"127.0.0.1:{port}", None)]
