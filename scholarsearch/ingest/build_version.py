"""Build the next papers-vN beside the live one and swap the alias with zero downtime (T13, DESIGN.md §5.1).

    python -m scholarsearch.ingest.build_version --embeddings data/embeddings/cs300k-minilm.parquet
    python -m scholarsearch.ingest.build_version --rollback          # point `papers` back at the previous version

Steps:
 1. the alias must point at exactly one index (the current version, e.g. papers-v1)
 2. load the snapshot into the next version (papers-v2) with T07, embeddings joined, alias untouched
 3. verify the new index before it serves traffic (doc count, embedded count, vector field mapped)
 4. run search load on the alias, swap it atomically mid-run, and count failed requests (expected 0)
 5. record sizes: store per version, bytes per doc, and the per-field disk usage of `embedding`
    (``_disk_usage`` API) for the report's "cost of vectors"

Old versions are kept for rollback; delete them by hand once v2 is accepted.
Results: results/index_versions/<new>.json
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from pathlib import Path
from typing import Any

from scholarsearch.ingest import index_admin as ia

RESULTS = ia.REPO_ROOT / "results" / "index_versions"


# ---------------------------------------------------------------- pure checks

def verify_new_index(old: dict[str, Any], new: dict[str, Any], expected_embedded: int | None,
                     tolerance: float = 0.001) -> list[str]:
    """Return problems that should block the swap (empty list = OK).

    ``old``/``new`` are ``{"docs": int, "embedded": int, "has_vector_field": bool}``.
    The new version must hold (almost) the same papers as the old one: it is the
    same snapshot, so more than ``tolerance`` difference means a broken load.
    """
    problems = []
    if new["docs"] == 0:
        problems.append("new index is empty")
    elif old["docs"] and abs(new["docs"] - old["docs"]) / old["docs"] > tolerance:
        problems.append(f"doc count changed too much: {old['docs']:,} -> {new['docs']:,}")
    if expected_embedded is not None:
        if new["embedded"] == 0:
            problems.append("no document has an embedding")
        elif abs(new["embedded"] - expected_embedded) / expected_embedded > 0.01:
            problems.append(f"embedded docs {new['embedded']:,} vs {expected_embedded:,} vectors in the file")
        if not new["has_vector_field"]:
            problems.append("embedding field is not mapped as dense_vector")
    return problems


def parse_field_disk_usage(resp: dict[str, Any], index: str, fields: list[str]) -> dict[str, Any]:
    """Pick per-field totals out of an ``_disk_usage`` response."""
    body = resp[index]
    out: dict[str, Any] = {"total_bytes": body.get("store_size_in_bytes")}
    all_fields = body.get("fields", {})
    for f in fields:
        hits = {k: v for k, v in all_fields.items() if k == f or k.startswith(f + ".")}
        out[f] = {k: {"total_bytes": v.get("total_in_bytes"),
                      "knn_vectors_bytes": v.get("knn_vectors_in_bytes"),
                      "inverted_index_bytes": (v.get("inverted_index") or {}).get("total_in_bytes")}
                  for k, v in hits.items()}
    return out


def summarize_swap(records, t_swap: float) -> dict[str, Any]:
    before = [r for r in records if r.t < t_swap]
    after = [r for r in records if r.t >= t_swap]
    return {
        "requests_before": len(before), "requests_after": len(after),
        "failed_before": sum(not r.ok for r in before), "failed_after": sum(not r.ok for r in after),
        "errors": sorted({r.error for r in records if not r.ok}),
    }


# ---------------------------------------------------------------- cluster steps

def index_facts(es, index: str) -> dict[str, Any]:
    mapping = es.indices.get_mapping(index=index)[index]["mappings"]["properties"]
    stats = es.indices.stats(index=index, metric="docs,store")["indices"][index]
    docs = stats["primaries"]["docs"]["count"]
    return {
        "index": index,
        "docs": docs,
        "embedded": es.count(index=index, query={"term": {"has_embedding": True}})["count"],
        "has_vector_field": mapping.get("embedding", {}).get("type") == "dense_vector",
        "pri_store_bytes": stats["primaries"]["store"]["size_in_bytes"],
        "store_bytes": stats["total"]["store"]["size_in_bytes"],
        "bytes_per_doc": round(stats["primaries"]["store"]["size_in_bytes"] / docs, 1) if docs else None,
    }


def field_disk_usage(es, index: str, fields: list[str]) -> dict[str, Any]:
    import warnings

    try:
        with warnings.catch_warnings():  # _disk_usage is "technical preview"; we know, it is read-only
            warnings.simplefilter("ignore")
            resp = es.indices.disk_usage(index=index, run_expensive_tasks=True)
        return parse_field_disk_usage(resp, index, fields)
    except Exception as exc:  # expensive API: never fail the build over it
        return {"error": f"{type(exc).__name__}: {exc}"[:200]}


def swap_under_load(es, new_index: str, alias: str, clients: int = 2, before_s: float = 5,
                    after_s: float = 5) -> dict[str, Any]:
    """Run the T16 query mix on the alias and swap it mid-run."""
    from scholarsearch.bench import loadgen

    stop = threading.Event()
    cfg = loadgen.LoadConfig(index=alias, clients=clients, duration=before_s + after_s + 30, warmup=0,
                             name=f"swap-{new_index}")
    out: dict[str, Any] = {}
    th = threading.Thread(target=lambda: out.update(zip(("records", "marks"), loadgen.run_load(es, cfg, stop=stop))))
    th.start()
    time.sleep(before_s)
    t_swap = time.time()
    t0 = time.perf_counter()
    old = ia.swap_alias(es, new_index, alias)
    swap_ms = (time.perf_counter() - t0) * 1000
    time.sleep(after_s)
    stop.set()
    th.join()
    served_by = {h["_index"] for h in es.search(index=alias, size=5, query={"match_all": {}})["hits"]["hits"]}
    return {"previous": old, "swap_call_ms": round(swap_ms, 1), "served_by_after": sorted(served_by),
            **summarize_swap(out.get("records", []), t_swap)}


# ---------------------------------------------------------------- main

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--embeddings", type=Path, help="parquet from T12 (omit to rebuild without vectors)")
    ap.add_argument("--subset", default="full", choices=["250k", "1m", "cs300k", "full"])
    ap.add_argument("--alias", default=ia.DEFAULT_ALIAS)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--clients", type=int, default=2, help="search clients during the swap")
    ap.add_argument("--force", action="store_true", help="swap even if verification finds problems")
    ap.add_argument("--rollback", action="store_true", help="point the alias at the previous version and exit")
    args = ap.parse_args(argv)

    from scholarsearch.config import get_client
    from scholarsearch.ingest import load

    es = get_client()
    current = ia.alias_targets(es, args.alias)
    if len(current) != 1:
        print(f"alias {args.alias} must point at exactly one index, found {current}", file=sys.stderr)
        return 1
    current = current[0]

    if args.rollback:
        versions = sorted(es.indices.get(index="papers-v*").keys(), key=lambda n: int(n.rsplit("v", 1)[1]))
        older = [v for v in versions if int(v.rsplit("v", 1)[1]) < int(current.rsplit("v", 1)[1])]
        if not older:
            print("no older version to roll back to", file=sys.stderr)
            return 1
        ia.swap_alias(es, older[-1], args.alias)
        print(f"alias {args.alias}: {current} -> {older[-1]}")
        return 0

    new = ia.next_version(es)
    load_args = ["--subset", args.subset, "--index", new, "--no-swap", "--workers", str(args.workers),
                 "--run-name", f"build-{new}"]
    if args.embeddings:
        load_args += ["--embeddings", str(args.embeddings)]
    print(f"building {new} next to {current} (alias {args.alias} keeps serving {current})")
    rc = load.main(load_args)
    if rc not in (0, 2):
        return rc

    expected = len(load.Embeddings(args.embeddings)) if args.embeddings else None
    old_f, new_f = index_facts(es, current), index_facts(es, new)
    problems = verify_new_index(old_f, new_f, expected)
    if problems and not args.force:
        print("NOT swapping:\n  " + "\n  ".join(problems), file=sys.stderr)
        return 1

    swap = swap_under_load(es, new, args.alias, clients=args.clients)
    record = {
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "old": old_f, "new": new_f, "problems": problems, "swap": swap,
        "vector_cost_pri_bytes": new_f["pri_store_bytes"] - old_f["pri_store_bytes"],
        "disk_usage": {current: field_disk_usage(es, current, ["title", "abstract"]),
                       new: field_disk_usage(es, new, ["embedding", "title", "abstract"])},
    }
    RESULTS.mkdir(parents=True, exist_ok=True)
    out = RESULTS / f"{new}.json"
    out.write_text(json.dumps(record, indent=2, default=str), encoding="utf-8")
    print(f"alias {args.alias}: {current} -> {new}; failed requests during swap: "
          f"{swap['failed_before'] + swap['failed_after']}; vectors added "
          f"{record['vector_cost_pri_bytes'] / 1e6:,.0f} MB primary -> {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
