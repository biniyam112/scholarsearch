"""Autocomplete latency for T10 (docs/TASKS.md): p50 for 1-3 character prefixes, recorded as a result file.

    python -m scholarsearch.bench.autocomplete_latency --name full-run
    python -m scholarsearch.bench.autocomplete_latency --index papers --repeats 10 --fail-if-missed

The T10 target is a p50 under 100 ms. This command measures it against the live alias and writes
``results/autocomplete/<name>.json`` with the numbers and the environment (Elasticsearch version, heap
per node, index size and shards), so the figure can be quoted together with the hardware it came from.

* 6 prefixes each of 1, 2 and 3 characters, each sent ``--repeats`` times after one unrecorded warm-up pass;
* ``request_cache`` is off, so a repeated prefix is not answered from the shard request cache;
* client-side latency (what a caller sees, including parsing) and the server's own ``took`` are both
  recorded, split by prefix length, with p50, p95 and max;
* the done-when example, ``suggest(es, 'atten')``, is checked too: how many titles it returns and how long
  one call takes.

Exit code is 0 unless ``--fail-if-missed`` is given and the overall p50 is not under the target, so a miss
never blocks the rest of the full run.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from pathlib import Path
from typing import Any

from scholarsearch.bench import envinfo
from scholarsearch.search import autocomplete as ac

TARGET_MS = 100
PREFIXES: dict[int, list[str]] = {
    1: ["a", "e", "s", "t", "m", "d"],
    2: ["gr", "tr", "ne", "de", "st", "ma"],
    3: ["tra", "att", "lar", "gra", "mod", "dee"],
}
OUT_DIR = envinfo.REPO_ROOT / "results" / "autocomplete"


def summarize(values: list[float]) -> dict[str, float | int]:
    vals = sorted(values)
    return {"n": len(vals), "p50_ms": round(statistics.median(vals), 1),
            "p95_ms": round(vals[max(0, int(0.95 * len(vals)) - 1)], 1), "max_ms": round(vals[-1], 1)}


def one_request(es, index: str, prefix: str) -> tuple[float, float]:
    """(client-side ms, server took ms) for one suggest-style request, with the request cache off."""
    body = ac.suggest_body(prefix, size=8)  # same body suggest() sends (size 5 plus extras for de-duplication)
    t0 = time.perf_counter()
    resp = es.search(index=index, request_cache=False, **body)
    ac.parse_suggestions(resp)
    return (time.perf_counter() - t0) * 1000, float(resp.get("took", 0))


def measure(es, index: str = "papers", repeats: int = 10,
            prefixes: dict[int, list[str]] | None = None) -> dict[str, Any]:
    prefixes = prefixes or PREFIXES
    for group in prefixes.values():  # warm-up pass, not recorded
        for p in group:
            one_request(es, index, p)
    client_by_len: dict[int, dict] = {}
    took_by_len: dict[int, dict] = {}
    all_client: list[float] = []
    for n, group in prefixes.items():
        client, took = [], []
        for _ in range(repeats):
            for p in group:
                c, t = one_request(es, index, p)
                client.append(c)
                took.append(t)
        client_by_len[n], took_by_len[n] = summarize(client), summarize(took)
        all_client += client
    overall = summarize(all_client)
    titles = ac.suggest(es, "atten", index=index)
    t0 = time.perf_counter()
    ac.suggest(es, "atten", index=index)
    return {
        "target": f"p50 under {TARGET_MS} ms (docs/TASKS.md T10)",
        "index": index,
        "client_latency_ms_by_prefix_length": client_by_len,
        "server_took_ms_by_prefix_length": took_by_len,
        "overall_client": overall,
        "meets_target_overall_p50": overall["p50_ms"] < TARGET_MS,
        "atten": {"titles_returned": len(titles), "titles": [t.title for t in titles],
                  "one_call_ms": round((time.perf_counter() - t0) * 1000, 1)},
        "repeats_per_prefix": repeats, "prefixes": prefixes, "request_cache": False,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--index", default=None, help="index or alias to query (default: the configured alias)")
    ap.add_argument("--repeats", type=int, default=10)
    ap.add_argument("--name", help="result file name (default: <index>-<docs>docs)")
    ap.add_argument("--out-dir", type=Path, default=OUT_DIR)
    ap.add_argument("--fail-if-missed", action="store_true", help="exit 1 if the overall p50 is not under the target")
    args = ap.parse_args(argv)

    from scholarsearch.config import get_client, get_settings

    es = get_client().options(request_timeout=60)
    index = args.index or get_settings().index_alias
    result = {"timestamp": envinfo.now_iso(), **measure(es, index, args.repeats),
              "cluster": envinfo.cluster_env(es), "index_env": envinfo.index_env(es, index)}
    docs = (result["index_env"] or {}).get("docs")
    name = args.name or f"{index}-{docs}docs"
    args.out_dir.mkdir(parents=True, exist_ok=True)
    dest = args.out_dir / f"{name}.json"
    dest.write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")

    by = result["client_latency_ms_by_prefix_length"]
    print(f"{index} ({docs} docs): overall p50 {result['overall_client']['p50_ms']} ms, "
          f"p95 {result['overall_client']['p95_ms']} ms | p50 by prefix length "
          + ", ".join(f"{n}: {v['p50_ms']}" for n, v in by.items())
          + f" | 'atten': {result['atten']['titles_returned']} titles in {result['atten']['one_call_ms']} ms"
          + f" | target {'met' if result['meets_target_overall_p50'] else 'NOT met'} -> {dest}")
    return 1 if args.fail_if_missed and not result["meets_target_overall_p50"] else 0


if __name__ == "__main__":
    sys.exit(main())
