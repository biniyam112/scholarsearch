"""Load cleaned arXiv records into the Postgres baseline (T19, DESIGN §8.4).

Reuses the *same* cleaning as the Elasticsearch load
(``scholarsearch.ingest.clean.to_doc``) so both systems index identical records,
then bulk-``COPY``s into ``papers`` at one of three sizes (250k / 1M / 3.2M).

For speed the indexes (defined in ``schema.sql``) are dropped before the COPY and
recreated afterwards — standard bulk-load practice, and it keeps ``schema.sql``
the single source of truth for the index definitions.

    python -m baseline_pg.load --size 250k
    python -m baseline_pg.load --size 3.2m --dsn postgresql://postgres:postgres@localhost:5433/scholar
"""
from __future__ import annotations

import argparse
import re
import sys
import time
from pathlib import Path
from typing import Any, Iterable, Iterator

from scholarsearch.ingest.clean import to_doc
from scholarsearch.subsets import iter_records

HERE = Path(__file__).resolve().parent
SCHEMA = HERE / "schema.sql"
DEFAULT_DSN = "postgresql://postgres:postgres@localhost:5433/scholar"

COLUMNS = ("arxiv_id", "title", "abstract", "authors", "categories",
           "primary_category", "groups", "year")

# size label -> subset id file (None = whole corpus)
SIZES = {
    "250k": "data/subsets/ids-250k.txt",
    "1m": "data/subsets/ids-1m.txt",
    "3.2m": None,
    "full": None,
}


# --- pure helpers (unit tested, no DB) --------------------------------------


def doc_to_row(doc: dict[str, Any]) -> tuple:
    """Map a cleaned document (clean.to_doc) to a ``papers`` row tuple."""
    return (
        doc["arxiv_id"],
        doc["title"],
        doc.get("abstract", ""),
        list(doc.get("authors", [])),
        list(doc.get("categories", [])),
        doc.get("primary_category"),
        list(doc.get("groups", [])),
        doc.get("year"),
    )


def iter_rows(snapshot: Path, ids: set[str] | None) -> Iterator[tuple]:
    """Yield ``papers`` rows for snapshot records in ``ids`` (None = all)."""
    for rec in iter_records(Path(snapshot)):
        if ids is not None and rec.get("id") not in ids:
            continue
        cleaned = to_doc(rec)
        if cleaned is None:
            continue
        yield doc_to_row(cleaned[1])


def index_statements(schema_sql: str) -> list[str]:
    """Return the ``CREATE INDEX ...`` statements from schema.sql, in order.

    Anchored to line start (MULTILINE) so a ``CREATE INDEX`` mentioned in a
    comment is not picked up; each statement is single-line ending in ``;``.
    """
    return [s.strip() for s in re.findall(
        r"^CREATE INDEX[^;]*;", schema_sql, flags=re.IGNORECASE | re.MULTILINE)]


def index_names(schema_sql: str) -> list[str]:
    """Return the index names declared in schema.sql (for DROP INDEX)."""
    return re.findall(r"^CREATE INDEX(?:\s+IF NOT EXISTS)?\s+(\w+)",
                      schema_sql, flags=re.IGNORECASE | re.MULTILINE)


def load_subset_ids(path: str | Path) -> set[str]:
    return {ln.strip() for ln in Path(path).read_text().splitlines() if ln.strip()}


# --- DB load ----------------------------------------------------------------


def run_load(dsn: str, snapshot: Path, ids: set[str] | None, limit: int = 0) -> int:
    import psycopg  # lazy; only needed for the actual load

    schema_sql = SCHEMA.read_text()
    with psycopg.connect(dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(schema_sql)  # ensure table exists (idempotent)
            print("truncating + dropping indexes for bulk load", flush=True)
            cur.execute("TRUNCATE papers")
            for name in index_names(schema_sql):
                cur.execute(f"DROP INDEX IF EXISTS {name}")

        t0 = time.time()
        copy_sql = f"COPY papers ({', '.join(COLUMNS)}) FROM STDIN"
        n = 0
        rows: Iterable[tuple] = iter_rows(snapshot, ids)
        with conn.cursor() as cur, cur.copy(copy_sql) as copy:
            for row in rows:
                copy.write_row(row)
                n += 1
                if limit and n >= limit:
                    break
                if n % 100_000 == 0:
                    print(f"  copied {n:,} ({n/(time.time()-t0):.0f} rows/s)", flush=True)
        copy_dt = time.time() - t0
        print(f"copied {n:,} rows in {copy_dt:.0f}s", flush=True)

        t1 = time.time()
        with conn.cursor() as cur:
            for stmt in index_statements(schema_sql):
                print(f"  {stmt.splitlines()[0]}", flush=True)
                cur.execute(stmt)
            cur.execute("ANALYZE papers")
        print(f"built indexes + ANALYZE in {time.time()-t1:.0f}s", flush=True)
    return n


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Load arXiv into the Postgres baseline (T19).")
    ap.add_argument("--size", choices=sorted(SIZES), default="250k")
    ap.add_argument("--snapshot", default="data/raw/arxiv-metadata-oai-snapshot.json")
    ap.add_argument("--dsn", default=DEFAULT_DSN)
    ap.add_argument("--limit", type=int, default=0, help="stop after N rows (smoke runs)")
    args = ap.parse_args(argv)

    snapshot = Path(args.snapshot)
    if not snapshot.is_file():
        ap.error(f"snapshot not found: {snapshot}")

    subset_file = SIZES[args.size]
    ids = load_subset_ids(subset_file) if subset_file else None
    print(f"size={args.size} ids={'all' if ids is None else format(len(ids), ',')}", flush=True)

    n = run_load(args.dsn, snapshot, ids, args.limit)
    print(f"done: loaded {n:,} rows (size {args.size})", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
