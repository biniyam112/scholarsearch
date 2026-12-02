"""Pooling, blind judging sheets and qrels for the search-quality evaluation (T20, DESIGN.md §8.1).

    python eval/pool.py pool    # top-10 per mode -> union -> shuffled sheets, mode hidden
    python eval/pool.py pool --reuse-pool   # same pool, rebuild the sheets (no searching)
    python eval/pool.py qrels   # filled sheets -> eval/qrels.txt (TREC), checks every pooled paper is graded

Pool: for each query in eval/queries.yaml, the top 10 from keyword, vector and
hybrid search, all restricted to the papers that have embeddings
(``Filters(only_embedded=True)``), so every mode sees the same corpus. The union
(at most 30 papers) is shuffled per query, with a fixed seed, and the mode is
never shown to the judge.

Sheets (``eval/judging/<judge>.csv``, open in Excel or LibreOffice): fill the
``grade`` column with 2 (directly about the need), 1 (partly / closely related)
or 0 (not relevant).

Split (DESIGN.md §8.1): biniyam q01-q15, bereket q16-q30, both judge q01-q05.
qrels use the assigned judge's grades: biniyam for q01-q15, bereket for
q16-q30. Bereket's q01-q05 grades are kept only for the agreement figure
(T21, computed from the two sheets).

``eval/pool.json`` records which mode returned which paper, so the pooling
can be checked and T21 can report pool depth.
"""

from __future__ import annotations

import argparse
import csv
import json
import random
import sys
from pathlib import Path

import yaml

EVAL = Path(__file__).resolve().parent
QUERIES = EVAL / "queries.yaml"
POOL = EVAL / "pool.json"
SHEETS = EVAL / "judging"
QRELS = EVAL / "qrels.txt"

MODES = ("keyword", "vector", "hybrid")
DEPTH = 10
TYPES = {"exact": 10, "paraphrase": 10, "mixed": 10}
JUDGES = ("biniyam", "bereket")
SHEET_FIELDS = ["qid", "query", "need", "n", "arxiv_id", "title", "authors", "abstract", "grade"]
ABSTRACT_CHARS = 700


# ---------------------------------------------------------------- queries and split

def load_queries(path: Path = QUERIES) -> list[dict]:
    qs = yaml.safe_load(path.read_text(encoding="utf-8"))["queries"]
    ids = [q["id"] for q in qs]
    if ids != [f"q{i:02d}" for i in range(1, 31)]:
        raise ValueError("queries must be q01..q30 in order")
    counts = {t: sum(q["type"] == t for q in qs) for t in TYPES}
    if counts != TYPES:
        raise ValueError(f"need 10 queries of each type, got {counts}")
    for q in qs:
        if not q.get("query", "").strip() or not q.get("need", "").strip():
            raise ValueError(f"{q['id']}: query and need are required")
    return qs


def judges_for(qid: str) -> tuple[str, ...]:
    """Who judges a query (DESIGN.md §8.1)."""
    n = int(qid[1:])
    if n <= 5:
        return ("biniyam", "bereket")
    return ("biniyam",) if n <= 15 else ("bereket",)


def qrels_judge(qid: str) -> str:
    """Whose grades go into qrels: the query's assigned judge."""
    return "biniyam" if int(qid[1:]) <= 15 else "bereket"


# ---------------------------------------------------------------- pooling

def union_in_order(per_mode: dict[str, list[str]]) -> list[str]:
    seen: dict[str, None] = {}
    for mode in MODES:
        for doc in per_mode.get(mode, []):
            seen.setdefault(doc, None)
    return list(seen)


def shuffled(qid: str, docs: list[str], seed: int = 2026) -> list[str]:
    """Deterministic per-query shuffle, so the sheet order never reveals the mode."""
    out = sorted(docs)
    random.Random(f"{seed}-{qid}").shuffle(out)
    return out


def _authors(value) -> str:
    """Author names as one cell (a judge needs them for author queries such as q25)."""
    if isinstance(value, (list, tuple)):
        return "; ".join(str(a) for a in value)
    return str(value or "")


def sheet_rows(queries: list[dict], pool: dict[str, dict[str, list[str]]],
               docs: dict[str, dict]) -> dict[str, list[dict]]:
    rows: dict[str, list[dict]] = {j: [] for j in JUDGES}
    for q in queries:
        order = shuffled(q["id"], union_in_order(pool[q["id"]]))
        for n, doc in enumerate(order, start=1):
            d = docs.get(doc, {})
            row = {"qid": q["id"], "query": q["query"], "need": q["need"], "n": n, "arxiv_id": doc,
                   "title": d.get("title", ""), "authors": _authors(d.get("authors")),
                   "abstract": (d.get("abstract", "") or "")[:ABSTRACT_CHARS], "grade": ""}
            for judge in judges_for(q["id"]):
                rows[judge].append(row)
    return rows


