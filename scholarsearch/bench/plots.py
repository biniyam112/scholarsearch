"""Plots for the report from the experiment CSVs (T22, T23).

Needs matplotlib (``pip install -e .[bench]``).

    python -m scholarsearch.bench.plots scalability          # results/scalability/*.png
    python -m scholarsearch.bench.plots availability a1-kill-nonmaster
"""

from __future__ import annotations

import argparse
import sys
from collections import defaultdict
from pathlib import Path

from scholarsearch.bench import envinfo

RESULTS = envinfo.REPO_ROOT / "results"


def _median(xs: list[float]) -> float:
    xs = sorted(xs)
    n = len(xs)
    return xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2


def aggregate(rows: list[dict], set_name: str, x_key: str) -> list[dict]:
    """Median over repeats of each run in ``set_name``, ordered by ``x_key``."""
    groups: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        if set_name in r["sets"].split("+"):
            groups[r["index"]].append(r)
    out = []
    for index, rs in groups.items():
        num = lambda k: _median([float(r[k]) for r in rs if r.get(k) not in ("", None)])  # noqa: E731
        out.append({"index": index, "x": rs[0][x_key], "docs": float(rs[0]["docs"] or 0),
                    "p50_ms": num("p50_ms"), "p95_ms": num("p95_ms"),
                    "throughput_per_s": num("throughput_per_s"),
                    "ingest_docs_per_sec": num("ingest_docs_per_sec") if any(r["ingest_docs_per_sec"] for r in rs) else None})
    return sorted(out, key=lambda d: float(d["docs"]) if x_key == "subset" else float(d["x"]))


def plot_scalability(csv_path: Path = RESULTS / "scalability" / "runs.csv") -> list[Path]:
    import csv

    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    rows = list(csv.DictReader(csv_path.open(encoding="utf-8")))
    outs = []
    for set_name, x_key, xlabel in (("S1", "subset", "documents"), ("S2", "shards", "primary shards"),
                                    ("S3", "nodes", "nodes")):
        data = aggregate(rows, set_name, x_key)
        if not data:
            continue
        xs = [d["x"] for d in data]
        fig, (a1, a2) = plt.subplots(1, 2, figsize=(10, 4))
        a1.plot(xs, [d["p50_ms"] for d in data], marker="o", label="p50")
        a1.plot(xs, [d["p95_ms"] for d in data], marker="o", label="p95")
        a1.set_xlabel(xlabel), a1.set_ylabel("query latency (ms)"), a1.legend(), a1.grid(alpha=.3)
        a2.plot(xs, [d["throughput_per_s"] for d in data], marker="o", label="queries/s")
        if all(d["ingest_docs_per_sec"] for d in data):
            a2b = a2.twinx()
            a2b.plot(xs, [d["ingest_docs_per_sec"] for d in data], marker="s", color="tab:green", label="index docs/s")
            a2b.set_ylabel("indexing docs/s")
        a2.set_xlabel(xlabel), a2.set_ylabel("query throughput (req/s)"), a2.grid(alpha=.3)
        fig.suptitle(f"{set_name}: median of repeats")
        fig.tight_layout()
        out = csv_path.parent / f"{set_name.lower()}.png"
        fig.savefig(out, dpi=150)
        plt.close(fig)
        outs.append(out)
    return outs


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("experiment", choices=["scalability", "availability"])
    ap.add_argument("run", nargs="?", help="availability run name")
    args = ap.parse_args(argv)
    if args.experiment == "scalability":
        for p in plot_scalability():
            print(p)
        return 0
    from scholarsearch.bench.availability import plot_run  # T23

    print(plot_run(args.run))
    return 0


if __name__ == "__main__":
    sys.exit(main())
