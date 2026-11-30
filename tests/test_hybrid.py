"""Hybrid search / RRF tests (T15). RRF on hand-made lists, plus the _msearch
wiring via a fake ES client (embedder + knn builder monkeypatched)."""

import pytest

from scholarsearch.models import Filters, SearchResponse
from scholarsearch.search import search
from scholarsearch.search import hybrid as H


# --- reciprocal rank fusion (pure) ---


def test_rrf_on_hand_made_lists():
    a = ["d1", "d2", "d3"]
    b = ["d2", "d3", "d4"]
    fused = H.reciprocal_rank_fusion([a, b], k=60)
    order = [doc for doc, _ in fused]
    # d2 and d3 appear in both lists near the top, so they outrank d1/d4.
    assert order == ["d2", "d3", "d1", "d4"]
    scores = dict(fused)
    assert scores["d2"] == pytest.approx(1 / 61 + 1 / 62)  # B rank1 + A rank2
    assert scores["d1"] == pytest.approx(1 / 61)  # only in A, rank1


def test_rrf_missing_doc_contributes_nothing():
    fused = dict(H.reciprocal_rank_fusion([["x"], ["y"]], k=60))
    assert fused["x"] == pytest.approx(1 / 61)
    assert fused["y"] == pytest.approx(1 / 61)


def test_rrf_empty():
    assert H.reciprocal_rank_fusion([[], []]) == []


# --- hybrid_search wiring ---


def _hit(aid, highlight=None):
    h = {
        "_id": aid,
        "_score": 1.0,
        "_source": {"arxiv_id": aid, "title": aid, "authors": [], "year": 2023, "primary_category": "cs.LG"},
    }
    if highlight:
        h["highlight"] = {"abstract": [highlight]}
    return h


class FakeES:
    def __init__(self, responses):
        self.responses = responses
        self.last_call = None

    def msearch(self, index=None, searches=None):
        self.last_call = {"index": index, "searches": searches}
        return {"responses": self.responses}


@pytest.fixture
def patched(monkeypatch):
    monkeypatch.setattr(H, "embed_query", lambda text: [0.1] * 384)
    monkeypatch.setattr(H, "build_knn_query", lambda qv, f, k=10, num_candidates=100: {"knn": {}})


def test_hybrid_search_fuses_two_lists(patched):
    kw_resp = {"took": 4, "hits": {"hits": [_hit("d1", "kw snippet 1"), _hit("d2", "kw snippet 2")]}}
    knn_resp = {"took": 6, "hits": {"hits": [_hit("d2"), _hit("d3")]}}
    es = FakeES([kw_resp, knn_resp])

    r = H.hybrid_search(es, "llm", Filters(only_embedded=True), size=10)
    assert isinstance(r, SearchResponse)
    # d2 is in both lists -> top; then d1 (kw rank1), then d3 (knn rank2)
    assert [h.arxiv_id for h in r.hits] == ["d2", "d1", "d3"]
    assert r.hits[0].score == pytest.approx(1 / 61 + 1 / 62)
    # snippet comes from the keyword hit when present
    assert r.hits[0].snippet == "kw snippet 2"
    assert r.hits[2].snippet is None  # d3 only in knn, no highlight
    assert r.total == 3
    assert r.took_ms == 10.0  # 4 + 6
    # one _msearch with two header/body pairs
    assert len(es.last_call["searches"]) == 4


def test_dispatch_hybrid_mode(patched):
    kw_resp = {"took": 1, "hits": {"hits": [_hit("a")]}}
    knn_resp = {"took": 1, "hits": {"hits": [_hit("a")]}}
    r = search(es=FakeES([kw_resp, knn_resp]), q="rl", mode="hybrid", filters=Filters())
    assert isinstance(r, SearchResponse) and r.hits[0].arxiv_id == "a"
