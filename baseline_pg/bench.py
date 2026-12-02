"""Benchmark the Postgres baseline (T19, DESIGN §8.4).

Runs the shared keyword query mix (queries.txt — the same list the T16 load
generator uses) against ``papers`` and records p50/p95 latency for:

* **keyword search** — ``websearch_to_tsquery`` + ``ts_rank_cd``, top-k, and
* **facet GROUP BY** — ``GROUP BY unnest(categories)`` (the category facet).

Writes ``results/postgres/latency-<size>.csv`` (per-operation and per-query
rows) so the three sizes can be compared against Elasticsearch.

    python -m baseline_pg.bench --size 250k
"""
from __future__ import annotations

import argparse
import csv
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_DSN = "postgresql://postgres:postgres@localhost:5433/scholar"
QUERIES = HERE / "queries.txt"

# Keyword search: weighted tsvector match ranked by ts_rank_cd, top-k (DESIGN §8.4).
SEARCH_SQL = """
SELECT arxiv_id, ts_rank_cd(tsv, query) AS rank
FROM papers, websearch_to_tsquery('english', %s) query
WHERE tsv @@ query
ORDER BY rank DESC
LIMIT %s
"""

# Category facet: GROUP BY over unnest(categories), top buckets by count.
FACET_SQL = """
SELECT c AS category, count(*) AS n
FROM papers, unnest(categories) AS c
GROUP BY c
ORDER BY n DESC
LIMIT %s
"""


# --- pure helpers (unit tested, no DB) --------------------------------------


def load_queries(path: str | Path) -> list[str]:
    """Read one query per line, skipping blanks and ``#`` comments."""
    out = []
    for ln in Path(path).read_text().splitlines():
        ln = ln.strip()
        if ln and not ln.startswith("#"):
            out.append(ln)
    return out


def percentile(values: list[float], p: float) -> float:
    """``p``-th percentile (0–100) by linear interpolation; [] -> 0.0."""
    if not values:
        return 0.0
    xs = sorted(values)
    if len(xs) == 1:
        return xs[0]
    rank = (p / 100.0) * (len(xs) - 1)
    lo = int(rank)
    frac = rank - lo
    if lo + 1 >= len(xs):
        return xs[-1]
    return xs[lo] + frac * (xs[lo + 1] - xs[lo])


# --- DB bench ---------------------------------------------------------------


def _time_query(cur, sql: str, params: tuple) -> tuple[float, int]:
    t0 = time.perf_counter()
    cur.execute(sql, params)
    rows = cur.fetchall()
    return (time.perf_counter() - t0) * 1000.0, len(rows)


def run_bench(dsn: str, queries: list[str], repeats: int, topk: int) -> list[dict]:
    import psycopg

    rows_out: list[dict] = []
    with psycopg.connect(dsn) as conn, conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM papers")
        total = cur.fetchone()[0]
        print(f"table has {total:,} rows; {len(queries)} queries x {repeats} repeats", flush=True)

        # keyword search: warm up once per query, then time `repeats` runs.
        all_search: list[float] = []
        for q in queries:
            _time_query(cur, SEARCH_SQL, (q, topk))  # warmup
            lats = []
            hits = 0
            for _ in range(repeats):
                ms, hits = _time_query(cur, SEARCH_SQL, (q, topk))
                lats.append(ms)
            all_search.extend(lats)
            rows_out.append({
                "operation": "keyword_search", "query": q, "runs": repeats,
                "p50_ms": round(percentile(lats, 50), 3),
                "p95_ms": round(percentile(lats, 95), 3), "hits": hits,
            })

        # facet GROUP BY: warm up, then time.
        _time_query(cur, FACET_SQL, (20,))
        facet_lats = []
        nbuckets = 0
        for _ in range(repeats):
            ms, nbuckets = _time_query(cur, FACET_SQL, (20,))
            facet_lats.append(ms)

    # summary rows first
    summary = [
        {"operation": "keyword_search:ALL", "query": f"{len(queries)} queries",
         "runs": len(all_search), "p50_ms": round(percentile(all_search, 50), 3),
         "p95_ms": round(percentile(all_search, 95), 3), "hits": total},
        {"operation": "facet_group_by", "query": "unnest(categories) top20",
         "runs": repeats, "p50_ms": round(percentile(facet_lats, 50), 3),
         "p95_ms": round(percentile(facet_lats, 95), 3), "hits": nbuckets},
    ]
    return summary + rows_out


def write_csv(rows: list[dict], out: Path) -> Path:
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["operation", "query", "runs", "p50_ms", "p95_ms", "hits"])
        w.writeheader()
        w.writerows(rows)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Benchmark the Postgres baseline (T19).")
    ap.add_argument("--size", default="250k", help="label for the output filename")
    ap.add_argument("--dsn", default=DEFAULT_DSN)
    ap.add_argument("--queries", default=str(QUERIES))
    ap.add_argument("--repeats", type=int, default=20)
    ap.add_argument("--topk", type=int, default=10)
    ap.add_argument("--out-dir", default="results/postgres")
    args = ap.parse_args(argv)

    queries = load_queries(args.queries)
    rows = run_bench(args.dsn, queries, args.repeats, args.topk)
    out = write_csv(rows, Path(args.out_dir) / f"latency-{args.size}.csv")

    s = rows[0]
    f = rows[1]
    print(f"keyword_search p50={s['p50_ms']}ms p95={s['p95_ms']}ms "
          f"| facet p50={f['p50_ms']}ms p95={f['p95_ms']}ms", flush=True)
    print(f"wrote {out}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
