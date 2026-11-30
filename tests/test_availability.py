"""Tests for the availability runner (T23) on a synthetic failover timeline."""

from __future__ import annotations

import json

import pytest

from scholarsearch.bench import availability as av
from scholarsearch.bench import health, loadgen

T_KILL, T_RESTART = 100.0, 220.0


def test_pick_targets():
    nodes = ["es01", "es02", "es03"]
    assert av.pick_targets("es02", nodes, "master", 1) == ["es02"]
    assert av.pick_targets("es01", nodes, "non-master", 1) == ["es03"]
    assert av.pick_targets("es03", nodes, "non-master", 2) == ["es01", "es02"]
    with pytest.raises(ValueError):
        av.pick_targets("es01", ["es01"], "non-master", 1)


def _timeline():
    """3 green -> kill at 100 -> master election gap -> yellow -> replicas rebuilt (green, 2 nodes)
    -> restart at 220 -> relocation -> green with 3 nodes at 240."""
    rows = []
    for t in range(90, 260):
        if t < 100:
            r = health.HealthRow(t, "green", 3, 12, 0, 0, 0, 100.0, "es01")
        elif t < 103:   # master election: the cluster answers 503 (no elected master)
            r = health.HealthRow(t, "red", error=health.NO_MASTER_ERROR)
        elif t < 165:
            r = health.HealthRow(t, "yellow", 2, 9, 3, 0, 0, 75.0, "es02")
        elif t < 220:
            r = health.HealthRow(t, "green", 2, 12, 0, 0, 0, 100.0, "es02")
        elif t < 225:   # restarted node not joined yet
            r = health.HealthRow(t, "green", 2, 12, 0, 0, 0, 100.0, "es02")
        elif t < 230:   # joined; shards initializing on it
            r = health.HealthRow(t, "yellow", 3, 10, 0, 2, 0, 83.3, "es02")
        else:
            r = health.HealthRow(t, "green", 3, 12, 0, 0, 0, 100.0, "es02")
        rows.append(r)
    return rows


def _records():
    recs = []
    for t in range(90, 260):
        failed = 100 <= t < 103
        recs.append(loadgen.Record(t + 0.5, "keyword", 50.0 if failed else 5.0, not failed,
                                   "ConnectionError" if failed else ""))
        recs.append(loadgen.Record(t + 0.7, "index", 8.0, t != 101, "" if t != 101 else "ApiError(503)"))
    return recs


def test_compute_metrics_on_synthetic_failover():
    ev = av.Events("A2", ["es01"], "es01", t_start=90, t_kill=T_KILL, t_restart=T_RESTART, t_end=260)
    m = av.compute_metrics(_timeline(), _records(), ev)
    assert m["detect_s"] == 0                     # first poll after the kill already fails
    assert m["time_to_yellow_s"] == 3
    assert m["green_while_down_s"] == 65          # replicas rebuilt on the 2 survivors
    assert m["green_after_restart_s"] == 130      # green with 3 nodes at t=230
    assert m["recovery_after_restart_s"] == 10
    assert m["red_or_unreachable_polls"] == 3 and m["no_master_polls"] == 3
    assert m["master_changes"][0] == (0.0, "") and m["masters_seen"] == ["es01", "es02"]
    assert (m["failed_search"], m["failed_index"]) == (3, 1)
    assert m["error_window_s"] == pytest.approx(2.0)
    assert m["phases"]["before.search"]["failed"] == 0
    assert m["phases"]["node_down.search"]["failed"] == 3
    assert m["phases"]["after.search"]["requests"] > 0


def test_dry_run_mentions_delayed_timeout(capsys):
    assert av.run("A3", "papers", 4, 10, 30, 120, 600, 30, None, dry_run=True) is None
    out = capsys.readouterr().out
    assert "delayed_timeout=0s" in out and "docker kill" in out


def test_plot_run_writes_png(tmp_path, monkeypatch):
    pytest.importorskip("matplotlib")
    monkeypatch.setattr(av, "RESULTS", tmp_path)
    name = "a2-test"
    ev = av.Events("A2", ["es01"], "es01", 90, T_KILL, T_RESTART, 260)
    m = av.compute_metrics(_timeline(), _records(), ev)
    (tmp_path / "availability").mkdir()
    (tmp_path / "availability" / f"{name}.json").write_text(
        json.dumps({"events": vars(ev), "metrics": m}), encoding="utf-8")
    health.write_csv(_timeline(), tmp_path / "raw" / name / "health.csv")
    loadgen.write_requests_csv(_records(), tmp_path / "raw" / name / "requests.csv")
    out = av.plot_run(name)
    assert out.exists() and out.stat().st_size > 0


def test_a1_artifacts_do_not_count_as_outages():
    """Regression from the first live run: a poll that times out on the dead node is
    'unreachable' with an unknown master; it must not count as 'no master' or as a
    master change, and the last green poll before detection is not 'green while down'."""
    rows = [health.HealthRow(99, "green", 3, 12, 0, 0, 0, 100.0, "es02"),
            health.HealthRow(100.01, "green", 3, 12, 0, 0, 0, 100.0, "es02"),   # not detected yet
            health.HealthRow(102, "yellow", 2, 8, 4, 0, 0, 66.7, "es02"),
            health.HealthRow(103, "unreachable", master=health.UNKNOWN_MASTER, error="ConnectionTimeout"),
            health.HealthRow(104, "yellow", 2, 8, 4, 0, 0, 66.7, health.UNKNOWN_MASTER),
            health.HealthRow(105, "yellow", 2, 8, 4, 0, 0, 66.7, "es02"),
            health.HealthRow(221, "yellow", 3, 10, 0, 2, 0, 83.3, "es02"),
            health.HealthRow(230, "green", 3, 12, 0, 0, 0, 100.0, "es02")]
    ev = av.Events("A1", ["es03"], "es02", 90, T_KILL, T_RESTART, 240)
    m = av.compute_metrics(rows, [], ev)
    assert m["detect_s"] == 2 and m["green_while_down_s"] is None
    assert m["no_master_polls"] == 0 and m["master_changes"] == [] and m["masters_seen"] == ["es02"]
    assert m["red_or_unreachable_polls"] == 1
    assert m["recovery_after_restart_s"] == 10
