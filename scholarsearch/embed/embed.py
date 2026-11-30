"""Batch-encode the CS subset into a resumable Parquet of vectors (T12).

Pipeline (DESIGN.md §6.3):
  subset id list (T03) + snapshot --> ``title + ". " + abstract`` --> MiniLM
  (``normalize_embeddings=True``) --> Parquet(arxiv_id, embedding: float32[384]).

Resumable: vectors are written as chunk ``part-*.parquet`` files under
``<out>.parts/``; a restart skips ids already present in those parts, then a
finalize step concatenates them into the single ``<out>`` with the model
name/version in the file metadata.

The core (``embed_subset``) takes the model and the chunk writer as arguments, so
it is unit tested with a fake model and no pyarrow. pyarrow and
sentence-transformers are imported lazily, only when actually encoding/writing.

Run (after T03 built data/subsets/ids-cs300k.txt):
  python -m scholarsearch.embed.embed \
      --snapshot data/raw/arxiv-metadata-oai-snapshot.json \
      --subset data/subsets/ids-cs300k.txt \
      --out data/embeddings/cs300k-minilm.parquet
Use --limit N for a quick sample run; --no-finalize to stop before merging.
"""

from __future__ import annotations

import argparse
import time
from pathlib import Path
from typing import Callable, Iterable, Iterator

from scholarsearch.config import get_settings
from scholarsearch.subsets import iter_records

DIMS = 384


def doc_text(title: str, abstract: str) -> str:
    """Encoder input: ``title + ". " + abstract`` (DESIGN §6.3), whitespace-collapsed."""
    title = " ".join((title or "").split())
    abstract = " ".join((abstract or "").split())
    return f"{title}. {abstract}"


def load_subset_ids(path: str | Path) -> set[str]:
    """Load one-id-per-line subset file into a set."""
    return {line.strip() for line in Path(path).read_text().splitlines() if line.strip()}


def iter_subset_records(snapshot: str | Path, ids: set[str]) -> Iterator[tuple[str, str]]:
    """Yield ``(arxiv_id, doc_text)`` for snapshot records whose id is in ``ids``."""
    for rec in iter_records(Path(snapshot)):
        aid = rec.get("id")
        if aid in ids:
            yield aid, doc_text(rec.get("title", ""), rec.get("abstract", ""))


def embed_subset(
    records: Iterable[tuple[str, str]],
    model,
    done_ids: set[str],
    write_chunk: Callable[[list[str], list[list[float]]], None],
    chunk_size: int = 1000,
    batch_size: int = 64,
    on_progress: Callable[[int], None] | None = None,
) -> dict:
    """Encode ``records`` in chunks, skipping ``done_ids``; ``write_chunk`` persists.

    ``model.encode(texts, normalize_embeddings=True, batch_size=...)`` must return
    one vector per text. Returns ``{"encoded": n, "skipped": m}``.
    """
    buf_ids: list[str] = []
    buf_text: list[str] = []
    stats = {"encoded": 0, "skipped": 0}

    def flush() -> None:
        if not buf_ids:
            return
        vecs = model.encode(buf_text, normalize_embeddings=True, batch_size=batch_size)
        write_chunk(list(buf_ids), [[float(x) for x in v] for v in vecs])
        stats["encoded"] += len(buf_ids)
        if on_progress:
            on_progress(stats["encoded"])
        buf_ids.clear()
        buf_text.clear()

    for aid, text in records:
        if aid in done_ids:
            stats["skipped"] += 1
            continue
        buf_ids.append(aid)
        buf_text.append(text)
        if len(buf_ids) >= chunk_size:
            flush()
    flush()
    return stats


# --- Parquet persistence (pyarrow, imported lazily) ---


def parts_dir_for(out: str | Path) -> Path:
    return Path(str(out) + ".parts")


def done_ids_from_parts(parts_dir: Path) -> set[str]:
    if not parts_dir.is_dir():
        return set()
    import pyarrow.parquet as pq

    ids: set[str] = set()
    for part in sorted(parts_dir.glob("part-*.parquet")):
        ids |= set(pq.read_table(part, columns=["arxiv_id"]).column("arxiv_id").to_pylist())
    return ids


