"""Load generator (T16, DESIGN.md §8.2-§8.3).

N client threads replay the seeded query mix against an index (or alias) for a
fixed duration after a warm-up, with ``request_cache=false`` so latencies
reflect real search work. An optional writer thread adds an indexing trickle
(``--trickle-rate`` docs/s into a separate ``bench-trickle`` index) for the
availability runs. Every request is logged; the summary excludes warm-up.

    python -m scholarsearch.bench.loadgen --index papers --clients 8 --duration 120 --name s1-250k
    python -m scholarsearch.bench.loadgen --index papers --clients 4 --duration 300 --trickle-rate 20

Outputs:
    results/raw/<name>/requests.csv     one row per request (gitignored)
    results/loadgen/<name>.json         summary: per-kind latency, throughput, errors, environment
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

from scholarsearch.bench import envinfo, queries
from scholarsearch.bench.stats import latency_summary

RESULTS = envinfo.REPO_ROOT / "results"


@dataclass
class Record:
    t: float            # wall-clock start, epoch seconds
    kind: str           # keyword | filtered | aggregation | index
    latency_ms: float
    ok: bool
    error: str = ""
    hits: int = -1
    warmup: bool = False


@dataclass
class LoadConfig:
    index: str = "papers"
    clients: int = 4
    duration: float = 60.0
    warmup: float = 10.0
    seed: int = 42
    weights: dict[str, float] | None = None
    request_timeout: float = 10.0
    trickle_rate: float = 0.0
    trickle_index: str = "bench-trickle"
    name: str = "loadgen"
    extra: dict[str, Any] = field(default_factory=dict)


def _error_name(exc: BaseException) -> str:
    status = getattr(exc, "status_code", None) or getattr(getattr(exc, "meta", None), "status", None)
    return f"{type(exc).__name__}{f'({status})' if status else ''}"


def _search_worker(es, cfg: LoadConfig, worker_id: int, terms: list[str], t_measure: float,
                   t_end: float, stop: threading.Event, sink: Callable[[Record], None]) -> None:
    mix = queries.QueryMix(terms, cfg.weights, seed=cfg.seed + worker_id)
    client = es.options(request_timeout=cfg.request_timeout)
    while not stop.is_set():
        now = time.time()
        if now >= t_end:
            return
        spec = mix.next()
        t0 = time.perf_counter()
        try:
            resp = client.search(index=cfg.index, request_cache=False, **spec.body)
            hits = resp["hits"]["total"]["value"] if isinstance(resp["hits"].get("total"), dict) else len(resp["hits"]["hits"])
            rec = Record(now, spec.kind, (time.perf_counter() - t0) * 1000, True, hits=hits)
        except Exception as exc:  # every failure is data in the availability runs
            rec = Record(now, spec.kind, (time.perf_counter() - t0) * 1000, False, _error_name(exc))
        rec.warmup = now < t_measure
        sink(rec)


def _trickle_worker(es, cfg: LoadConfig, t_measure: float, t_end: float, stop: threading.Event,
                    sink: Callable[[Record], None]) -> None:
    client = es.options(request_timeout=cfg.request_timeout)
    period = 1.0 / cfg.trickle_rate
    n = 0
    next_t = time.time()
    while not stop.is_set() and time.time() < t_end:
        now = time.time()
        if now < next_t:
            time.sleep(min(next_t - now, 0.2))
            continue
        next_t += period
        n += 1
        doc = {"arxiv_id": f"trickle-{cfg.name}-{n}", "title": f"Trickle document {n}",
               "title_suggest": f"Trickle document {n}", "categories": ["cs.DB"],
               "primary_category": "cs.DB", "archives": ["cs"], "groups": ["cs"],
               "year": 2026, "has_embedding": False}
        t0 = time.perf_counter()
        try:
            client.index(index=cfg.trickle_index, id=doc["arxiv_id"], document=doc)
            rec = Record(now, "index", (time.perf_counter() - t0) * 1000, True)
        except Exception as exc:
            rec = Record(now, "index", (time.perf_counter() - t0) * 1000, False, _error_name(exc))
        rec.warmup = now < t_measure
        sink(rec)


def run_load(es, cfg: LoadConfig, terms: list[str] | None = None,
             stop: threading.Event | None = None) -> tuple[list[Record], dict[str, float]]:
    """Run the workload; returns (records, timing marks). ``stop`` ends it early."""
    terms = terms or queries.load_terms()
    stop = stop or threading.Event()
    records: list[Record] = []
    lock = threading.Lock()

    def sink(r: Record) -> None:
        with lock:
            records.append(r)

    t_start = time.time()
    t_measure = t_start + cfg.warmup
    t_end = t_measure + cfg.duration
    threads = [threading.Thread(target=_search_worker, name=f"client-{i}", daemon=True,
                                args=(es, cfg, i, terms, t_measure, t_end, stop, sink))
               for i in range(cfg.clients)]
    if cfg.trickle_rate > 0:
        threads.append(threading.Thread(target=_trickle_worker, name="trickle", daemon=True,
                                        args=(es, cfg, t_measure, t_end, stop, sink)))
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    marks = {"t_start": t_start, "t_measure": t_measure, "t_end": min(t_end, time.time())}
    records.sort(key=lambda r: r.t)
    return records, marks


def summarize(records: list[Record], marks: dict[str, float]) -> dict[str, Any]:
    """Per-kind and overall stats over the measured window (warm-up excluded)."""
    measured = [r for r in records if not r.warmup]
    window = max(marks["t_end"] - marks["t_measure"], 1e-9)
    out: dict[str, Any] = {"window_s": round(window, 2)}
    kinds = sorted({r.kind for r in measured})
    for k in kinds + ["search_all"]:
        rs = [r for r in measured if (r.kind == k if k != "search_all" else r.kind != "index")]
        ok = [r for r in rs if r.ok]
        errors: dict[str, int] = {}
        for r in rs:
            if not r.ok:
                errors[r.error] = errors.get(r.error, 0) + 1
        out[k] = {"requests": len(rs), "ok": len(ok), "failed": len(rs) - len(ok),
                  "throughput_per_s": round(len(ok) / window, 2),
                  "latency": latency_summary(r.latency_ms for r in ok), "errors": errors}
    return out


def write_requests_csv(records: list[Record], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(Record.__dataclass_fields__))
        w.writeheader()
        for r in records:
            w.writerow(asdict(r))


def read_requests_csv(path: Path) -> list[Record]:
    with path.open(newline="", encoding="utf-8") as fh:
        return [Record(float(r["t"]), r["kind"], float(r["latency_ms"]), r["ok"] == "True",
                       r["error"], int(r["hits"]), r["warmup"] == "True") for r in csv.DictReader(fh)]


def save_run(es, cfg: LoadConfig, records: list[Record], marks: dict[str, float],
             summary_dir: Path | None = None) -> Path:
    write_requests_csv(records, RESULTS / "raw" / cfg.name / "requests.csv")
    summary = {
        "name": cfg.name,
        "timestamp": envinfo.now_iso(),
        "config": {k: v for k, v in asdict(cfg).items()},
        "marks": marks,
        "summary": summarize(records, marks),
        "environment": envinfo.cluster_env(es),
        "index": envinfo.index_env(es, cfg.index),
    }
    out = (summary_dir or RESULTS / "loadgen") / f"{cfg.name}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(summary, indent=2, default=str), encoding="utf-8")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--index", default="papers")
    ap.add_argument("--clients", type=int, default=4)
    ap.add_argument("--duration", type=float, default=60, help="measured seconds (after warm-up)")
    ap.add_argument("--warmup", type=float, default=10)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--weights", help="e.g. keyword=0.5,filtered=0.3,aggregation=0.2")
    ap.add_argument("--trickle-rate", type=float, default=0.0, help="indexing docs/s into --trickle-index")
    ap.add_argument("--trickle-index", default="bench-trickle")
    ap.add_argument("--timeout", type=float, default=10.0, help="per-request timeout, seconds")
    ap.add_argument("--name", default=f"loadgen-{int(time.time())}")
    args = ap.parse_args(argv)

    from scholarsearch.config import get_client

    cfg = LoadConfig(index=args.index, clients=args.clients, duration=args.duration, warmup=args.warmup,
                     seed=args.seed, weights=queries.parse_weights(args.weights), request_timeout=args.timeout,
                     trickle_rate=args.trickle_rate, trickle_index=args.trickle_index, name=args.name)
    es = get_client()
    print(f"{cfg.name}: {cfg.clients} clients on {cfg.index}, warm-up {cfg.warmup}s, measure {cfg.duration}s")
    records, marks = run_load(es, cfg)
    out = save_run(es, cfg, records, marks)
    s = summarize(records, marks)["search_all"]
    print(f"search: {s['ok']} ok / {s['failed']} failed, {s['throughput_per_s']} req/s, "
          f"p50 {s['latency']['p50_ms']} ms, p95 {s['latency']['p95_ms']} ms -> {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
