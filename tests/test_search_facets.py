"""Facet counts attached to keyword and hybrid search results (T09, closes the #9 gap)."""

from __future__ import annotations

from scholarsearch.models import Filters
from scholarsearch.search import _common, hybrid, keyword
from scholarsearch.search.facets import facet_aggs

AGGS = {
    "groups": {"buckets": [{"key": "cs", "doc_count": 7}]},
    "primary_category": {"buckets": [{"key": "cs.CL", "doc_count": 5}]},
    "authors": {"buckets": [{"key": "Ada Example", "doc_count": 2}]},
    "year": {"buckets": [{"key": 2024.0, "doc_count": 7}]},
}
FACETS = {"groups": [("cs", 7)], "primary_category": [("cs.CL", 5)],
          "authors": [("Ada Example", 2)], "year": [("2024", 7)]}


def _hit(i):
    return {"_id": i, "_score": 1.0, "_source": {"arxiv_id": i, "title": f"T{i}", "year": 2024}}


def test_default_keyword_body_unchanged_and_opt_in_adds_aggs():
    assert "aggs" not in keyword.build_keyword_query("llm", Filters())
    body = keyword.build_keyword_query("llm", Filters(groups=["cs"]), with_facets=True)
    assert body["aggs"] == facet_aggs()
    # facets are computed under the same filters as the hits
    assert body["query"]["bool"]["filter"] == [{"terms": {"groups": ["cs"]}}]


def test_parse_response_fills_facets_only_when_present():
    base = {"took": 3, "hits": {"total": {"value": 1}, "hits": [_hit("a")]}}
    assert _common.parse_response(base).facets is None
    assert _common.parse_response({**base, "aggregations": AGGS}).facets == FACETS


class _FakeES:
    def __init__(self):
        self.calls = []

    def search(self, index, **body):
        self.calls.append(body)
        return {"took": 2, "hits": {"total": {"value": 1}, "hits": [_hit("a")]}, "aggregations": AGGS}

    def msearch(self, index, searches):
        self.calls.append(searches)
        return {"responses": [
            {"took": 2, "hits": {"hits": [_hit("a"), _hit("b")]}, "aggregations": AGGS},
            {"took": 3, "hits": {"hits": [_hit("b"), _hit("c")]}},
        ]}


def test_keyword_search_returns_facets(monkeypatch):
    es = _FakeES()
    r = keyword.keyword_search(es, "llm", Filters(), size=5)
    assert "aggs" in es.calls[0] and r.facets == FACETS


def test_hybrid_search_takes_facets_from_keyword_half(monkeypatch):
    monkeypatch.setattr(hybrid, "embed_query", lambda q: [0.0] * 384)
    es = _FakeES()
    r = hybrid.hybrid_search(es, "llm", Filters(), size=3)
    kw_body, knn_body = es.calls[0][1], es.calls[0][3]
    assert "aggs" in kw_body and "aggs" not in knn_body
    assert r.facets == FACETS
    assert [h.arxiv_id for h in r.hits][0] == "b"     # in both lists -> highest RRF score
