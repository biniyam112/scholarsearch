"""Tests for the benchmark harness (T16): stats, query mix, load generator, health poller."""

from __future__ import annotations

import threading
import time

import pytest

from scholarsearch.bench import docker_ctl, health, loadgen, queries
from scholarsearch.bench.stats import latency_summary, percentile

TERMS = ["graph neural networks", "dark matter", "bert"]


# ---------------------------------------------------------------- stats

def test_percentile_nearest_rank():
    vals = list(range(1, 101))
    assert percentile(vals, 50) == 50 and percentile(vals, 95) == 95 and percentile(vals, 100) == 100
    assert percentile([7.0], 99) == 7.0 and percentile([], 50) is None


def test_latency_summary():
    s = latency_summary([10, 20, 30, 40])
    assert s["n"] == 4 and s["p50_ms"] == 20 and s["max_ms"] == 40 and s["mean_ms"] == 25
    assert latency_summary([])["p95_ms"] is None


# ---------------------------------------------------------------- query mix

def test_query_mix_is_reproducible_per_seed():
    a = [queries.QueryMix(TERMS, seed=7).next() for _ in range(1)]
    m1, m2 = queries.QueryMix(TERMS, seed=7), queries.QueryMix(TERMS, seed=7)
    assert [m1.next() for _ in range(50)] == [m2.next() for _ in range(50)]
    assert a


def test_query_mix_respects_weights():
    mix = queries.QueryMix(TERMS, weights={"keyword": 1.0}, seed=1)
    assert {mix.next().kind for _ in range(30)} == {"keyword"}
    with pytest.raises(ValueError):
        queries.QueryMix(TERMS, weights={"vector": 1.0})


def test_query_bodies():
    k = queries.keyword_body("bert")
    assert k["query"]["multi_match"]["fields"] == ["title^3", "abstract", "authors^2"]
    mix = queries.QueryMix(TERMS, weights={"filtered": 1.0}, seed=3)
    f = mix.next().body["query"]["bool"]
    assert f["must"][0]["multi_match"]["query"] in TERMS
    assert f["filter"][0]["terms"]["groups"][0] in queries.GROUPS
    a = queries.aggregation_body("bert")
    assert a["size"] == 0 and {"groups", "year"} <= set(a["aggs"])


def test_repo_terms_file():
    terms = queries.load_terms()
    assert len(terms) >= 100 and all(not t.startswith("#") for t in terms)


def test_parse_weights():
    assert queries.parse_weights("keyword=0.6, filtered=0.4") == {"keyword": 0.6, "filtered": 0.4}
    assert queries.parse_weights(None) is None


# ---------------------------------------------------------------- load generator

class FakeES:
    """Thread-safe stand-in: ~2 ms searches; fails while `self.down` is set."""

    def __init__(self):
        self.down = threading.Event()
        self.indexed = 0
        self.lock = threading.Lock()

    def options(self, **kw):
        return self

    def search(self, index, request_cache, **body):
        assert request_cache is False
        time.sleep(0.002)
        if self.down.is_set():
            raise ConnectionError("node down")
        return {"hits": {"total": {"value": 3}, "hits": []}}

    def index(self, index, id, document):
        with self.lock:
            self.indexed += 1
        return {"result": "created"}


def test_run_load_warmup_and_summary():
    cfg = loadgen.LoadConfig(index="x", clients=3, duration=0.6, warmup=0.2, trickle_rate=20, name="t")
    recs, marks = loadgen.run_load(FakeES(), cfg, terms=TERMS)
    assert recs and any(r.warmup for r in recs) and any(not r.warmup for r in recs)
    assert {r.kind for r in recs} >= {"index"}
    s = loadgen.summarize(recs, marks)
    assert s["search_all"]["failed"] == 0 and s["search_all"]["ok"] > 0
    assert s["search_all"]["throughput_per_s"] > 0
    assert 5 <= s["index"]["requests"] <= 20   # ~20 docs/s over 0.6 s measured


