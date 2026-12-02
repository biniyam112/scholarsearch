"""Offline tests for the T10 latency command: summary maths, request shape and the recorded structure."""

from __future__ import annotations

from scholarsearch.bench import autocomplete_latency as al


class _FakeES:
    """Answers every search with five titles after a fixed pretend delay; records how it was called."""

    def __init__(self, took: float = 7.0):
        self.calls: list[dict] = []
        self.took = took

    def search(self, index, request_cache=None, **body):
        self.calls.append({"index": index, "request_cache": request_cache, "size": body.get("size")})
        hits = [{"_id": f"2401.{i:05d}", "_source": {"title": f"Attention paper {i}", "year": 2024}} for i in range(8)]
        return {"took": self.took, "hits": {"hits": hits}}


def test_summarize_gives_p50_p95_max():
    s = al.summarize([float(i) for i in range(1, 101)])
    assert s == {"n": 100, "p50_ms": 50.5, "p95_ms": 95.0, "max_ms": 100.0}


def test_measure_records_every_prefix_length_and_turns_the_cache_off():
    es = _FakeES()
    out = al.measure(es, index="papers", repeats=2)
    assert set(out["client_latency_ms_by_prefix_length"]) == {1, 2, 3}
    for n in (1, 2, 3):
        assert out["client_latency_ms_by_prefix_length"][n]["n"] == 2 * len(al.PREFIXES[n])
        assert out["server_took_ms_by_prefix_length"][n]["p50_ms"] == 7.0
    # every measured request bypassed the shard request cache (the last two calls are the 'atten' check)
    measured = es.calls[:-2]
    assert len(measured) > 2 * sum(len(g) for g in al.PREFIXES.values())
    assert all(c["request_cache"] is False for c in measured)
    assert out["atten"]["titles_returned"] == 5 and out["request_cache"] is False
    assert out["meets_target_overall_p50"] is True        # a fake that answers instantly meets p50 < 100 ms


def test_main_writes_the_result_file_and_exit_code_follows_the_flag(tmp_path, monkeypatch, capsys):
    es = _FakeES()
    monkeypatch.setattr("scholarsearch.config.get_client", lambda *a, **k: type("C", (), {"options": lambda self, **kw: es})())
    monkeypatch.setattr("scholarsearch.config.get_settings", lambda *a, **k: type("S", (), {"index_alias": "papers"})())
    monkeypatch.setattr(al.envinfo, "cluster_env", lambda es: {"es_version": "9.x", "heap_max_bytes": [1073741824]})
    monkeypatch.setattr(al.envinfo, "index_env", lambda es, index: {"index": index, "docs": 1234, "shards": 3})
    assert al.main(["--repeats", "1", "--out-dir", str(tmp_path)]) == 0
    written = tmp_path / "papers-1234docs.json"
    assert written.exists()
    assert "target met" in capsys.readouterr().out
    # a miss only fails the command when asked to
    monkeypatch.setattr(al, "TARGET_MS", 0)
    assert al.main(["--repeats", "1", "--out-dir", str(tmp_path), "--name", "x"]) == 0
    assert al.main(["--repeats", "1", "--out-dir", str(tmp_path), "--name", "y", "--fail-if-missed"]) == 1
