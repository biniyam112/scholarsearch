"""Scalability experiment runner (T22, DESIGN.md §8.2).

Run sets (each row = one bench index; S1 and S2 share bench-1m-3p1r-n3):

    S1 data growth : 250k / 1m / full docs   | 3 nodes, 3 primaries, 1 replica
    S2 shards      : 1 / 3 / 6 primaries     | 1m docs, 3 nodes, 1 replica
    S3 nodes       : 1 / 2 / 3 nodes         | 1m docs, 3 primaries, 0 replicas

For every run: resize the cluster -> load the subset into a fresh bench index
with production settings (T07, ``--prod-settings``) -> replay the T16 query
mix ``--repeats`` times -> append one row per repeat to
``results/scalability/runs.csv`` -> delete the index (unless ``--keep``).

    python -m scholarsearch.bench.scalability plan
    python -m scholarsearch.bench.scalability run --set S1 --repeats 2 --clients 8 --duration 120
    python -m scholarsearch.bench.scalability run --set S3 --dry-run
"""

from __future__ import annotations

import argparse
import csv
import glob
import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from scholarsearch.bench import docker_ctl, envinfo, loadgen

RESULTS = envinfo.REPO_ROOT / "results" / "scalability"
INGEST_RESULTS = envinfo.REPO_ROOT / "results" / "ingest"

DOCS = {"250k": 250_000, "500k": 500_000, "1m": 1_000_000, "full": 3_269_967, "cs300k": 300_000}  # full = snapshot record count (docs/data-profile.md)
# primary bytes per paper measured on the real 250k load (2,705 B, before force merge); disk estimates only
EST_BYTES_PER_DOC = 2_705

CSV_FIELDS = ["timestamp", "sets", "index", "subset", "docs", "shards", "replicas", "nodes", "repeat",
              "ingest_docs_per_sec", "ingest_seconds", "docs_failed", "pri_store_bytes", "bytes_per_doc",
              "clients", "window_s", "throughput_per_s", "p50_ms", "p95_ms", "p99_ms", "failed",
              "keyword_p50_ms", "filtered_p50_ms", "aggregation_p50_ms", "es_version", "heap_max_bytes",
              "git_commit"]


@dataclass(frozen=True)
class RunSpec:
    subset: str
    shards: int
    replicas: int
    nodes: int

    @property
    def index(self) -> str:
        return f"bench-{self.subset}-{self.shards}p{self.replicas}r-n{self.nodes}"


SETS: dict[str, list[RunSpec]] = {
    "S1": [RunSpec("250k", 3, 1, 3), RunSpec("1m", 3, 1, 3), RunSpec("full", 3, 1, 3)],
    "S2": [RunSpec("1m", 1, 1, 3), RunSpec("1m", 3, 1, 3), RunSpec("1m", 6, 1, 3)],
    "S3": [RunSpec("1m", 3, 0, 3), RunSpec("1m", 3, 0, 2), RunSpec("1m", 3, 0, 1)],
}


# Scaled ladder for a machine that cannot hold the full corpus (about 6 GiB free for the biggest run):
# data growth 250k / 500k / 1M, and the shard and node experiments at 500k instead of 1M.
SCALED_SETS: dict[str, list[RunSpec]] = {
    "S1": [RunSpec("250k", 3, 1, 3), RunSpec("500k", 3, 1, 3), RunSpec("1m", 3, 1, 3)],
    "S2": [RunSpec("500k", 1, 1, 3), RunSpec("500k", 3, 1, 3), RunSpec("500k", 6, 1, 3)],
    "S3": [RunSpec("500k", 3, 0, 3), RunSpec("500k", 3, 0, 2), RunSpec("500k", 3, 0, 1)],
}
SETS_BY_SCALE = {"full": SETS, "scaled": SCALED_SETS}


def plan(selected: list[str], scale: str = "full") -> list[tuple[RunSpec, list[str]]]:
    """Unique runs in execution order, each with the sets it belongs to.

    Runs are grouped by node count (3 first, shrinking last) so the cluster is
    resized as few times as possible.
    """
    seen: dict[RunSpec, list[str]] = {}
    for s in selected:
        for spec in SETS_BY_SCALE[scale][s]:
            seen.setdefault(spec, []).append(s)
    return sorted(seen.items(), key=lambda kv: (-kv[0].nodes, list(DOCS).index(kv[0].subset), kv[0].shards))


def est_disk_gb(spec: RunSpec) -> float:
    return round(DOCS[spec.subset] * EST_BYTES_PER_DOC * (1 + spec.replicas) / 1e9, 1)


def ingest_cmd(spec: RunSpec, workers: int, chunk: int) -> list[str]:
    return [sys.executable, "-m", "scholarsearch.ingest.load", "--subset", spec.subset, "--index", spec.index,
            "--shards", str(spec.shards), "--replicas", str(spec.replicas), "--prod-settings", "--no-swap",
            "--workers", str(workers), "--chunk-size", str(chunk), "--run-name", f"scalability-{spec.index}"]


def latest_ingest_record(index: str, since: float) -> dict[str, Any] | None:
    files = [f for f in glob.glob(str(INGEST_RESULTS / f"*_{index}.json")) if os.path.getmtime(f) >= since]
    if not files:
        return None
    return json.loads(Path(max(files, key=os.path.getmtime)).read_text(encoding="utf-8"))


