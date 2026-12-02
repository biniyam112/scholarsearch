"""Tests for building papers-vN and the zero-downtime alias swap (T13)."""

from __future__ import annotations

import threading
import time

from scholarsearch.bench.loadgen import Record
from scholarsearch.ingest import build_version as bv


def _facts(docs, embedded=0, vec=True):
    return {"docs": docs, "embedded": embedded, "has_vector_field": vec}


def test_verify_accepts_same_corpus_with_vectors():
    assert bv.verify_new_index(_facts(3_000_000), _facts(3_000_000, 299_800), 300_000) == []


def test_verify_blocks_bad_builds():
    assert bv.verify_new_index(_facts(100), _facts(0), None) == ["new index is empty"]
    p = bv.verify_new_index(_facts(3_000_000), _facts(2_900_000, 300_000), 300_000)
    assert p and "doc count changed" in p[0]
    assert "no document has an embedding" in bv.verify_new_index(_facts(10), _facts(10, 0), 300_000)
    p = bv.verify_new_index(_facts(10), _facts(10, 250_000, vec=False), 300_000)
    assert any("embedded docs" in x for x in p) and any("dense_vector" in x for x in p)


def test_verify_without_embeddings_ignores_vector_checks():
    assert bv.verify_new_index(_facts(10), _facts(10, 0, vec=False), None) == []


def test_parse_field_disk_usage():
    resp = {"papers-v2": {"store_size_in_bytes": 5000, "fields": {
        "embedding": {"total_in_bytes": 1200, "knn_vectors_in_bytes": 1100},
        "title": {"total_in_bytes": 300, "inverted_index": {"total_in_bytes": 250}},
        "title.exact": {"total_in_bytes": 90, "inverted_index": {"total_in_bytes": 80}},
        "abstract": {"total_in_bytes": 2000},
    }}}
    out = bv.parse_field_disk_usage(resp, "papers-v2", ["embedding", "title"])
    assert out["total_bytes"] == 5000
    assert out["embedding"]["embedding"]["knn_vectors_bytes"] == 1100
    assert set(out["title"]) == {"title", "title.exact"}
    assert out["title"]["title"]["inverted_index_bytes"] == 250


def test_summarize_swap_splits_at_swap_time():
    recs = [Record(1.0, "keyword", 5, True), Record(2.0, "keyword", 5, True),
            Record(3.0, "filtered", 5, False, "NotFoundError(404)"), Record(4.0, "keyword", 5, True)]
    s = bv.summarize_swap(recs, t_swap=2.5)
    assert (s["requests_before"], s["requests_after"], s["failed_before"], s["failed_after"]) == (2, 2, 0, 1)
    assert s["errors"] == ["NotFoundError(404)"]


class _AliasES:
    """Fake cluster: searches on the alias always succeed; swap is atomic."""

    def __init__(self):
        self.target = "papers-v1"
        self.lock = threading.Lock()

    def options(self, **kw):
        return self

    @property
    def indices(self):
        return self

    def exists_alias(self, name):
        return True

    def get_alias(self, name):
        return {self.target: {}}

    def update_aliases(self, actions):
        with self.lock:
            self.target = actions[-1]["add"]["index"]

    def search(self, index, **kw):
        time.sleep(0.002)
        with self.lock:
            return {"hits": {"total": {"value": 1}, "hits": [{"_index": self.target}]}}


def test_swap_under_load_with_fake_cluster():
    es = _AliasES()
    out = bv.swap_under_load(es, "papers-v2", "papers", clients=2, before_s=0.2, after_s=0.2)
    assert out["previous"] == ["papers-v1"] and out["served_by_after"] == ["papers-v2"]
    assert out["failed_before"] == out["failed_after"] == 0
    assert out["requests_before"] > 0 and out["requests_after"] > 0


def test_summarize_windows_flags_thin_traffic():
    from scholarsearch.bench.loadgen import Record

    recs = [Record(t=float(i), kind="keyword", latency_ms=10.0, ok=True) for i in range(0, 90)]
    recs.append(Record(t=45.0, kind="keyword", latency_ms=10.0, ok=False, error="ConnectionTimeout"))
    s = bv.summarize_windows(recs, swap_times=[30.0, 60.0], min_requests=25)
    assert [w["requests"] for w in s["windows"]] == [30, 31, 30] and s["total_failed"] == 1
    assert s["windows"][1]["failed"] == 1 and s["errors"] == ["ConnectionTimeout"] and s["enough_traffic"]
    assert s["windows"][0]["p50_ms"] == 10.0 and s["windows"][0]["max_ms"] == 10.0   # latency is carried per window
    assert not bv.summarize_windows(recs, [30.0, 60.0], min_requests=40)["enough_traffic"]   # too few per window


def test_swap_cycles_with_fake_cluster():
    es = _AliasES()
    out = bv.swap_cycles(es, ["papers-v1", "papers-v2"], "papers", clients=2, window_s=0.3, min_requests=1)
    assert [sw["to"] for sw in out["swaps"]] == ["papers-v1", "papers-v2"]
    assert all(sw["swapped_ok"] for sw in out["swaps"]) and out["total_failed"] == 0
    assert len(out["windows"]) == 3 and out["enough_traffic"]
