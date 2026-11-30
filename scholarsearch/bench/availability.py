"""Availability / failover experiment runner (T23, DESIGN.md §8.3).

Scenarios (all under continuous search load + an indexing trickle):

    A1  kill a non-master node                      (expect: yellow, no data loss, green again)
    A2  kill the elected master                     (expect: master election, then as A1)
    A3  A1 with index.unassigned.node_left.delayed_timeout = 0s
                                                    (expect: replicas rebuilt at once, not after 1m)
    A4  kill two nodes                              (expect: quorum lost -> no master -> requests fail)

Timeline per run:  baseline -> docker kill -> stay down --down s -> docker start
-> observe until green (max --max-recovery s) -> tail.

    python -m scholarsearch.bench.availability run --scenario A1 --down 120
    python -m scholarsearch.bench.availability run --scenario A4 --dry-run
    python -m scholarsearch.bench.plots availability a1-...

Outputs: results/raw/<run>/{requests.csv,health.csv} (gitignored),
results/availability/<run>.json (metrics) and <run>.png (timeline).
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from scholarsearch.bench import docker_ctl, envinfo, health, loadgen
from scholarsearch.bench.stats import latency_summary

RESULTS = envinfo.REPO_ROOT / "results"
SCENARIOS = {
    "A1": {"kill": "non-master", "count": 1, "delayed_timeout": None},
    "A2": {"kill": "master", "count": 1, "delayed_timeout": None},
    "A3": {"kill": "non-master", "count": 1, "delayed_timeout": "0s"},
    "A4": {"kill": "non-master", "count": 2, "delayed_timeout": None},
}
NOT_GREEN = {"yellow", "red", "unreachable"}


@dataclass
class Events:
    scenario: str
    targets: list[str]
    master_before: str
    t_start: float = 0.0
    t_kill: float = 0.0
    t_restart: float = 0.0
    t_end: float = 0.0
    notes: list[str] = field(default_factory=list)


def pick_targets(master: str, nodes: list[str], kind: str, count: int) -> list[str]:
    if kind == "master":
        return [master]
    others = [n for n in nodes if n != master]
    if len(others) < count:
        raise ValueError(f"need {count} non-master nodes, have {others}")
    return others[-count:]  # deterministic: highest-numbered non-masters


# ---------------------------------------------------------------- metrics

def _first(rows: list[health.HealthRow], after: float, pred) -> float | None:
    for r in rows:
        if r.t >= after and pred(r):
            return r.t
    return None


def _phase(t: float, ev: Events, t_green_final: float | None) -> str:
    if t < ev.t_kill:
        return "before"
    if t < ev.t_restart:
        return "node_down"
    if t_green_final is None or t < t_green_final:
        return "recovering"
    return "after"


def compute_metrics(rows: list[health.HealthRow], records: list[loadgen.Record], ev: Events) -> dict[str, Any]:
    """Failover metrics from the health timeline and the per-request log."""
    rel = lambda t: None if t is None else round(t - ev.t_kill, 2)  # noqa: E731
    t_detect = _first(rows, ev.t_kill, lambda r: r.status in NOT_GREEN or (0 <= r.nodes < 3))
    t_yellow = _first(rows, ev.t_kill, lambda r: r.status == "yellow")
    # green again while the node is still down = replicas rebuilt on the survivors. Must come
    # after the failure was detected, or the last pre-detection green poll would count.
    t_green_down = (None if t_detect is None else
                    _first(rows, t_detect, lambda r: r.status == "green" and r.t < ev.t_restart))
    t_green_final = _first(rows, ev.t_restart, lambda r: r.status == "green" and r.nodes == 3)
    bad = [r for r in rows if r.t >= ev.t_kill and r.status in {"red", "unreachable"}]
    known = [r for r in rows if r.master and r.master != health.UNKNOWN_MASTER or r.error == health.NO_MASTER_ERROR]
    masters = [r.master for r in known]
    changes = [(round(r.t - ev.t_kill, 2), r.master) for prev, r in zip(known, known[1:]) if r.master != prev.master]
    no_master_s = sum(1 for r in rows if r.t >= ev.t_kill and r.error == health.NO_MASTER_ERROR)  # 1 poll ~ 1 s

    phases: dict[str, Any] = {}
    for ph in ("before", "node_down", "recovering", "after"):
        for kind in ("search", "index"):
            rs = [r for r in records if _phase(r.t, ev, t_green_final) == ph
                  and ((r.kind == "index") == (kind == "index"))]
            if not rs:
                continue
            ok = [r for r in rs if r.ok]
            phases[f"{ph}.{kind}"] = {"requests": len(rs), "failed": len(rs) - len(ok),
                                      "latency": latency_summary(r.latency_ms for r in ok)}
    failed = [r for r in records if not r.ok and r.t >= ev.t_kill]
    errors: dict[str, int] = {}
    for r in failed:
        errors[f"{r.kind}:{r.error}"] = errors.get(f"{r.kind}:{r.error}", 0) + 1
    return {
        "scenario": ev.scenario, "killed": ev.targets, "master_before": ev.master_before,
        "down_s": round(ev.t_restart - ev.t_kill, 1),
        "detect_s": rel(t_detect),
        "time_to_yellow_s": rel(t_yellow),
        "green_while_down_s": rel(t_green_down),            # replicas rebuilt on the survivors
        "green_after_restart_s": rel(t_green_final),         # measured from the kill
        "recovery_after_restart_s": None if t_green_final is None else round(t_green_final - ev.t_restart, 2),
        "red_or_unreachable_polls": len(bad),
        "no_master_polls": no_master_s,
        "master_changes": changes,
        "masters_seen": sorted({m for m in masters if m}),
        "failed_requests_after_kill": len(failed),
        "failed_search": sum(1 for r in failed if r.kind != "index"),
        "failed_index": sum(1 for r in failed if r.kind == "index"),
        "error_window_s": round(failed[-1].t - failed[0].t, 2) if failed else 0.0,
        "errors": errors,
        "phases": phases,
    }


# ---------------------------------------------------------------- run

def _set_delayed_timeout(es, indices: list[str], value: str) -> None:
    for ix in indices:
        es.indices.put_settings(index=ix, settings={"index.unassigned.node_left.delayed_timeout": value})


def run(scenario: str, index: str, clients: int, trickle: float, baseline: float, down: float,
        max_recovery: float, tail: float, name: str | None, dry_run: bool = False) -> dict[str, Any] | None:
    spec = SCENARIOS[scenario]
    if dry_run:
        print(f"{scenario}: kill {spec['count']} {spec['kill']} node(s); "
              f"baseline {baseline}s, down {down}s, recover <= {max_recovery}s, tail {tail}s")
        if spec["delayed_timeout"]:
            print(f"  PUT {index},bench-trickle/_settings delayed_timeout={spec['delayed_timeout']} (reverted to 1m)")
        print(f"  load: {clients} search clients on {index} + {trickle} docs/s into bench-trickle")
        print("  docker kill <targets>  ...  docker start <targets>")
        return None

    from scholarsearch.config import get_client

    es = get_client()
    h0 = es.cluster.health()
    if h0["status"] != "green" or h0["number_of_nodes"] != 3:
        raise RuntimeError(f"start from a green 3-node cluster (got {h0['status']}, {h0['number_of_nodes']} nodes)")
    master = es.cat.master(format="json", h="node")[0]["node"]
    nodes = sorted(n["name"] for n in es.nodes.info()["nodes"].values())
    targets = pick_targets(master, nodes, spec["kill"], spec["count"])
    name = name or f"{scenario.lower()}-{time.strftime('%Y%m%d-%H%M%S')}"
    if not es.indices.exists(index="bench-trickle"):
        es.indices.create(index="bench-trickle")
    indices = [index, "bench-trickle"]
    if spec["delayed_timeout"]:
        _set_delayed_timeout(es, indices, spec["delayed_timeout"])

    ev = Events(scenario, targets, master)
    poller = health.HealthPoller(es)
    stop = threading.Event()
    cfg = loadgen.LoadConfig(index=index, clients=clients, duration=baseline + down + max_recovery + tail,
                             warmup=0, trickle_rate=trickle, name=name, request_timeout=5.0)
    result: dict[str, Any] = {}
    load = threading.Thread(target=lambda: result.update(zip(("records", "marks"), loadgen.run_load(es, cfg, stop=stop))))

    poller.start()
    ev.t_start = time.time()
    load.start()
    try:
        time.sleep(baseline)
        ev.t_kill = time.time()
        for t in targets:
            docker_ctl.kill(t)
        print(f"{name}: killed {targets} (master was {master})", flush=True)
        time.sleep(down)
        ev.t_restart = time.time()
        docker_ctl.start(targets)
        print(f"{name}: restarted {targets}", flush=True)
        deadline = ev.t_restart + max_recovery
        while time.time() < deadline:
            last = poller.rows[-1] if poller.rows else None
            if last and last.t > ev.t_restart and last.status == "green" and last.nodes == 3:
                break
            time.sleep(1)
        else:
            ev.notes.append(f"not green {max_recovery}s after restart")
        time.sleep(tail)
    finally:
        stop.set()
        load.join()
        rows = poller.stop()
        ev.t_end = time.time()
        if spec["delayed_timeout"]:
            try:
                _set_delayed_timeout(es, indices, "1m")
            except Exception as exc:  # cluster may still be recovering
                ev.notes.append(f"could not restore delayed_timeout: {exc}")

    records = result.get("records", [])
    raw = RESULTS / "raw" / name
    loadgen.write_requests_csv(records, raw / "requests.csv")
    health.write_csv(rows, raw / "health.csv")
    metrics = compute_metrics(rows, records, ev)
    out = {"name": name, "timestamp": envinfo.now_iso(), "events": asdict(ev), "metrics": metrics,
           "config": {"index": index, "clients": clients, "trickle_rate": trickle, "baseline_s": baseline,
                      "down_s": down, "max_recovery_s": max_recovery, "tail_s": tail},
           "environment": envinfo.cluster_env(es), "index": envinfo.index_env(es, index)}
    path = RESULTS / "availability" / f"{name}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out, indent=2, default=str), encoding="utf-8")
    print(f"{name}: detect {metrics['detect_s']}s, yellow {metrics['time_to_yellow_s']}s, "
          f"green after restart {metrics['recovery_after_restart_s']}s, "
          f"{metrics['failed_requests_after_kill']} failed requests -> {path}")
    return out


# ---------------------------------------------------------------- plot

STATUS_Y = {"green": 0, "yellow": 1, "red": 2, "unreachable": 3}
STATUS_COLOR = {"green": "tab:green", "yellow": "gold", "red": "tab:red", "unreachable": "black"}


def plot_run(name: str) -> Path:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    summary = json.loads((RESULTS / "availability" / f"{name}.json").read_text(encoding="utf-8"))
    ev = summary["events"]
    rows = health.read_csv(RESULTS / "raw" / name / "health.csv")
    recs = loadgen.read_requests_csv(RESULTS / "raw" / name / "requests.csv")
    t0 = ev["t_kill"]
    fig, (a1, a2, a3) = plt.subplots(3, 1, figsize=(10, 7), sharex=True,
                                     gridspec_kw={"height_ratios": [1, 2, 1]})
    a1.scatter([r.t - t0 for r in rows], [STATUS_Y[r.status] for r in rows],
               c=[STATUS_COLOR[r.status] for r in rows], s=12)
    a1.set_yticks(list(STATUS_Y.values()), list(STATUS_Y))
    a1b = a1.twinx()
    a1b.step([r.t - t0 for r in rows], [max(r.nodes, 0) for r in rows], where="post", color="tab:blue", alpha=.5)
    a1b.set_ylabel("nodes"), a1b.set_ylim(0, 3.5)
    ok = [r for r in recs if r.ok and r.kind != "index"]
    bad = [r for r in recs if not r.ok]
    a2.scatter([r.t - t0 for r in ok], [r.latency_ms for r in ok], s=2, alpha=.4, label="search ok")
    a2.scatter([r.t - t0 for r in bad], [r.latency_ms for r in bad], s=8, c="tab:red", label="failed")
    a2.set_yscale("log"), a2.set_ylabel("latency (ms)"), a2.legend(loc="upper right")
    secs: dict[int, int] = {}
    for r in bad:
        secs[int(r.t - t0)] = secs.get(int(r.t - t0), 0) + 1
    a3.bar(list(secs), list(secs.values()), width=1.0, color="tab:red")
    a3.set_ylabel("failed / s"), a3.set_xlabel("seconds since kill")
    for ax in (a1, a2, a3):
        ax.axvline(0, color="k", ls="--", lw=1)
        ax.axvline(ev["t_restart"] - t0, color="tab:blue", ls="--", lw=1)
    fig.suptitle(f"{summary['metrics']['scenario']}: killed {', '.join(ev['targets'])} "
                 f"(master before: {ev['master_before']})")
    fig.tight_layout()
    out = RESULTS / "availability" / f"{name}.png"
    fig.savefig(out, dpi=150)
    plt.close(fig)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--scenario", required=True, choices=list(SCENARIOS))
    r.add_argument("--index", default="papers")
    r.add_argument("--clients", type=int, default=4)
    r.add_argument("--trickle", type=float, default=10.0, help="indexing docs/s")
    r.add_argument("--baseline", type=float, default=30)
    r.add_argument("--down", type=float, default=120, help="seconds the node stays down (>60 shows delayed allocation)")
    r.add_argument("--max-recovery", type=float, default=600)
    r.add_argument("--tail", type=float, default=30)
    r.add_argument("--name")
    r.add_argument("--dry-run", action="store_true")
    p = sub.add_parser("plot")
    p.add_argument("name")
    args = ap.parse_args(argv)
    if args.cmd == "plot":
        print(plot_run(args.name))
        return 0
    run(args.scenario, args.index, args.clients, args.trickle, args.baseline, args.down,
        args.max_recovery, args.tail, args.name, args.dry_run)
    return 0


if __name__ == "__main__":
    sys.exit(main())