def test_failures_are_recorded_not_raised():
    es = FakeES()
    es.down.set()
    cfg = loadgen.LoadConfig(index="x", clients=2, duration=0.2, warmup=0.0, name="t")
    recs, marks = loadgen.run_load(es, cfg, terms=TERMS)
    s = loadgen.summarize(recs, marks)["search_all"]
    assert s["ok"] == 0 and s["failed"] > 0
    assert set(s["errors"]) == {"ConnectionError"}


def test_requests_csv_roundtrip(tmp_path):
    recs = [loadgen.Record(1.5, "keyword", 3.2, True, "", 10, False),
            loadgen.Record(2.5, "index", 9.9, False, "ConnectionError", -1, True)]
    p = tmp_path / "r.csv"
    loadgen.write_requests_csv(recs, p)
    assert loadgen.read_requests_csv(p) == recs


# ---------------------------------------------------------------- health poller

class FakeHealthES:
    def __init__(self, fail=None):
        self.fail = fail

    def options(self, **kw):
        return self

    @property
    def cluster(self):
        return self

    @property
    def cat(self):
        return self

    def health(self, timeout):
        if self.fail:
            raise self.fail
        return {"status": "yellow", "number_of_nodes": 2, "active_shards": 10, "unassigned_shards": 3,
                "initializing_shards": 1, "relocating_shards": 0, "active_shards_percent_as_number": 76.92}

    def master(self, format, h):
        return [{"node": "es02"}]


class _Err503(Exception):
    status_code = 503


def test_poll_once_ok_and_failures():
    r = health.poll_once(FakeHealthES())
    assert (r.status, r.nodes, r.unassigned, r.master, r.active_pct) == ("yellow", 2, 3, "es02", 76.9)
    red = health.poll_once(FakeHealthES(fail=_Err503()))
    assert (red.status, red.error, red.master) == ("red", health.NO_MASTER_ERROR, "")
    down = health.poll_once(FakeHealthES(fail=ConnectionError()))
    assert down.status == "unreachable" and down.error == "ConnectionError"
    assert down.master == health.UNKNOWN_MASTER   # unknown, not "no master"


def test_poller_thread_and_csv(tmp_path):
    p = health.HealthPoller(FakeHealthES(), interval=0.05)
    p.start()
    time.sleep(0.3)
    rows = p.stop()
    assert len(rows) >= 3
    health.write_csv(rows, tmp_path / "h.csv")
    assert health.read_csv(tmp_path / "h.csv") == rows


# ---------------------------------------------------------------- docker control (dry run)

def test_resize_dry_run_plans_voting_exclusions():
    acts = docker_ctl.resize(es=None, n=1, dry_run=True)
    # drain shards first, then voting exclusions, then stop (decommission order)
    assert acts[0] == "PUT _cluster/settings cluster.routing.allocation.exclude._name=es02,es03"
    assert acts[1] == "POST _cluster/voting_config_exclusions?node_names=es02,es03"
    assert acts[2].endswith("stop es02 es03")
    grow = docker_ctl.resize(es=None, n=3, dry_run=True)
    assert grow[0] == "docker start es01 es02 es03"
    assert grow[1:] == ["DELETE _cluster/voting_config_exclusions",
                        "PUT _cluster/settings cluster.routing.allocation.exclude._name=null"]
    with pytest.raises(ValueError):
        docker_ctl.resize(es=None, n=4, dry_run=True)


def test_kill_dry_run():
    assert docker_ctl.kill("es02", dry_run=True) == "docker kill es02"


class _ShardsES:
    def __init__(self, snapshots):
        self.snapshots = list(snapshots)

    @property
    def cat(self):
        return self

    def shards(self, **kw):
        return self.snapshots.pop(0) if len(self.snapshots) > 1 else self.snapshots[0]


def test_wait_drained_counts_relocating_source(monkeypatch):
    monkeypatch.setattr(docker_ctl.time, "sleep", lambda s: None)
    es = _ShardsES([
        [{"node": "es02 -> 10.0.0.1 abc es01"}, {"node": "es01"}],   # relocating away from es02
        [{"node": "es01"}, {"node": None}],                           # drained (unassigned replica ok)
    ])
    docker_ctl.wait_drained(es, ["es02"], wait_s=5)
    assert es.snapshots == [[{"node": "es01"}, {"node": None}]]
