"""Shared paper retrieval: OpenAlex, Semantic Scholar, arXiv."""

from __future__ import annotations

import json
import urllib.parse

import pytest
from conftest import ROOT, SCHOLARLY_SCRIPT, _load

FIX = ROOT / "tests" / "fixtures" / "heuresis"
s = _load("scholarly", SCHOLARLY_SCRIPT)


def fake(body: bytes, seen: list):
    def fetch(url, headers):
        seen.append((url, headers))
        return body

    return fetch


def test_reconstruct_abstract_orders_words_by_position():
    assert s.reconstruct_abstract({"world": [1], "hello": [0], "again": [2]}) == "hello world again"
    assert s.reconstruct_abstract(None) == ""


def test_openalex_search_uses_title_and_abstract_filter_and_key():
    seen: list = []
    body = (FIX / "openalex_works.json").read_bytes()
    out = s.openalex_search("federated agents", api_key="K", fetch=fake(body, seen))
    url, _ = seen[0]
    assert "filter=title_and_abstract.search:federated%20agents" in url
    assert "api_key=K" in url
    assert out and set(out[0]) == {"title", "url", "source", "date", "text", "evidence_url", "doi"}
    assert out[0]["source"] == "openalex"
    assert out[0]["evidence_url"].startswith("https://api.openalex.org/works/")


def test_openalex_semantic_mode_uses_search_semantic():
    seen: list = []
    s.openalex_search("q", semantic=True, fetch=fake(b'{"results": []}', seen))
    assert "search.semantic=q" in seen[0][0]


def test_s2_search_sends_key_header():
    seen: list = []
    body = (FIX / "s2_search.json").read_bytes()
    out = s.s2_search("federated agents", api_key="S", fetch=fake(body, seen))
    assert seen[0][1]["x-api-key"] == "S"
    assert out[0]["doi"] == "10.1234/fa.2025"
    assert out[0]["source"] == "semantic_scholar"


def test_arxiv_search_parses_atom():
    seen: list = []
    body = (FIX / "arxiv_query.xml").read_bytes()
    out = s.arxiv_search("federated learning", fetch=fake(body, seen))
    assert seen[0][0].startswith("https://export.arxiv.org/api/query?search_query=all:")
    assert out and out[0]["source"] == "arxiv"
    assert out[0]["evidence_url"].startswith("https://export.arxiv.org/api/query?id_list=")


def arxiv_queries(query: str, *bodies: str) -> tuple[list[str], list[dict]]:
    """The search_query of each request one search sends, when arXiv answers with BODIES in turn."""
    urls: list[str] = []
    answers = iter(bodies or ("arxiv_words.xml",))

    def fetch(url, headers):
        urls.append(url)
        return (FIX / next(answers)).read_bytes()

    out = s.arxiv_search(query, fetch=fetch)
    for url in urls:
        params = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
        assert (params["sortBy"], params["sortOrder"]) == ("relevance", "descending")
    return [
        dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))["search_query"]
        for url in urls
    ], out


@pytest.mark.parametrize(
    ("query", "sent"),
    [
        ("federated poisoning benchmark", "all:federated AND all:poisoning AND all:benchmark"),
        # arXiv does not index these words, so one of them under AND returns nothing.
        ("compliance as code for the evidence", "all:compliance AND all:code AND all:evidence"),
        ("attack and defense or detection", "all:attack AND all:defense AND all:detection"),
        ('"split learning" privacy', 'all:"split learning" AND all:privacy'),
        ("\u201csplit  learning\u201d privacy", 'all:"split learning" AND all:privacy'),
        ("human-in-the-loop review", 'all:"human-in-the-loop" AND all:review'),
        ("ISO/IEC 42001", "all:ISO AND all:IEC AND all:42001"),
        ("FedAvg: (robust) GPT-4.1?", 'all:FedAvg AND all:robust AND all:"GPT-4.1"'),
        ("Alzheimer\u2019s MRI.", "all:Alzheimer's AND all:MRI"),
        ('5" screen \\ [x] ~ ^2 *', "all:5 AND all:screen AND all:x AND all:2"),
        ("ti:poisoning au:del_maestro", "ti:poisoning AND au:del_maestro"),
        ('Ti:"split learning" cat:cs.LG', 'ti:"split learning" AND cat:cs.LG'),
        ("au:will graphs", "au:will AND all:graphs"),
        ("cat:hep-th strings", "cat:hep-th AND all:strings"),
        ("Erdo\u030bs graphs", "all:Erd\u0151s AND all:graphs"),
        ("\u8054\u90a6 learning", "all:\u8054\u90a6 AND all:learning"),
        ("agents agents audit", "all:agents AND all:audit"),
        # The caller's own arXiv syntax goes out as written.
        ("(LoRA OR adapter) AND federated", "(LoRA OR adapter) AND federated"),
        ("LoRA ANDNOT federated", "LoRA ANDNOT federated"),
        ("LoRA NOT federated", "LoRA NOT federated"),
        (
            "LoRA AND submittedDate:[202401010000 TO 202402010000]",
            "LoRA AND submittedDate:[202401010000 TO 202402010000]",
        ),
        ('"LoRA OR adapter" federated', 'all:"LoRA OR adapter" AND all:federated'),
    ],
)
def test_arxiv_search_asks_for_every_word_not_the_exact_phrase(query: str, sent: str):
    queries, out = arxiv_queries(query)
    assert queries == [sent]
    assert [r["source"] for r in out] == ["arxiv", "arxiv"]