def make_row(spec: RunSpec, sets: list[str], repeat: int, ingest: dict | None, summary: dict,
             env: dict, idx: dict, clients: int) -> dict[str, Any]:
    s = summary["search_all"]
    lat = s["latency"]
    return {
        "timestamp": envinfo.now_iso(), "sets": "+".join(sets), "index": spec.index, "subset": spec.subset,
        "docs": idx.get("docs"), "shards": spec.shards, "replicas": spec.replicas, "nodes": spec.nodes,
        "repeat": repeat,
        "ingest_docs_per_sec": (ingest or {}).get("docs_per_sec"),
        "ingest_seconds": (ingest or {}).get("load_seconds"),
        "docs_failed": (ingest or {}).get("docs_failed"),
        "pri_store_bytes": idx.get("pri_store_bytes"),
        "bytes_per_doc": round(idx["pri_store_bytes"] / idx["docs"], 1) if idx.get("docs") else None,
        "clients": clients, "window_s": summary["window_s"], "throughput_per_s": s["throughput_per_s"],
        "p50_ms": lat["p50_ms"], "p95_ms": lat["p95_ms"], "p99_ms": lat["p99_ms"], "failed": s["failed"],
        **{f"{k}_p50_ms": summary.get(k, {}).get("latency", {}).get("p50_ms")
           for k in ("keyword", "filtered", "aggregation")},
        "es_version": env.get("es_version"), "heap_max_bytes": env.get("heap_max_bytes"),
        "git_commit": env.get("git_commit"),
    }


def append_row(row: dict[str, Any], path: Path = RESULTS / "runs.csv") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    new = not path.exists()
    with path.open("a", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=CSV_FIELDS)
        if new:
            w.writeheader()
        w.writerow(row)


def run(sets: list[str], repeats: int, clients: int, duration: float, warmup: float, keep: bool,
        workers: int, chunk: int, only: str | None = None, dry_run: bool = False, scale: str = "full") -> int:
    runs = [(s, g) for s, g in plan(sets, scale) if only is None or s.index == only]
    if dry_run:
        for spec, g in runs:
            print(f"[{'+'.join(g)}] {spec.index}  (~{est_disk_gb(spec)} GB)")
            for a in docker_ctl.resize(None, spec.nodes, dry_run=True):
                print("   ", a)
            print("   ", " ".join(ingest_cmd(spec, workers, chunk)))
            print(f"    loadgen x{repeats}: {clients} clients, warm-up {warmup}s, {duration}s")
            print("    " + ("keep index" if keep else f"DELETE {spec.index}"))
        return 0

    from scholarsearch.config import get_client

    es = get_client()
    for spec, g in runs:
        print(f"== [{'+'.join(g)}] {spec.index}", flush=True)
        for a in docker_ctl.resize(es, spec.nodes):
            print("   ", a)
        t0 = time.time()
        if es.indices.exists(index=spec.index):
            es.indices.delete(index=spec.index)  # never reuse: ingest throughput must be measured
        subprocess.run(ingest_cmd(spec, workers, chunk), check=True, cwd=envinfo.REPO_ROOT)
        ingest = latest_ingest_record(spec.index, since=t0)
        es.indices.refresh(index=spec.index)
        for rep in range(1, repeats + 1):
            cfg = loadgen.LoadConfig(index=spec.index, clients=clients, duration=duration, warmup=warmup,
                                     name=f"{spec.index}-r{rep}")
            records, marks = loadgen.run_load(es, cfg)
            loadgen.save_run(es, cfg, records, marks, summary_dir=RESULTS / "loadgen")
            row = make_row(spec, g, rep, ingest, loadgen.summarize(records, marks), envinfo.cluster_env(es),
                           envinfo.index_env(es, spec.index), clients)
            append_row(row)
            print(f"    r{rep}: {row['throughput_per_s']} req/s  p50 {row['p50_ms']} ms  p95 {row['p95_ms']} ms",
                  flush=True)
        if not keep:
            es.indices.delete(index=spec.index)
    docker_ctl.resize(es, 3)
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan", help="print the run matrix and disk estimate")
    p.add_argument("--set", default="all", choices=["S1", "S2", "S3", "all"])
    p.add_argument("--scale", default="full", choices=list(SETS_BY_SCALE),
                   help="scaled = 250k/500k/1M for machines that cannot hold the full corpus")
    r = sub.add_parser("run")
    r.add_argument("--scale", default="full", choices=list(SETS_BY_SCALE))
    r.add_argument("--set", default="all", choices=["S1", "S2", "S3", "all"])
    r.add_argument("--only", help="run a single bench index name from the plan")
    r.add_argument("--repeats", type=int, default=2)
    r.add_argument("--clients", type=int, default=8)
    r.add_argument("--duration", type=float, default=120)
    r.add_argument("--warmup", type=float, default=15)
    r.add_argument("--workers", type=int, default=4, help="ingest bulk workers")
    r.add_argument("--chunk-size", type=int, default=500)
    r.add_argument("--keep", action="store_true", help="keep bench indices (needs disk)")
    r.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    sets = list(SETS) if args.set == "all" else [args.set]

    if args.cmd == "plan":
        for spec, g in plan(sets, args.scale):
            print(f"{'+'.join(g):6} {spec.index:26} docs={spec.subset:5} nodes={spec.nodes} "
                  f"~{est_disk_gb(spec)} GB")
        return 0
    return run(sets, args.repeats, args.clients, args.duration, args.warmup, args.keep,
               args.workers, args.chunk_size, args.only, args.dry_run, args.scale)


if __name__ == "__main__":
    sys.exit(main())
