"""Draw the report's charts from the committed result files.

    python report/latex/scripts/make_figures.py

Charts are written to ``report/latex/figures``. The search-quality table comes from ``report/latex/inputs/quality.csv``,
a copy of ``results/quality.csv`` on the branch ``bereket/t20-judging`` (commit 96d9cc5).
"""
import csv
import shutil
import statistics
from collections import defaultdict
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

LATEX = Path(__file__).resolve().parents[1]
ROOT = LATEX.parents[1]
FIG = LATEX / "figures"
NAVY, BURGUNDY, TEAL, GOLD = "#1B365D", "#8C2D3A", "#2E7D7D", "#B07A22"

plt.rcParams.update({"font.family": "serif", "font.size": 9, "axes.spines.top": False, "axes.spines.right": False,
                     "axes.titlesize": 9.5, "legend.frameon": False, "pdf.fonttype": 42})


def save(fig, name):
    fig.tight_layout()
    fig.savefig(FIG / name, bbox_inches="tight")
    plt.close(fig)
    print("wrote", name)


def label(ax, bars, fmt="{:.0f}"):
    for b in bars:
        form = "{:.1f}" if fmt == "{:,.0f}" and b.get_height() < 20 else fmt
        ax.annotate(form.format(b.get_height()), (b.get_x() + b.get_width() / 2, b.get_height()),
                    ha="center", va="bottom", fontsize=7.5, xytext=(0, 1), textcoords="offset points")


def scalability():
    groups = defaultdict(list)
    with open(ROOT / "results/scalability/runs.csv", newline="") as fh:
        for row in csv.DictReader(fh):
            groups[(row["sets"], row["index"])].append(row)

    def med(key, column):
        return statistics.median(float(r[column]) for r in groups[key])

    fig, axes = plt.subplots(1, 3, figsize=(7.2, 2.5))
    ax = axes[0]
    keys = [("S1", f"bench-{s}-3p1r-n3") for s in ("250k", "1m", "full")]
    xs = range(len(keys))
    for offset, column, colour, name in ((-0.2, "p50_ms", NAVY, "median"), (0.2, "p95_ms", BURGUNDY, "p95")):
        label(ax, ax.bar([x + offset for x in xs], [med(k, column) for k in keys], 0.4, color=colour, label=name))
    ax.set_xticks(list(xs), ["250k", "1M", "3.27M"])
    ax.set_title("(a) More data")
    ax.set_ylabel("query latency (ms)")
    ax.legend()

    ax = axes[1]
    keys = [("S2", f"bench-1m-{p}p1r-n3") for p in (1, 3, 6)]
    label(ax, ax.bar(range(3), [med(k, "p50_ms") for k in keys], 0.6, color=NAVY))
    ax.set_xticks(range(3), ["1", "3", "6"])
    ax.set_title("(b) More primary shards, 1M")
    ax.set_ylabel("median latency (ms)")

    ax = axes[2]
    keys = [("S3", f"bench-1m-3p0r-n{n}") for n in (1, 2, 3)]
    label(ax, ax.bar(range(3), [float(groups[k][0]["ingest_docs_per_sec"]) for k in keys], 0.6, color=TEAL), "{:,.0f}")
    ax.set_xticks(range(3), ["1", "2", "3"])
    ax.set_title("(c) More nodes, 1M")
    ax.set_ylabel("indexing (documents/s)")
    ax.set_ylim(0, 8400)
    save(fig, "scalability.pdf")


def quality():
    table = {}
    with open(LATEX / "inputs/quality.csv", newline="") as fh:
        for row in csv.reader(fh):
            if row and not row[0].startswith("#") and row[0] != "group":
                table[(row[0], row[2])] = (float(row[3]), float(row[4]))
    kinds = ["exact", "paraphrase", "mixed", "all"]
    names = ["Exact terms", "Paraphrases", "Mixed", "All 30"]
    fig, ax = plt.subplots(figsize=(6.4, 2.6))
    for offset, mode, colour in ((-0.27, "keyword", NAVY), (0.0, "vector", TEAL), (0.27, "hybrid", BURGUNDY)):
        bars = ax.bar([i + offset for i in range(4)], [table[(k, mode)][1] for k in kinds], 0.27,
                      color=colour, label=mode.capitalize())
        label(ax, bars, "{:.2f}")
    ax.set_xticks(range(4), names)
    ax.set_ylabel("nDCG@10")
    ax.set_ylim(0, 1.15)
    ax.legend(ncol=3, loc="upper center")
    save(fig, "quality.pdf")


def postgres():
    sizes = [("250k", "250k"), ("1m", "1M"), ("3.2m", "3.27M")]
    ops = {"keyword_search:ALL": "Keyword search", "facet_group_by": "Category facet"}
    data = defaultdict(dict)
    for key, _ in sizes:
        with open(ROOT / f"results/postgres/latency-{key}.csv", newline="") as fh:
            for row in csv.DictReader(fh):
                if row["operation"] in ops:
                    data[row["operation"]][key] = (float(row["p50_ms"]), float(row["p95_ms"]))
    fig, axes = plt.subplots(1, 2, figsize=(6.4, 2.4))
    for ax, (op, title) in zip(axes, ops.items()):
        for offset, i, colour, name in ((-0.2, 0, NAVY, "median"), (0.2, 1, BURGUNDY, "p95")):
            bars = ax.bar([x + offset for x in range(3)], [data[op][k][i] for k, _ in sizes], 0.4,
                          color=colour, label=name)
            label(ax, bars, "{:,.0f}")
        ax.set_xticks(range(3), [n for _, n in sizes])
        ax.set_title(title)
        ax.set_ylabel("latency (ms)")
        ax.margins(y=0.15)
    axes[0].legend()
    save(fig, "postgres.pdf")


def availability():
    for n in (2, 4):
        shutil.copyfile(ROOT / f"results/availability/full-a{n}.png", FIG / f"availability-a{n}.png")
        print("copied", f"availability-a{n}.png")


if __name__ == "__main__":
    FIG.mkdir(parents=True, exist_ok=True)
    scalability()
    quality()
    postgres()
    availability()
