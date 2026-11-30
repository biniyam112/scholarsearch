"""num_candidates tuning for approximate kNN (T14, DESIGN.md §7.2).

For a set of dev queries, compares approximate kNN (at several ``num_candidates``
values) against the exact ``script_score`` ground truth, reporting recall@10 and
latency. Pick the smallest ``num_candidates`` with recall@10 >= 0.95, set it as
``vector.DEFAULT_NUM_CANDIDATES`` and in DESIGN §7.2.

Needs a live cluster with vectors indexed (T13), so it is a run step, not a unit
test. Writes ``results/knn_tuning.csv``.

  python -m scholarsearch.search.knn_tuning
"""

from __future__ import annotations

import csv
import statistics
import time
from pathlib import Path

from scholarsearch.config import get_settings
from scholarsearch.models import Filters
from scholarsearch.search.vector import build_exact_query, build_knn_query, recall_at_k

try:  # T12 query embedder (see vector.py)
    from scholarsearch.embed.query import embed_query
except Exception:  # pragma: no cover
    from scholarsearch.search.vector import embed_query

CANDIDATES = [50, 100, 200, 500]

# Dev queries (kept separate from the 30 evaluation queries, DESIGN §8.1).
DEV_QUERIES = [
    "diffusion models for image generation",
    "retrieval augmented generation for question answering",
    "graph neural networks for molecules",
    "differential privacy in federated learning",
    "transformer attention efficiency",
    "reinforcement learning from human feedback",
    "self-supervised speech representation learning",
    "neural architecture search",
    "out of distribution detection",
    "knowledge distillation for compression",
]


def _hit_ids(resp: dict) -> list[str]:
    return [
        (h.get("_source", {}).get("arxiv_id") or h.get("_id"))
        for h in resp.get("hits", {}).get("hits", [])
    ]


def tune(es, queries=DEV_QUERIES, candidates=CANDIDATES, k=10, filters=None) -> list[dict]:
    filters = filters or Filters(only_embedded=True)
    index = get_settings().index_alias
    query_vectors = [embed_query(q) for q in queries]

    # Exact ground truth per query.
    exact_ids = [
        _hit_ids(es.search(index=index, **build_exact_query(qv, filters, k)))
        for qv in query_vectors
    ]

    rows: list[dict] = []
    for nc in candidates:
        recalls: list[float] = []
        latencies_ms: list[float] = []
        for qv, exact in zip(query_vectors, exact_ids):
            body = build_knn_query(qv, filters, k=k, num_candidates=nc)
            t0 = time.perf_counter()
            resp = es.search(index=index, **body)
            latencies_ms.append((time.perf_counter() - t0) * 1000)
            recalls.append(recall_at_k(_hit_ids(resp), exact, k))
        latencies_ms.sort()
        rows.append(
            {
                "num_candidates": nc,
                "recall_at_10": round(statistics.fmean(recalls), 4),
                "p50_latency_ms": round(_pct(latencies_ms, 0.50), 2),
                "p95_latency_ms": round(_pct(latencies_ms, 0.95), 2),
                "queries": len(queries),
            }
        )
    return rows


def _pct(sorted_vals: list[float], q: float) -> float:
    if not sorted_vals:
        return float("nan")
    idx = min(len(sorted_vals) - 1, max(0, round(q * len(sorted_vals)) - 1))
    return sorted_vals[idx]


def write_csv(rows: list[dict], out: str | Path = "results/knn_tuning.csv") -> Path:
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)
    return out


def main(argv: list[str] | None = None) -> int:
    from scholarsearch.config import get_client

    es = get_client()
    rows = tune(es)
    out = write_csv(rows)
    for r in rows:
        print(r)
    chosen = next((r["num_candidates"] for r in rows if r["recall_at_10"] >= 0.95), rows[-1]["num_candidates"])
    print(f"\nsmallest num_candidates with recall@10 >= 0.95: {chosen}")
    print(f"wrote {out} — set vector.DEFAULT_NUM_CANDIDATES and DESIGN §7.2 to {chosen}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
