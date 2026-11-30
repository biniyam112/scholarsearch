"""Tests for the scalability runner (T22)."""

from __future__ import annotations

import csv

import pytest

from scholarsearch.bench import plots
from scholarsearch.bench import scalability as sc


def test_index_names():
    assert sc.RunSpec("1m", 3, 1, 3).index == "bench-1m-3p1r-n3"
    assert sc.RunSpec("full", 6, 0, 1).index == "bench-full-6p0r-n1"


def test_plan_dedupes_shared_run_and_orders_by_nodes():
    runs = sc.plan(["S1", "S2", "S3"])
    names = [s.index for s, _ in runs]
    assert len(names) == len(set(names)) == 8          # 9 specs, bench-1m-3p1r-n3 shared by S1+S2
    shared = dict((s.index, g) for s, g in runs)["bench-1m-3p1r-n3"]
    assert shared == ["S1", "S2"]
    nodes = [s.nodes for s, _ in runs]
    assert nodes == sorted(nodes, reverse=True)          # shrink the cluster only at the end


def test_s3_uses_zero_replicas():
    assert all(s.replicas == 0 for s in sc.SETS["S3"])
    assert {s.nodes for s in sc.SETS["S3"]} == {1, 2, 3}


def test_ingest_cmd_uses_prod_settings_and_no_alias_swap():
    cmd = sc.ingest_cmd(sc.RunSpec("250k", 3, 1, 3), workers=4, chunk=1000)
    assert cmd[1:3] == ["-m", "scholarsearch.ingest.load"]
    for flag in ("--prod-settings", "--no-swap"):
        assert flag in cmd
    assert cmd[cmd.index("--index") + 1] == "bench-250k-3p1r-n3"
    assert cmd[cmd.index("--chunk-size") + 1] == "1000"


def test_est_disk_counts_replicas():
    assert sc.est_disk_gb(sc.RunSpec("1m", 3, 1, 3)) == 2 * sc.est_disk_gb(sc.RunSpec("1m", 3, 0, 3))


def _summary(p50):
    lat = {"p50_ms": p50, "p95_ms": p50 * 3, "p99_ms": p50 * 5}
    return {"window_s": 120.0,
            "search_all": {"throughput_per_s": 100.0, "failed": 0, "latency": lat},
            "keyword": {"latency": {"p50_ms": p50}}, "filtered": {"latency": {"p50_ms": p50}},
            "aggregation": {"latency": {"p50_ms": p50 * 2}}}


def test_make_row_and_append(tmp_path):
    spec = sc.RunSpec("1m", 3, 1, 3)
    row = sc.make_row(spec, ["S1", "S2"], 1, {"docs_per_sec": 5000.0, "load_seconds": 200.0, "docs_failed": 0},
                      _summary(10.0), {"es_version": "9.5.7", "heap_max_bytes": [1], "git_commit": "abc"},
                      {"docs": 1_000_000, "pri_store_bytes": 1_500_000_000}, clients=8)
    assert set(row) == set(sc.CSV_FIELDS)
    assert row["sets"] == "S1+S2" and row["bytes_per_doc"] == 1500.0 and row["aggregation_p50_ms"] == 20.0
    path = tmp_path / "runs.csv"
    sc.append_row(row, path)
    sc.append_row({**row, "repeat": 2}, path)
    rows = list(csv.DictReader(path.open()))
    assert len(rows) == 2 and rows[1]["repeat"] == "2"


def test_dry_run_prints_plan(capsys):
    assert sc.run(["S3"], repeats=1, clients=2, duration=5, warmup=1, keep=False, workers=2,
                  chunk=500, dry_run=True) == 0
    out = capsys.readouterr().out
    assert "voting_config_exclusions?node_names=es02,es03" in out
    assert "DELETE bench-1m-3p0r-n1" in out


def _rows():
    base = {"ingest_docs_per_sec": "4000", "docs": "0"}
    return [
        {**base, "sets": "S2", "index": "bench-1m-1p1r-n3", "shards": "1", "subset": "1m", "p50_ms": "12", "p95_ms": "40", "throughput_per_s": "80"},
        {**base, "sets": "S2", "index": "bench-1m-1p1r-n3", "shards": "1", "subset": "1m", "p50_ms": "14", "p95_ms": "44", "throughput_per_s": "78"},
        {**base, "sets": "S1+S2", "index": "bench-1m-3p1r-n3", "shards": "3", "subset": "1m", "p50_ms": "9", "p95_ms": "30", "throughput_per_s": "95"},
    ]


def test_aggregate_takes_median_and_orders_x():
    agg = plots.aggregate(_rows(), "S2", "shards")
    assert [a["x"] for a in agg] == ["1", "3"]
    assert agg[0]["p50_ms"] == 13 and agg[0]["throughput_per_s"] == 79


def test_plot_scalability_writes_png(tmp_path):
    pytest.importorskip("matplotlib")
    path = tmp_path / "runs.csv"
    with path.open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(_rows()[0]))
        w.writeheader()
        w.writerows(_rows())
    outs = plots.plot_scalability(path)
    assert [p.name for p in outs] == ["s1.png", "s2.png"] and all(p.stat().st_size > 0 for p in outs)
