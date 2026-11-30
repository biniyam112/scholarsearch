"""Profile the arXiv snapshot and emit a Markdown report (T03).

Streams the JSONL snapshot once and computes the numbers DESIGN.md and the
report need (null rates, authors/paper, categories/paper, primary-category
distribution), plus an optional MiniLM word-piece length check on a sample and a
spot-check list for verifying ``categories[0]`` is the primary category.

Run:
  python -m scholarsearch.profile_data \
      --snapshot data/raw/arxiv-metadata-oai-snapshot.json \
      --out docs/data-profile.md --word-pieces

``--word-pieces`` loads the MiniLM tokenizer (sentence-transformers) and reports
the share of abstracts over 256 tokens on a sample; omit it for a quick run.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import statistics
import sys
from pathlib import Path

from scholarsearch.taxonomy import ARCHIVE_TO_GROUP, primary_archive

NULLABLE = ["doi", "journal-ref", "comments", "license"]


def _is_null(value) -> bool:
    return value is None or (isinstance(value, str) and value.strip() == "")


def _percentile(sorted_vals: list[int], q: float) -> float:
    if not sorted_vals:
        return float("nan")
    idx = min(len(sorted_vals) - 1, max(0, math.ceil(q * len(sorted_vals)) - 1))
    return float(sorted_vals[idx])


def profile(snapshot: Path, word_pieces: bool, sample: int, spot: int) -> dict:
    total = 0
    null_counts = {k: 0 for k in NULLABLE}
    author_counts: list[int] = []
    category_counts: list[int] = []
    primary_group: dict[str, int] = {}
    unknown_archives: dict[str, int] = {}
    spot_rows: list[tuple[str, str]] = []
    abstract_samples: list[str] = []

    for rec in _iter(snapshot):
        total += 1
        for k in NULLABLE:
            if _is_null(rec.get(k)):
                null_counts[k] += 1

        authors_parsed = rec.get("authors_parsed") or []
        author_counts.append(len(authors_parsed))

        cats = (rec.get("categories") or "").split()
        category_counts.append(len(cats))
        if cats:
            arch = primary_archive(cats[0])
            grp = ARCHIVE_TO_GROUP.get(arch)
            if grp is None:
                unknown_archives[arch] = unknown_archives.get(arch, 0) + 1
            else:
                primary_group[grp] = primary_group.get(grp, 0) + 1
            if len(spot_rows) < spot:
                spot_rows.append((rec.get("id", "?"), " ".join(cats)))

        if word_pieces and len(abstract_samples) < sample:
            abstract = rec.get("abstract") or ""
            if abstract:
                abstract_samples.append(abstract)

    author_counts.sort()
    category_counts.sort()
    result: dict = {
        "total": total,
        "null_rate": {k: (null_counts[k] / total if total else 0.0) for k in NULLABLE},
        "authors": {
            "max": author_counts[-1] if author_counts else 0,
            "p99": _percentile(author_counts, 0.99),
            "mean": statistics.fmean(author_counts) if author_counts else 0.0,
        },
        "categories_per_paper": {
            "max": category_counts[-1] if category_counts else 0,
            "mean": statistics.fmean(category_counts) if category_counts else 0.0,
        },
        "primary_group": dict(sorted(primary_group.items(), key=lambda kv: -kv[1])),
        "unknown_archives": dict(sorted(unknown_archives.items(), key=lambda kv: -kv[1])),
        "spot_check": spot_rows,
    }

    if word_pieces and abstract_samples:
        result["word_pieces"] = _word_piece_stats(abstract_samples)
    return result


def _iter(snapshot: Path):
    with snapshot.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                yield json.loads(line)


def _word_piece_stats(abstracts: list[str], limit: int = 256) -> dict:
    from transformers import AutoTokenizer  # lazy, heavy

    tok = AutoTokenizer.from_pretrained("sentence-transformers/all-MiniLM-L6-v2")
    lengths = [len(tok.encode(a, add_special_tokens=True)) for a in abstracts]
    lengths.sort()
    over = sum(1 for n in lengths if n > limit)
    return {
        "sample": len(lengths),
        "max": lengths[-1],
        "p99": _percentile(lengths, 0.99),
        "pct_over_256": over / len(lengths),
    }


def to_markdown(snapshot: Path, r: dict) -> str:
    size_mb = snapshot.stat().st_size / 1e6
    lines = [
        "## Measured profile",
        "",
        f"- Snapshot file: `{snapshot.name}` ({size_mb:,.0f} MB)",
        f"- Records: **{r['total']:,}**",
        "",
        "### Null rate",
        "",
        "| Field | Null % |",
        "|---|---|",
    ]
    for k in NULLABLE:
        lines.append(f"| `{k}` | {r['null_rate'][k] * 100:.1f}% |")
    lines += [
        "",
        "### Authors / categories per paper",
        "",
        f"- Authors: max **{r['authors']['max']}**, p99 **{r['authors']['p99']:.0f}**, mean {r['authors']['mean']:.1f}",
        f"- Categories: max **{r['categories_per_paper']['max']}**, mean {r['categories_per_paper']['mean']:.1f}",
        "",
        "### Primary category by group",
        "",
        "| Group | Papers |",
        "|---|---|",
    ]
    for grp, n in r["primary_group"].items():
        lines.append(f"| {grp} | {n:,} |")
    if r.get("unknown_archives"):
        lines += ["", f"- Unknown archives: {r['unknown_archives']}"]
    if r.get("word_pieces"):
        wp = r["word_pieces"]
        lines += [
            "",
            "### Abstract length (MiniLM word pieces)",
            "",
            f"- Sample {wp['sample']:,}: max {wp['max']}, p99 {wp['p99']:.0f}, "
            f"**{wp['pct_over_256'] * 100:.1f}%** over 256 (truncated by MiniLM)",
        ]
    lines += [
        "",
        "### categories[0] spot-check (verify against arxiv.org)",
        "",
        "| arXiv id | categories |",
        "|---|---|",
    ]
    for aid, cats in r["spot_check"][:10]:
        lines.append(f"| {aid} | {cats} |")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Profile the arXiv snapshot (T03).")
    ap.add_argument(
        "--snapshot",
        default=os.environ.get("ARXIV_SNAPSHOT", "data/raw/arxiv-metadata-oai-snapshot.json"),
    )
    ap.add_argument("--out", help="append the report to this Markdown file (else stdout)")
    ap.add_argument("--word-pieces", action="store_true", help="MiniLM tokenizer length check (slow)")
    ap.add_argument("--sample", type=int, default=20000, help="abstract sample for word pieces")
    ap.add_argument("--spot", type=int, default=50, help="spot-check rows to collect")
    args = ap.parse_args(argv)

    snapshot = Path(args.snapshot)
    if not snapshot.is_file():
        ap.error(f"snapshot not found: {snapshot} (download it first, see docs/data-profile.md)")

    r = profile(snapshot, args.word_pieces, args.sample, args.spot)
    md = to_markdown(snapshot, r)
    if args.out:
        with open(args.out, "a", encoding="utf-8") as fh:
            fh.write("\n" + md)
        print(f"appended profile to {args.out}", file=sys.stderr)
    else:
        print(md)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
