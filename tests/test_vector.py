"""Vector search tests (T14). Query building, recall helper, dispatch, and the
tuning harness — all with a fake ES client and a monkeypatched embedder."""

from scholarsearch.models import Filters, SearchResponse
from scholarsearch.search import search
from scholarsearch.search import vector as V
from scholarsearch.search import knn_tuning as KT


class FakeES:
    def __init__(self, response):
        self.response = response
        self.last_call = None

    def search(self, index=None, **kwargs):
        self.last_call = {"index": index, **kwargs}
        return self.response


def _resp(ids):
    return {
        "took": 3,
        "hits": {
            "total": {"value": len(ids)},
            "hits": [
                {"_id": i, "_score": 1.0, "_source": {"arxiv_id": i, "title": i, "authors": [], "year": 2023, "primary_category": "cs.LG"}}
                for i in ids
            ],
        },
    }


# --- query building (DESIGN §7.2) ---


def test_knn_query_shape_and_filter():
    body = V.build_knn_query([0.1, 0.2], Filters(only_embedded=True), k=10, num_candidates=200)
    knn = body["knn"]
    assert knn["field"] == "embedding"
    assert knn["query_vector"] == [0.1, 0.2]
    assert knn["k"] == 10 and knn["num_candidates"] == 200
    assert knn["filter"] == [{"term": {"has_embedding": True}}]
    assert body["_source"]["excludes"] == ["title_suggest"]
    assert body["size"] == 10


def test_num_candidates_raised_to_at_least_k():
    body = V.build_knn_query([0.0], Filters(), k=10, num_candidates=5)
    assert body["knn"]["num_candidates"] == 10


def test_exact_query_uses_dotproduct_script():
    body = V.build_exact_query([0.1, 0.2], Filters(groups=["cs"]), size=10)
    ss = body["query"]["script_score"]
    assert "dotProduct(params.qv, 'embedding')" in ss["script"]["source"]
    assert ss["script"]["params"]["qv"] == [0.1, 0.2]
    assert ss["query"]["bool"]["filter"] == [{"terms": {"groups": ["cs"]}}]


def test_recall_at_k():
    assert V.recall_at_k(["a", "b", "c"], ["a", "b", "c"], k=3) == 1.0
    assert V.recall_at_k(["a", "x", "y"], ["a", "b", "c"], k=3) == 1 / 3
    assert V.recall_at_k([], [], k=10) == 1.0


# --- vector_search + dispatch (embedder monkeypatched) ---


def test_vector_search_embeds_and_runs(monkeypatch):
    monkeypatch.setattr(V, "embed_query", lambda text: [0.5] * 384)
    es = FakeES(_resp(["p1", "p2"]))
    r = V.vector_search(es, "llm", Filters(only_embedded=True), size=10)
    assert isinstance(r, SearchResponse)
    assert es.last_call["knn"]["query_vector"] == [0.5] * 384
    assert r.hits[0].arxiv_id == "p1"


def test_dispatch_vector_mode(monkeypatch):
    monkeypatch.setattr(V, "embed_query", lambda text: [0.1] * 384)
    r = search(es=FakeES(_resp(["x"])), q="rl", mode="vector", filters=Filters())
    assert isinstance(r, SearchResponse) and r.hits[0].arxiv_id == "x"


# --- tuning harness ---


def test_tune_computes_rows(monkeypatch, tmp_path):
    monkeypatch.setattr(KT, "embed_query", lambda text: [0.1] * 384)
    ids = [f"q{i}" for i in range(10)]
    es = FakeES(_resp(ids))  # exact and knn return the same -> recall 1.0
    rows = KT.tune(es, queries=["a", "b"], candidates=[50, 100], k=10)
    assert [r["num_candidates"] for r in rows] == [50, 100]
    assert all(r["recall_at_10"] == 1.0 for r in rows)
    out = KT.write_csv(rows, tmp_path / "knn_tuning.csv")
    assert out.exists() and "num_candidates" in out.read_text()