def run_pool(es, queries: list[dict], modes: tuple[str, ...] = MODES) -> dict[str, dict[str, list[str]]]:
    from scholarsearch.models import Filters
    from scholarsearch.search import search

    pool: dict[str, dict[str, list[str]]] = {}
    for q in queries:
        pool[q["id"]] = {m: [h.arxiv_id for h in search(es, q["query"], m, Filters(only_embedded=True),
                                                        size=DEPTH).hits]
                         for m in modes}
        sizes = {m: len(v) for m, v in pool[q["id"]].items()}
        print(f"{q['id']}  pooled {len(union_in_order(pool[q['id']])):2d}  {sizes}  {q['query']}")
    return pool


def fetch_docs(es, ids: list[str]) -> dict[str, dict]:
    from scholarsearch.config import get_settings

    out: dict[str, dict] = {}
    for i in range(0, len(ids), 500):
        resp = es.mget(index=get_settings().index_alias, ids=ids[i:i + 500], source=["title", "authors", "abstract"])
        for d in resp["docs"]:
            if d.get("found"):
                out[d["_id"]] = d["_source"]
    return out


def write_sheets(rows: dict[str, list[dict]], out_dir: Path = SHEETS) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    for judge, rs in rows.items():
        p = out_dir / f"{judge}.csv"
        if p.exists():
            raise FileExistsError(f"{p} exists - it may hold grades; move it away before re-pooling")
        with p.open("w", newline="", encoding="utf-8-sig") as fh:  # BOM: Excel opens UTF-8 correctly
            w = csv.DictWriter(fh, fieldnames=SHEET_FIELDS)
            w.writeheader()
            w.writerows(rs)
        paths.append(p)
    return paths


# ---------------------------------------------------------------- qrels

def read_grades(path: Path) -> dict[tuple[str, str], int | None]:
    with path.open(newline="", encoding="utf-8-sig") as fh:
        out: dict[tuple[str, str], int | None] = {}
        for r in csv.DictReader(fh):
            g = (r.get("grade") or "").strip()
            if g not in ("", "0", "1", "2"):
                raise ValueError(f"{path.name} {r['qid']} {r['arxiv_id']}: grade must be 0, 1 or 2, got {g!r}")
            out[(r["qid"], r["arxiv_id"])] = int(g) if g else None
        return out


def build_qrels(pool: dict[str, dict[str, list[str]]],
                grades: dict[str, dict[tuple[str, str], int | None]]) -> tuple[list[str], list[str]]:
    """Return (qrels lines, missing). ``missing`` lists pooled papers without a grade from their judge."""
    lines, missing = [], []
    for qid in sorted(pool):
        judge = qrels_judge(qid)
        for doc in sorted(union_in_order(pool[qid])):
            g = grades.get(judge, {}).get((qid, doc))
            if g is None:
                missing.append(f"{judge}: {qid} {doc}")
            else:
                lines.append(f"{qid} 0 {doc} {g}")
    return lines, missing


# ---------------------------------------------------------------- main

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["pool", "qrels"])
    ap.add_argument("--reuse-pool", action="store_true",
                    help="pool: rebuild the sheets from the existing eval/pool.json instead of searching again")
    args = ap.parse_args(argv)
    queries = load_queries()

    if args.cmd == "pool":
        from scholarsearch.config import get_client

        es = get_client()
        embedded = es.count(index="papers", query={"term": {"has_embedding": True}})["count"]
        if embedded == 0:
            print("no paper has an embedding yet: pooling needs papers-v2 (T13) so all three modes run",
                  file=sys.stderr)
            return 1
        if args.reuse_pool:
            pool = json.loads(POOL.read_text(encoding="utf-8"))
        else:
            pool = run_pool(es, queries)
            POOL.write_text(json.dumps(pool, indent=1), encoding="utf-8")
        docs = fetch_docs(es, sorted({d for per in pool.values() for d in union_in_order(per)}))
        for p in write_sheets(sheet_rows(queries, pool, docs)):
            print("wrote", p)
        return 0

    pool = json.loads(POOL.read_text(encoding="utf-8"))
    grades = {j: read_grades(SHEETS / f"{j}.csv") for j in JUDGES if (SHEETS / f"{j}.csv").exists()}
    lines, missing = build_qrels(pool, grades)
    QRELS.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"{len(lines)} judgments -> {QRELS}")
    if missing:
        print(f"{len(missing)} pooled papers still ungraded, e.g.:\n  " + "\n  ".join(missing[:10]))
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