def test_arxiv_search_leaves_one_word_out_when_no_paper_has_them_all(capsys):
    queries, out = arxiv_queries(
        "a federated poisoning zzqqx", "arxiv_no_match.xml", "arxiv_words.xml"
    )
    assert queries == [
        "all:federated AND all:poisoning AND all:zzqqx",
        "(all:poisoning AND all:zzqqx) OR (all:federated AND all:zzqqx)"
        " OR (all:federated AND all:poisoning)",
    ]
    assert len(out) == 2
    assert "one word left out" in capsys.readouterr().err


def test_arxiv_search_never_leaves_out_a_phrase_or_a_field_term():
    queries, _ = arxiv_queries(
        'ti:attack "split learning" zzqqx', "arxiv_no_match.xml", "arxiv_no_match.xml"
    )
    assert queries[1:] == ['(ti:attack AND all:"split learning")']


@pytest.mark.parametrize(
    "query",
    [
        "federated zzqqx",  # one word fewer is a search for one word
        'ti:attack au:nobody "split learning"',
        "LoRA NOT federated",
        " ".join(f"w{i}" for i in range(s.ARXIV_RELAX_MAX + 1)),  # the URL would be too long
    ],
)
def test_arxiv_search_reports_nothing_found_after_one_request(query: str):
    queries, out = arxiv_queries(query, "arxiv_no_match.xml")
    assert len(queries) == 1 and out == []


@pytest.mark.parametrize("query", ["", "   ", '""', "?! -- _", "to be or not to be"])
def test_arxiv_search_refuses_a_query_with_no_word_to_search_for(query: str):
    seen: list = []
    with pytest.raises(s.ScholarlyError, match="no word"):
        s.arxiv_search(query, fetch=fake(b"", seen))
    assert seen == []


def test_malformed_json_raises_scholarly_error():
    with pytest.raises(s.ScholarlyError):
        s.openalex_search("q", fetch=fake(b"<html>", []))


def test_cli_prints_json_lines(capsys, monkeypatch):
    monkeypatch.setattr(s, "_get", lambda url, headers: (FIX / "openalex_works.json").read_bytes())
    assert s.main(["openalex", "federated agents", "--limit", "2"]) == 0
    lines = capsys.readouterr().out.strip().splitlines()
    assert all(json.loads(line)["source"] == "openalex" for line in lines)


@pytest.mark.parametrize("semantic", [False, True])
def test_openalex_search_strips_commas_from_the_query(semantic: bool):
    seen: list = []
    s.openalex_search("agents, federated,  audit", semantic=semantic, fetch=fake(b"{}", seen))
    params = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(seen[0][0]).query))
    value = params["search.semantic"] if semantic else params["filter"]
    assert value.removeprefix("title_and_abstract.search:") == "agents federated audit"


def test_arxiv_lookup_resolves_ids_in_one_request():
    seen: list = []
    body = (FIX / "arxiv_query.xml").read_bytes()
    out = s.arxiv_lookup(["2401.00001", " 2402.00002 "], fetch=fake(body, seen))
    assert len(seen) == 1
    assert seen[0][0].startswith("https://export.arxiv.org/api/query?id_list=2401.00001,2402.00002")
    assert set(out[0]) == {"id", "title", "authors", "year", "abstract"}
    assert out[0]["authors"] and out[0]["year"].isdigit()


def test_crossref_lookup_reads_title_authors_year_and_venue():
    seen: list = []
    body = json.dumps(
        {
            "message": {
                "title": ["A  Title"],
                "author": [{"given": "Ada", "family": "Lovelace"}],
                "issued": {"date-parts": [[2021, 3]]},
                "container-title": ["Journal"],
            }
        }
    ).encode()
    out = s.crossref_lookup(
        "https://doi.org/10.1/x y", mailto="me@example.org", fetch=fake(body, seen)
    )
    assert seen[0][0] == "https://api.crossref.org/works/10.1/x%20y?mailto=me%40example.org"
    assert out == {
        "doi": "10.1/x y",
        "title": "A Title",
        "authors": ["Ada Lovelace"],
        "year": "2021",
        "venue": "Journal",
    }
    with pytest.raises(s.ScholarlyError):
        s.crossref_lookup("10.1/x", fetch=fake(b"{}", []))


def test_cli_arxiv_id_and_crossref(capsys, monkeypatch):
    body = (FIX / "arxiv_query.xml").read_bytes()
    monkeypatch.setattr(s, "_get", lambda url, headers: body)
    assert s.main(["arxiv-id", "2401.00001"]) == 0
    assert json.loads(capsys.readouterr().out.splitlines()[0])["id"]
