"""Deterministic subset ID lists for the scalability and embedding runs (T03).

The scalability experiment (DESIGN.md §8.2) needs nested subsets of the corpus
(250k ⊂ 1M ⊂ 3.2M), and the embedding step (DESIGN.md §6.3) needs a ~300k sample
of papers whose **primary** category is ``cs.*``. All subsets must be identical
on both laptops, so selection is a stable hash of the arXiv id, never the file
order (taking the first N lines would bias toward old papers — DESIGN.md §6.2).

Selection: order every candidate by ``(bucket(arxiv_id), arxiv_id)`` and take the
first N. ``bucket`` is ``sha1(id) mod 1000``, deterministic across machines and
Python runs (unlike the salted built-in ``hash``). Ordering by bucket first makes
the subsets nest exactly and the counts exact.

Run:  python -m scholarsearch.subsets --snapshot data/raw/arxiv-metadata-oai-snapshot.json
Outputs ``data/subsets/ids-{250k,1m,cs300k}.txt`` (one id per line) and a
``manifest.json`` with counts and a sha256 of each list for the "same on both
laptops" check.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

from scholarsearch.taxonomy import primary_archive

DEFAULT_SIZES = {"250k": 250_000, "500k": 500_000, "1m": 1_000_000}
DEFAULT_CS_TARGET = 300_000


def bucket(arxiv_id: str, mod: int = 1000) -> int:
    """Stable hash bucket in ``[0, mod)`` for an arXiv id."""
    digest = hashlib.sha1(arxiv_id.encode("utf-8")).hexdigest()
    return int(digest, 16) % mod


def primary_category(record: dict) -> str | None:
    cats = record.get("categories")
    if not cats:
        return None
    return cats.split()[0]  # categories[0] is the primary (DESIGN §2)


def iter_records(snapshot: Path):
    """Yield parsed JSON objects from the arXiv JSONL snapshot."""
    with snapshot.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                yield json.loads(line)


def _take_first_n(keyed: list[tuple[int, str]], n: int) -> list[str]:
    """Return the ids of the first ``n`` items ordered by (bucket, id)."""
    keyed.sort()
    return [arxiv_id for _, arxiv_id in keyed[:n]]


def _sha256_lines(ids: list[str]) -> str:
    h = hashlib.sha256()
    for i in ids:
        h.update(i.encode("utf-8"))
        h.update(b"\n")
    return h.hexdigest()


def build(snapshot: Path, out_dir: Path, sizes: dict[str, int], cs_target: int) -> dict:
    """Stream the snapshot once and write all subset ID lists."""
    all_keyed: list[tuple[int, str]] = []
    cs_keyed: list[tuple[int, str]] = []
    total = 0

    for rec in iter_records(snapshot):
        arxiv_id = rec.get("id")
        if not arxiv_id:
            continue
        total += 1
        b = bucket(arxiv_id)
        all_keyed.append((b, arxiv_id))
        pc = primary_category(rec)
        if pc and primary_archive(pc) == "cs":
            cs_keyed.append((b, arxiv_id))

    out_dir.mkdir(parents=True, exist_ok=True)
    manifest: dict = {"snapshot": str(snapshot), "total_records": total, "subsets": {}}

    def _write(name: str, ids: list[str]) -> None:
        path = out_dir / f"ids-{name}.txt"
        path.write_text("".join(f"{i}\n" for i in ids), encoding="utf-8")
        manifest["subsets"][name] = {
            "count": len(ids),
            "file": path.name,
            "sha256": _sha256_lines(ids),
        }

    for name, n in sizes.items():
        if n > total:
            print(f"warning: requested {n} for {name!r} but corpus has {total}", file=sys.stderr)
        _write(name, _take_first_n(list(all_keyed), n))

    _write("cs300k", _take_first_n(cs_keyed, cs_target))

    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build deterministic arXiv subset ID lists (T03).")
    ap.add_argument(
        "--snapshot",
        default=os.environ.get("ARXIV_SNAPSHOT", "data/raw/arxiv-metadata-oai-snapshot.json"),
        help="path to the arXiv JSONL snapshot",
    )
    ap.add_argument("--out-dir", default="data/subsets", help="where to write the ID lists")
    ap.add_argument("--cs-target", type=int, default=DEFAULT_CS_TARGET, help="size of the primary-cs embedding subset")
    args = ap.parse_args(argv)

    snapshot = Path(args.snapshot)
    if not snapshot.is_file():
        ap.error(f"snapshot not found: {snapshot} (download it first, see docs/data-profile.md)")

    manifest = build(snapshot, Path(args.out_dir), DEFAULT_SIZES, args.cs_target)
    print(json.dumps(manifest, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
