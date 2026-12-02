"""Stream the arXiv snapshot into Elasticsearch with the Bulk API (T07, DESIGN.md §6.2).

    snapshot.jsonl --stream--> to_doc() --> N workers x streaming_bulk --> index

Examples (repo root, cluster up, .env filled in):

    # 10k-paper sample into a fresh papers-vN, then point the `papers` alias at it
    python -m scholarsearch.ingest.load --limit 10000

    # deterministic subsets built by T03 (data/subsets/ids-*.txt)
    python -m scholarsearch.ingest.load --subset 250k
    python -m scholarsearch.ingest.load --subset full

    # papers-v2 with the CS embeddings joined in (T13)
    python -m scholarsearch.ingest.load --subset full --embeddings data/embeddings/cs300k-minilm.parquet

    # benchmark index for the scalability runs (T22): explicit shards/replicas, no alias swap,
    # production settings (no bulk-mode toggling) so throughput reflects a live cluster
    python -m scholarsearch.ingest.load --subset 1m --index bench-1m-3p1r-n3 --shards 3 --replicas 1 --prod-settings

Every run writes a JSON record (docs/s, failures, store size, settings) to
``results/ingest/`` for the scalability experiment.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import threading
import time
from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator

from scholarsearch.ingest import index_admin as ia
from scholarsearch.ingest.clean import to_doc

REPO_ROOT = ia.REPO_ROOT
SUBSETS_DIR = REPO_ROOT / "data" / "subsets"


# ---------------------------------------------------------------- reading

def iter_jsonl(path: Path) -> Iterator[dict[str, Any]]:
    with path.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                yield json.loads(line)


def read_ids(path: Path) -> set[str]:
    with path.open("r", encoding="utf-8") as fh:
        return {line.strip() for line in fh if line.strip()}


class Embeddings:
    """arxiv_id -> unit vector, held as one float32 matrix (not Python lists: ~0.5 GB vs ~3 GB)."""

    def __init__(self, path: Path, tolerance: float = 1e-3):
        import numpy as np
        import pyarrow.parquet as pq

        table = pq.read_table(path, columns=["arxiv_id", "embedding"])
        ids = table.column("arxiv_id").to_pylist()
        emb = table.column("embedding").combine_chunks()
        self.matrix = np.asarray(emb.values.to_numpy(zero_copy_only=False), dtype=np.float32).reshape(len(ids), -1)
        if self.matrix.shape[1] != 384:
            raise ValueError(f"expected 384-dim vectors, got {self.matrix.shape[1]}")
        norms = np.linalg.norm(self.matrix, axis=1)
        self.bad = int((abs(norms - 1.0) > tolerance).sum())  # dot_product needs unit length
        self.row = {aid: i for i, aid in enumerate(ids)}
        self.path = path

    def get(self, arxiv_id: str) -> list[float] | None:
        i = self.row.get(arxiv_id)
        return None if i is None else self.matrix[i].tolist()

    def __len__(self) -> int:
        return len(self.row)


# ---------------------------------------------------------------- actions

@dataclass
class Stats:
    read: int = 0
    skipped_subset: int = 0
    invalid: int = 0
    with_embedding: int = 0
    unknown_archives: Counter = field(default_factory=Counter)


def iter_actions(records: Iterable[dict], index: str, stats: Stats, ids: set[str] | None = None,
                 embeddings: Embeddings | None = None, embedded_only: bool = False,
                 limit: int | None = None) -> Iterator[dict[str, Any]]:
    """Yield bulk ``index`` actions with ``_id`` = arXiv id (idempotent re-runs)."""
    produced = 0
    for rec in records:
        stats.read += 1
        if ids is not None and (rec.get("id") or "").strip() not in ids:
            stats.skipped_subset += 1
            continue
        out = to_doc(rec)
        if out is None:
            stats.invalid += 1
            continue
        arxiv_id, doc = out
        if "groups" not in doc:
            stats.unknown_archives.update(doc["archives"])
        if embeddings is not None:
            vec = embeddings.get(arxiv_id)
            if vec is not None:
                doc["embedding"] = vec
                doc["has_embedding"] = True
                stats.with_embedding += 1
            elif embedded_only:
                continue
        yield {"_op_type": "index", "_index": index, "_id": arxiv_id, "_source": doc}
        produced += 1
        if limit is not None and produced >= limit:
            return


class _LockedIter:
    """Lets several bulk workers pull from one generator safely."""

    def __init__(self, it: Iterator):
        self._it, self._lock = it, threading.Lock()

    def __iter__(self):
        return self

    def __next__(self):
        with self._lock:
            return next(self._it)


def bulk_load(es, actions: Iterator[dict], workers: int = 4, chunk_size: int = 500,
              max_chunk_bytes: int = 10 * 1024 * 1024, progress_every: int = 50_000) -> tuple[int, list[dict]]:
    """Run ``workers`` threads of ``streaming_bulk`` over one shared action stream.

    ``streaming_bulk`` retries 429 rejections with exponential backoff, which
    ``parallel_bulk`` does not (DESIGN.md §6.2). Returns (ok_count, errors).
    """
    from elasticsearch import helpers

    shared = _LockedIter(iter(actions))
    lock = threading.Lock()
    ok_total = 0
    errors: list[dict] = []
    t0 = time.perf_counter()

    def work():
        nonlocal ok_total
        for ok, item in helpers.streaming_bulk(
            es, shared, chunk_size=chunk_size, max_chunk_bytes=max_chunk_bytes,
            max_retries=5, initial_backoff=1, max_backoff=30,
            raise_on_error=False, raise_on_exception=False, yield_ok=True,
        ):
            with lock:
                if ok:
                    ok_total += 1
                    if progress_every and ok_total % progress_every == 0:
                        rate = ok_total / (time.perf_counter() - t0)
                        print(f"  {ok_total:,} docs  {rate:,.0f} docs/s", flush=True)
                elif len(errors) < 1000:
                    errors.append(item)

    threads = [threading.Thread(target=work, name=f"bulk-{i}") for i in range(workers)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return ok_total, errors


# ---------------------------------------------------------------- run record

def _git_commit() -> str | None:
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True,
                              text=True, cwd=REPO_ROOT, timeout=5).stdout.strip() or None
    except Exception:
        return None


def cluster_env(es) -> dict[str, Any]:
    info = es.info()
    nodes = es.nodes.info(metric="jvm")["nodes"].values()
    return {
        "es_version": info["version"]["number"],
        "nodes": len(nodes),
        "heap_max_bytes": sorted({n["jvm"]["mem"]["heap_max_in_bytes"] for n in nodes}),
    }


def index_stats(es, index: str) -> dict[str, Any]:
    s = es.indices.stats(index=index, metric="docs,store")["indices"][index]
    settings = es.indices.get_settings(index=index)[index]["settings"]["index"]
    docs = s["primaries"]["docs"]["count"]
    pri = s["primaries"]["store"]["size_in_bytes"]
    return {
        "docs": docs,
        "store_bytes": s["total"]["store"]["size_in_bytes"],
        "pri_store_bytes": pri,
        "bytes_per_doc": round(pri / docs, 1) if docs else None,
        "shards": int(settings["number_of_shards"]),
        "replicas": int(settings["number_of_replicas"]),
    }


# ---------------------------------------------------------------- main

def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--snapshot", type=Path,
                    default=Path(os.environ.get("ARXIV_SNAPSHOT", "data/raw/arxiv-metadata-oai-snapshot.json")))
    sel = ap.add_mutually_exclusive_group()
    sel.add_argument("--subset", choices=["250k", "500k", "1m", "cs300k", "full"], default="full",
                     help="ID list from data/subsets/ (T03); 'full' loads everything")
    sel.add_argument("--ids-file", type=Path, help="custom ID list, one arXiv id per line")
    ap.add_argument("--limit", type=int, help="stop after N documents (e.g. 10000 for a dev sample)")
    ap.add_argument("--index", help="target index; default: next papers-vN and swap the alias to it")
    ap.add_argument("--alias", default=ia.DEFAULT_ALIAS)
    ap.add_argument("--no-swap", action="store_true", help="do not move the alias after loading")
    ap.add_argument("--shards", type=int, help="override number_of_shards at creation")
    ap.add_argument("--replicas", type=int, default=1, help="replicas after the load (default 1)")
    ap.add_argument("--embeddings", type=Path, help="parquet with arxiv_id + embedding (T12)")
    ap.add_argument("--embedded-only", action="store_true", help="only load papers that have a vector")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--chunk-size", type=int, default=500)
    ap.add_argument("--prod-settings", action="store_true",
                    help="keep refresh 1s / replicas during the load (benchmark mode)")
    ap.add_argument("--forcemerge", action="store_true", help="force merge to 5 segments after the load")
    ap.add_argument("--results-dir", type=Path, default=REPO_ROOT / "results" / "ingest")
    ap.add_argument("--run-name", help="label stored in the run record")
    return ap.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    from scholarsearch.config import get_client

    if not args.snapshot.exists():
        print(f"snapshot not found: {args.snapshot} (see docs/data-profile.md)", file=sys.stderr)
        return 1

    ids = None
    if args.ids_file:
        ids = read_ids(args.ids_file)
    elif args.subset != "full":
        p = SUBSETS_DIR / f"ids-{args.subset}.txt"
        if not p.exists():
            print(f"{p} missing: run `python -m scholarsearch.subsets` first (T03)", file=sys.stderr)
            return 1
        ids = read_ids(p)

    embeddings = Embeddings(args.embeddings) if args.embeddings else None
    if embeddings is not None:
        print(f"embeddings: {len(embeddings):,} vectors, {embeddings.bad} not unit length")
        if embeddings.bad:
            print("refusing to load non-normalized vectors (dot_product requires unit length)", file=sys.stderr)
            return 1

    es = get_client()
    ia.put_synonyms(es)   # templates must exist before the index is created
    ia.put_templates(es)

    index = args.index or ia.next_version(es)
    if es.indices.exists(index=index):
        print(f"index {index} exists; re-running overwrites documents by _id")
    else:
        ia.create_index(es, index, shards=args.shards, replicas=args.replicas)
    swap = not args.no_swap and index.startswith("papers-")

    if not args.prod_settings:
        ia.bulk_mode(es, index, on=True)

    stats = Stats()
    actions = iter_actions(iter_jsonl(args.snapshot), index, stats, ids=ids, embeddings=embeddings,
                           embedded_only=args.embedded_only, limit=args.limit)
    print(f"loading into {index}: subset={args.ids_file or args.subset} limit={args.limit} "
          f"workers={args.workers} chunk={args.chunk_size} prod_settings={args.prod_settings}")
    t0 = time.perf_counter()
    ok, errors = bulk_load(es, actions, workers=args.workers, chunk_size=args.chunk_size)
    load_s = time.perf_counter() - t0

    if not args.prod_settings:
        ia.bulk_mode(es, index, on=False, replicas=args.replicas)
    es.indices.refresh(index=index)
    t1 = time.perf_counter()
    es.cluster.health(index=index, wait_for_status="green", timeout="30m")
    green_s = time.perf_counter() - t1
    if args.forcemerge:
        es.indices.forcemerge(index=index, max_num_segments=5)
    old = ia.swap_alias(es, index, args.alias) if swap else None

    record = {
        "run_name": args.run_name,
        "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "git_commit": _git_commit(),
        "index": index,
        "alias_swapped_from": old,
        "subset": str(args.ids_file) if args.ids_file else args.subset,
        "limit": args.limit,
        "docs_ok": ok,
        "docs_failed": len(errors),
        "load_seconds": round(load_s, 2),
        "docs_per_sec": round(ok / load_s, 1) if load_s else None,
        "replica_build_seconds": round(green_s, 2),
        "workers": args.workers,
        "chunk_size": args.chunk_size,
        "bulk_mode": not args.prod_settings,
        "stats": {**asdict(stats), "unknown_archives": dict(stats.unknown_archives.most_common(20))},
        "cluster": cluster_env(es),
        "index_stats": index_stats(es, index),
        "first_errors": errors[:5],
    }
    args.results_dir.mkdir(parents=True, exist_ok=True)
    out = args.results_dir / f"{record['timestamp'].replace(':', '')}_{index}.json"
    out.write_text(json.dumps(record, indent=2, default=str), encoding="utf-8")
    print(f"done: {ok:,} ok, {len(errors)} failed, {record['docs_per_sec']} docs/s -> {out}")
    if old is not None:
        print(f"alias {args.alias}: {old} -> [{index}]")
    return 0 if not errors else 2


if __name__ == "__main__":
    sys.exit(main())