def make_chunk_writer(parts_dir: Path) -> Callable[[list[str], list[list[float]]], None]:
    import pyarrow as pa
    import pyarrow.parquet as pq

    parts_dir.mkdir(parents=True, exist_ok=True)
    counter = {"n": len(list(parts_dir.glob("part-*.parquet")))}

    def write(ids: list[str], vectors: list[list[float]]) -> None:
        table = pa.table(
            {
                "arxiv_id": pa.array(ids, pa.string()),
                "embedding": pa.array(vectors, pa.list_(pa.float32(), DIMS)),
            }
        )
        pq.write_table(table, parts_dir / f"part-{counter['n']:05d}.parquet")
        counter["n"] += 1

    return write


def finalize(parts_dir: Path, out: str | Path, model_name: str) -> int:
    """Concatenate chunk parts into the single output with model metadata."""
    import pyarrow as pa
    import pyarrow.parquet as pq

    parts = sorted(parts_dir.glob("part-*.parquet"))
    if not parts:
        return 0
    table = pa.concat_tables([pq.read_table(p) for p in parts])
    table = table.replace_schema_metadata(
        {b"model": model_name.encode(), b"dims": str(DIMS).encode(), b"normalized": b"true"}
    )
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(table, out)
    return table.num_rows


def main(argv: list[str] | None = None) -> int:
    settings = get_settings()
    ap = argparse.ArgumentParser(description="Encode the CS subset into a Parquet of MiniLM vectors (T12).")
    ap.add_argument("--snapshot", default="data/raw/arxiv-metadata-oai-snapshot.json")
    ap.add_argument("--subset", default="data/subsets/ids-cs300k.txt")
    ap.add_argument("--out", default=settings.embeddings_path)
    ap.add_argument("--chunk-size", type=int, default=1000)
    ap.add_argument("--batch-size", type=int, default=64)
    ap.add_argument("--limit", type=int, default=0, help="encode at most N new papers (sample run)")
    ap.add_argument("--no-finalize", action="store_true")
    args = ap.parse_args(argv)

    snapshot, subset = Path(args.snapshot), Path(args.subset)
    if not snapshot.is_file():
        ap.error(f"snapshot not found: {snapshot}")
    if not subset.is_file():
        ap.error(f"subset list not found: {subset} (run scholarsearch.subsets first, T03)")

    ids = load_subset_ids(subset)
    parts_dir = parts_dir_for(args.out)
    done = done_ids_from_parts(parts_dir)
    print(f"subset={len(ids):,} already_done={len(done):,}")

    from scholarsearch.embed.query import get_model

    model = get_model()
    writer = make_chunk_writer(parts_dir)

    records: Iterable[tuple[str, str]] = iter_subset_records(snapshot, ids)
    if args.limit:
        records = _take(records, args.limit, done)

    t0 = time.time()

    def progress(n: int) -> None:
        rate = n / max(1e-9, time.time() - t0)
        print(f"  encoded {n:,}  ({rate:.0f} papers/s)")

    stats = embed_subset(
        records, model, done, writer, args.chunk_size, args.batch_size, progress
    )
    dt = time.time() - t0
    rate = stats["encoded"] / dt if dt else 0.0
    print(f"done: encoded={stats['encoded']:,} skipped={stats['skipped']:,} in {dt:.0f}s ({rate:.0f} papers/s)")

    if not args.no_finalize:
        n = finalize(parts_dir, args.out, settings.embedding_model)
        print(f"finalized {n:,} vectors -> {args.out}")
    return 0


def _take(records: Iterable[tuple[str, str]], limit: int, done: set[str]) -> Iterator[tuple[str, str]]:
    """Yield at most ``limit`` records that are not already done."""
    n = 0
    for aid, text in records:
        if aid in done:
            continue
        yield aid, text
        n += 1
        if n >= limit:
            return


if __name__ == "__main__":
    raise SystemExit(main())
