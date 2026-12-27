"""Pool: merge scout outputs, dedupe, cap per source, number records."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from heuresis import pool


def scout(path: Path, group: str, records: list[dict], coverage: list[dict], queries: list[str]):
    path.write_text(
        json.dumps({"group": group, "queries": queries, "records": records, "coverage": coverage})
    )
    return path


def rec(url, source="openalex", doi=""):
    return {"title": url, "url": url, "source": source, "kind": "paper", "doi": doi}


def test_normalize_url_drops_scheme_www_slash_and_tracking():
    assert (
        pool.normalize_url("https://www.Example.com/a/?utm_source=x&id=2") == "example.com/a?id=2"
    )


def test_normalize_url_keeps_lookalike_params_and_ignores_order():
    assert pool.normalize_url("https://a.example/p?reference=1") != pool.normalize_url(
        "https://a.example/p?reference=2"
    )
    assert pool.normalize_url("https://a.example/p?b=2&a=1&ref=x") == pool.normalize_url(
        "https://a.example/p?a=1&b=2"
    )


def test_normalize_url_reads_every_version_of_an_arxiv_paper_as_one():
    plain = pool.normalize_url("https://arxiv.org/abs/2502.03801")
    assert pool.normalize_url("http://arxiv.org/abs/2502.03801v12") == plain
    assert pool.normalize_url("https://arxiv.org/abs/hep-th/9901001v2").endswith("/9901001")
    assert pool.normalize_url("https://a.example/abs/v2") == "a.example/abs/v2"
    assert pool.normalize_url("https://a.example/abs/1v2") == "a.example/abs/1v2"


def test_build_dedupes_by_url_and_doi_and_caps(tmp_path: Path):
    many = [rec(f"https://a.example/{i}") for i in range(15)]
    a = scout(
        tmp_path / "scout-papers.json",
        "papers",
        [
            rec("https://a.example/0"),
            rec("http://www.a.example/0/"),
            *many,
            rec("https://b.example/x", "arxiv", doi="10.1/x"),
            rec("https://c.example/y", "semantic_scholar", doi="10.1/X"),
        ],
        [{"source": "openalex", "status": "ok", "queries": 2, "hits": 15}],
        ["q1", "q2"],
    )
    out = pool.build([a])
    urls = [r["url"] for r in out["records"]]
    assert urls.count("https://a.example/0") == 1
    assert "http://www.a.example/0/" not in urls
    assert len([u for u in urls if "a.example" in u]) == pool.PER_SOURCE_CAP
    assert len([r for r in out["records"] if r["doi"].lower() == "10.1/x"]) == 1
    assert [r["ref"] for r in out["records"]] == [f"r{i}" for i in range(1, len(urls) + 1)]
    assert out["queries"] == {"papers": ["q1", "q2"]}
    assert out["coverage"][0]["source"] == "openalex"


def test_build_accumulates_queries_for_a_repeated_group(tmp_path: Path):
    a = scout(tmp_path / "a.json", "papers", [], [], ["q1"])
    b = scout(tmp_path / "b.json", "papers", [], [], ["q2"])
    assert pool.build([a, b])["queries"] == {"papers": ["q1", "q2"]}


def test_cap_takes_records_round_robin_across_a_sources_queries(tmp_path: Path):
    records = [
        {**rec(f"https://{q}.example/{i}"), "query": q}
        for q in ("q1", "q2", "q3", "q4")
        for i in range(8)
    ]
    path = scout(tmp_path / "scout-papers.json", "papers", records, [], ["q1", "q2", "q3", "q4"])
    out = pool.build([path])
    hosts = [r["url"].split("/")[2] for r in out["records"]]
    assert len(hosts) == pool.PER_SOURCE_CAP
    counts = {q: hosts.count(f"{q}.example") for q in ("q1", "q2", "q3", "q4")}
    assert counts == {"q1": 3, "q2": 3, "q3": 2, "q4": 2}
    assert "query" not in out["records"][0]


def pooled(tmp_path: Path, *records: dict) -> list[dict]:
    path = scout(tmp_path / "scout-papers.json", "papers", list(records), [], [])
    return pool.build([path])["records"]


def test_the_fuller_of_two_records_with_one_address_is_kept_whole_in_the_first_ones_place(
    tmp_path: Path,
):
    thin = {**rec("https://a.example/1"), "text": "one line", "evidence_url": "https://a.example/t"}
    full = {
        **rec("http://www.a.example/1/", "web"),
        "text": "one line and the rest of the abstract",
        "evidence_url": "https://a.example/f",
    }
    other = rec("https://b.example/2")
    out = pooled(tmp_path, thin, other, full)
    assert [(r["ref"], r["source"], r["text"]) for r in out] == [
        ("r1", "web", full["text"]),
        ("r2", "openalex", ""),
    ]
    assert out[0]["evidence_url"] == full["evidence_url"]  # verify checks the quote against this
    assert [r["text"] for r in pooled(tmp_path, full, other, thin)] == [full["text"], ""]


def test_padding_is_not_fuller_text_and_a_tie_keeps_the_first(tmp_path: Path):
    first = {**rec("https://a.example/1"), "text": "same text"}
    padded = {**rec("https://a.example/1", "arxiv"), "text": "same   text      "}
    assert [r["source"] for r in pooled(tmp_path, first, padded)] == ["openalex"]


def test_a_fuller_text_past_the_cap_still_replaces_the_thin_one(tmp_path: Path):
    many = [rec(f"https://a.example/{i}") for i in range(pool.PER_SOURCE_CAP + 5)]
    full = {**rec("https://a.example/0"), "text": "the whole abstract"}
    out = pooled(tmp_path, *many, full)
    assert len(out) == pool.PER_SOURCE_CAP
    assert (out[0]["url"], out[0]["text"]) == (full["url"], full["text"])


def test_a_record_whose_source_is_full_gives_way_to_the_same_paper_elsewhere(tmp_path: Path):
    many = [rec(f"https://a.example/{i}") for i in range(pool.PER_SOURCE_CAP)]
    capped = {**rec("https://a.example/x", doi="10.1/x"), "text": "the longer text"}
    twin = {**rec("https://s.example/x", "semantic_scholar", doi="10.1/X"), "text": "shorter"}
    out = pooled(tmp_path, *many, capped, twin)
    assert [r["source"] for r in out].count("openalex") == pool.PER_SOURCE_CAP
    assert out[-1]["url"] == twin["url"]


def test_a_record_sharing_an_address_with_two_others_joins_all_three(tmp_path: Path):
    a, b = rec("https://a.example/1"), rec("https://b.example/2", "arxiv", doi="10.1/x")
    bridge = {**rec("https://a.example/1", "semantic_scholar", doi="10.1/x"), "text": "abstract"}
    out = pooled(tmp_path, a, b, bridge, {**b, "text": "thin"})
    assert [(r["ref"], r["source"]) for r in out] == [("r1", "semantic_scholar")]


def cov(source: str, status: str, queries: int = 3, hits: int = 0) -> dict:
    return {"source": source, "status": status, "queries": queries, "hits": hits, "note": ""}


@pytest.mark.parametrize(
    ("lines", "suspects"),
    [
        ([cov("openalex", "ok", 3, 9), cov("arxiv", "empty")], ["arxiv"]),
        ([cov("openalex", "empty"), cov("arxiv", "ok", 3, 2)], ["openalex"]),
        ([cov("openalex", "empty"), cov("arxiv", "empty")], []),  # nobody found a paper
        ([cov("openalex", "failed"), cov("arxiv", "empty")], []),
        ([cov("openalex", "ok", 3, 9), cov("arxiv", "failed")], []),
        ([cov("openalex", "ok", 3, 9), cov("arxiv", "skipped", 0)], []),
        ([cov("openalex", "ok", 3, 9), cov("epo", "empty")], []),  # not a paper source
        ([cov("github", "ok", 3, 9), cov("arxiv", "empty")], []),
    ],
)
def test_a_paper_source_empty_while_another_found_papers_is_suspect(
    tmp_path: Path, lines: list[dict], suspects: list[str]
):
    out = pool.build([scout(tmp_path / "scout-papers.json", "papers", [], lines, [])])["coverage"]
    assert [c["source"] for c in out if c["status"] == "suspect"] == suspects
    assert [c["source"] for c in out if "looks broken" in c["note"]] == suspects
    assert [c["source"] for c in out] == [c["source"] for c in lines]
