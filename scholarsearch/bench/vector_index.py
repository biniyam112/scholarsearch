"""T24 (stretch): vector index options - hnsw vs int8_hnsw vs bbq_hnsw (DESIGN.md §6).

    python -m scholarsearch.bench.vector_index --n 50000 --queries 500

Builds three throwaway indices over the SAME CS vectors, differing only in
``index_options.type`` (m / ef_construction held at the production 16 / 100,
similarity dot_product). For each it measures, against an exact brute-force
baseline computed in numpy:

  Recall@10   mean overlap of approximate top-10 with the exact top-10
  p50 / p95   kNN query latency (ms)
  store       on-disk size of the index (MiB)

Query vectors are a seeded sample of the corpus vectors themselves (the doc's
own vector is excluded from both the exact and approximate top-10, so recall
is measured over genuine neighbours). The indices are deleted at the end
(``--keep`` to inspect them); nothing touches the live ``papers`` alias.

Outputs results/vector_index.csv and results/vector_index.png (a report table).
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import numpy as np
from elasticsearch import helpers

from scholarsearch.config import get_client, get_settings

RESULTS = Path(__file__).resolve().parents[2] / "results"
FIELD = "embedding"
DIMS = 384
SIMILARITY = "dot_product"
M, EF_CONSTRUCTION = 16, 100
INDEX_TYPES = ("hnsw", "int8_hnsw", "bbq_hnsw")
PREFIX = "t24_vecidx_"


# ---------------------------------------------------------------- data

def pull_vectors(es, n: int) -> tuple[list[str], np.ndarray]:
    """First `n` embedded CS vectors (scroll order; stable within the single-shard index)."""
    ids: list[str] = []
    vecs: list[list[float]] = []
    for h in helpers.scan(es, index=get_settings().index_alias, size=1000, preserve_order=False,
                          query={"query": {"term": {"has_embedding": True}}, "_source": [FIELD]}):
        ids.append(h["_id"])
        vecs.append(h["_source"][FIELD])
        if len(ids) >= n:
            break
    arr = np.asarray(vecs, dtype=np.float32)
    print(f"pulled {len(ids)} vectors ({arr.shape})")
    return ids, arr


# ---------------------------------------------------------------- indexing

def create_index(es, name: str, index_type: str) -> None:
    if es.indices.exists(index=name):
        es.indices.delete(index=name)
    es.indices.create(
        index=name,
        settings={"number_of_shards": 1, "number_of_replicas": 0, "refresh_interval": "-1"},
        mappings={"properties": {FIELD: {
            "type": "dense_vector", "dims": DIMS, "index": True, "similarity": SIMILARITY,
            "index_options": {"type": index_type, "m": M, "ef_construction": EF_CONSTRUCTION},
        }}},
    )


def load_index(es, name: str, ids: list[str], vecs: np.ndarray) -> None:
    def actions():
        for i, doc_id in enumerate(ids):
            yield {"_index": name, "_id": doc_id, FIELD: vecs[i].tolist()}
    helpers.bulk(es.options(request_timeout=300), actions(), chunk_size=1000, refresh=False)
    es.indices.refresh(index=name)
    es.options(request_timeout=600).indices.forcemerge(index=name, max_num_segments=1)


def store_mib(es, name: str) -> float:
    s = es.indices.stats(index=name)["indices"][name]["total"]["store"]["size_in_bytes"]
    return s / (1024 * 1024)


# ---------------------------------------------------------------- evaluation

def exact_top_k(vecs: np.ndarray, q_idx: np.ndarray, k: int) -> list[set[int]]:
    """Brute-force top-k neighbour row-indices for each query, excluding the query itself."""
    out = []
    for qi in q_idx:
        scores = vecs @ vecs[qi]
        order = np.argpartition(-scores, k + 1)[: k + 1]
        order = order[np.argsort(-scores[order])]
        out.append([int(j) for j in order if j != qi][:k])
    return [set(r) for r in out]


def eval_index(es, name: str, ids: list[str], vecs: np.ndarray, q_idx: np.ndarray,
               exact: list[set[int]], k: int, num_candidates: int) -> dict:
    id_to_row = {d: i for i, d in enumerate(ids)}
    # warmup
    for qi in q_idx[:20]:
        es.search(index=name, knn={"field": FIELD, "query_vector": vecs[qi].tolist(),
                                   "k": k + 1, "num_candidates": num_candidates}, size=k + 1, source=False)
    latencies, recalls = [], []
    for n, qi in enumerate(q_idx):
        t0 = time.perf_counter()
        resp = es.search(index=name, knn={"field": FIELD, "query_vector": vecs[qi].tolist(),
                                          "k": k + 1, "num_candidates": num_candidates},
                         size=k + 1, source=False)
        latencies.append((time.perf_counter() - t0) * 1000)
        got = [id_to_row[h["_id"]] for h in resp["hits"]["hits"] if h["_id"] in id_to_row]
        got = [r for r in got if r != qi][:k]
        recalls.append(len(set(got) & exact[n]) / k)
    lat = np.array(latencies)
    return {
        "index_type": name[len(PREFIX):],
        "recall_at_10": round(float(np.mean(recalls)), 4),
        "p50_ms": round(float(np.percentile(lat, 50)), 2),
        "p95_ms": round(float(np.percentile(lat, 95)), 2),
        "store_mib": round(store_mib(es, name), 1),
    }


# ---------------------------------------------------------------- output

def write_csv(rows: list[dict], path: Path, meta: dict) -> None:
    import csv
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["index_type", "recall_at_10", "p50_ms", "p95_ms", "store_mib"])
        w.writeheader()
        w.writerows(rows)
        fh.write(f"\n# corpus={meta['n']} queries={meta['queries']} k={meta['k']} "
                 f"num_candidates={meta['num_candidates']} m={M} ef_construction={EF_CONSTRUCTION} "
                 f"similarity={SIMILARITY} dims={DIMS}\n")


def plot(rows: list[dict], path: Path) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    names = [r["index_type"] for r in rows]
    x = np.arange(len(names))
    fig, axes = plt.subplots(1, 3, figsize=(12, 4))
    specs = [("recall_at_10", "Recall@10", (0, 1.02), "#54A24B"),
             ("p50_ms", "p50 latency (ms)", None, "#4C78A8"),
             ("store_mib", "store size (MiB)", None, "#F58518")]
    for ax, (key, label, ylim, color) in zip(axes, specs):
        vals = [r[key] for r in rows]
        bars = ax.bar(x, vals, color=color, width=0.6)
        ax.set_xticks(x)
        ax.set_xticklabels(names, rotation=10)
        ax.set_title(label)
        if ylim:
            ax.set_ylim(*ylim)
        ax.grid(axis="y", alpha=0.3)
        ax.bar_label(bars, fmt="%.2f", padding=2, fontsize=9)
    fig.suptitle("T24: vector index options (same vectors, m=16/ef=100)")
    fig.tight_layout()
    fig.savefig(path, dpi=130)
    print("wrote", path)


# ---------------------------------------------------------------- main

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--n", type=int, default=50000, help="corpus size (CS vectors)")
    ap.add_argument("--queries", type=int, default=500, help="number of query vectors")
    ap.add_argument("--num-candidates", type=int, default=100)
    ap.add_argument("--k", type=int, default=10)
    ap.add_argument("--seed", type=int, default=2026)
    ap.add_argument("--keep", action="store_true", help="do not delete the throwaway indices")
    ap.add_argument("--no-plot", action="store_true")
    args = ap.parse_args(argv)

    es = get_client()
    if es.count(index="papers", query={"term": {"has_embedding": True}})["count"] < args.n:
        print("fewer embedded papers than --n; lower --n", file=sys.stderr)
        return 1

    ids, vecs = pull_vectors(es, args.n)
    rng = np.random.default_rng(args.seed)
    q_idx = rng.choice(len(ids), size=min(args.queries, len(ids)), replace=False)
    print(f"computing exact top-{args.k} for {len(q_idx)} queries...")
    exact = exact_top_k(vecs, q_idx, args.k)

    rows, created = [], []
    try:
        for t in INDEX_TYPES:
            name = PREFIX + t
            print(f"\n[{t}] building...")
            create_index(es, name, t)
            created.append(name)
            load_index(es, name, ids, vecs)
            row = eval_index(es, name, ids, vecs, q_idx, exact, args.k, args.num_candidates)
            print(f"[{t}] recall@{args.k}={row['recall_at_10']} p50={row['p50_ms']}ms "
                  f"p95={row['p95_ms']}ms store={row['store_mib']}MiB")
            rows.append(row)
    finally:
        if not args.keep:
            for name in created:
                es.indices.delete(index=name, ignore_unavailable=True)
            print(f"\ndeleted {len(created)} throwaway indices")

    print(f"\n{'index_type':12} {'recall@10':>10} {'p50_ms':>8} {'p95_ms':>8} {'store_MiB':>10}")
    for r in rows:
        print(f"{r['index_type']:12} {r['recall_at_10']:>10} {r['p50_ms']:>8} {r['p95_ms']:>8} {r['store_mib']:>10}")

    meta = {"n": args.n, "queries": len(q_idx), "k": args.k, "num_candidates": args.num_candidates}
    write_csv(rows, RESULTS / "vector_index.csv", meta)
    print("wrote", RESULTS / "vector_index.csv")
    if not args.no_plot:
        plot(rows, RESULTS / "vector_index.png")
    return 0


if __name__ == "__main__":
    sys.exit(main())
