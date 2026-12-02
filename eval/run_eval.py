"""Search-quality evaluation: P@10 and nDCG@10 per mode (T21, DESIGN.md §8.1).

    python eval/run_eval.py            # evaluate every query whose qrels are complete
    python eval/run_eval.py --no-plot  # skip the chart (CSV + console only)

Inputs (all produced by T20 / eval/pool.py):
  eval/pool.json          the top-10 run per query for keyword / vector / hybrid
  eval/judging/<j>.csv    the judges' grades (qrels source, assigned-judge split)
  eval/queries.yaml       query text and type (exact / paraphrase / mixed)

A query is *evaluable* once its assigned judge (Biniyam q01-q15, Bereket
q16-q30) has graded every pooled paper for it. Partially graded halves are
skipped with a note, so this runs on whatever is ready (today: q16-q30).

Metrics are the standard TREC / ranx definitions, implemented here with numpy
so no heavy dependency (ranx -> numba) is needed on a disk-tight machine:
  P@10     = |{ top-10 docs with grade >= 1 }| / 10
  nDCG@10  = DCG@10 / IDCG@10,  gain = grade (linear),  discount = 1/log2(rank+1),
             IDCG from the query's judged docs sorted by grade, cut at 10.
Significance: paired two-sided t-test over per-query nDCG@10 (hybrid vs each).

Outputs:
  results/quality.csv     per-mode and per-type P@10 / nDCG@10, + significance
  results/quality.png     grouped bar chart (overall + per query-type nDCG@10)
Agreement on the five doubly-judged queries (q01-q05) is reported when both
sheets have graded them (needs Biniyam's grades; skipped until then).
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

import numpy as np
import yaml
from scipy import stats

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # import the sibling pool.py helpers
from eval.pool import (  # noqa: E402
    MODES,
    POOL,
    QUERIES,
    SHEETS,
    load_queries,
    qrels_judge,
    read_grades,
    union_in_order,
)

EVAL = Path(__file__).resolve().parent
RESULTS = EVAL.parent / "results"
K = 10
TYPES = ("exact", "paraphrase", "mixed")


# ---------------------------------------------------------------- qrels + metrics

def load_qrels(pool: dict) -> tuple[dict[str, dict[str, int]], list[str]]:
    """Per-query {doc: grade} from the assigned judge, only for fully graded queries."""
    grades = {j: read_grades(SHEETS / f"{j}.csv") for j in ("biniyam", "bereket")
              if (SHEETS / f"{j}.csv").exists()}
    qrels, skipped = {}, []
    for qid in sorted(pool):
        judge = qrels_judge(qid)
        docs = union_in_order(pool[qid])
        g = {d: grades.get(judge, {}).get((qid, d)) for d in docs}
        if any(v is None for v in g.values()):
            skipped.append(qid)
        else:
            qrels[qid] = {d: int(v) for d, v in g.items()}
    return qrels, skipped


def precision_at_k(ranked: list[str], rel: dict[str, int], k: int = K) -> float:
    return sum(1 for d in ranked[:k] if rel.get(d, 0) >= 1) / k


def ndcg_at_k(ranked: list[str], rel: dict[str, int], k: int = K) -> float:
    gains = [rel.get(d, 0) for d in ranked[:k]]
    dcg = sum(g / np.log2(i + 2) for i, g in enumerate(gains))  # rank 1 -> log2(2)
    ideal = sorted(rel.values(), reverse=True)[:k]
    idcg = sum(g / np.log2(i + 2) for i, g in enumerate(ideal))
    return float(dcg / idcg) if idcg > 0 else 0.0


# ---------------------------------------------------------------- evaluation

def per_query_scores(pool: dict, qrels: dict[str, dict[str, int]]) -> dict[str, dict[str, dict[str, float]]]:
    """{mode: {qid: {'p': P@10, 'ndcg': nDCG@10}}} over evaluable queries."""
    out = {m: {} for m in MODES}
    for qid, rel in qrels.items():
        for m in MODES:
            ranked = pool[qid][m]
            out[m][qid] = {"p": precision_at_k(ranked, rel), "ndcg": ndcg_at_k(ranked, rel)}
    return out


def mean(scores: dict[str, dict[str, float]], qids: list[str], key: str) -> float:
    vals = [scores[q][key] for q in qids if q in scores]
    return float(np.mean(vals)) if vals else float("nan")


def significance(scores: dict[str, dict[str, dict[str, float]]], qids: list[str],
                 key: str = "ndcg") -> dict[str, dict[str, float]]:
    """Paired two-sided t-test: hybrid vs keyword and hybrid vs vector, on per-query metric."""
    out = {}
    hybrid = np.array([scores["hybrid"][q][key] for q in qids])
    for other in ("keyword", "vector"):
        base = np.array([scores[other][q][key] for q in qids])
        diff = hybrid - base
        if np.allclose(diff, 0):
            t, p = 0.0, 1.0
        else:
            t, p = stats.ttest_rel(hybrid, base)
        out[other] = {"mean_diff": float(diff.mean()), "t": float(t), "p": float(p)}
    return out


# ---------------------------------------------------------------- agreement (q01-q05)

def agreement() -> dict | None:
    """Cohen's kappa + raw agreement between the two judges on q01-q05, if both graded them."""
    paths = {j: SHEETS / f"{j}.csv" for j in ("biniyam", "bereket")}
    if not all(p.exists() for p in paths.values()):
        return None
    g = {j: read_grades(p) for j, p in paths.items()}
    shared = [k for k in g["biniyam"] if k[0] <= "q05" and k in g["bereket"]
              and g["biniyam"][k] is not None and g["bereket"][k] is not None]
    if not shared:
        return None
    a = np.array([g["biniyam"][k] for k in shared])
    b = np.array([g["bereket"][k] for k in shared])
    raw = float((a == b).mean())
    cats = [0, 1, 2]
    conf = np.array([[np.sum((a == i) & (b == j)) for j in cats] for i in cats], float)
    n = conf.sum()
    po = np.trace(conf) / n
    pe = (conf.sum(0) * conf.sum(1)).sum() / (n * n)
    kappa = (po - pe) / (1 - pe) if pe < 1 else 1.0
    return {"n": len(shared), "raw": raw, "kappa": float(kappa)}


# ---------------------------------------------------------------- output

def build_table(scores, qrels, queries) -> list[dict]:
    qtype = {q["id"]: q["type"] for q in queries}
    evaluable = sorted(qrels)
    rows = []
    for group, qids in [("all", evaluable)] + [(t, [q for q in evaluable if qtype[q] == t]) for t in TYPES]:
        if not qids:
            continue
        for m in MODES:
            rows.append({"group": group, "n_queries": len(qids), "mode": m,
                         "p_at_10": round(mean(scores[m], qids, "p"), 4),
                         "ndcg_at_10": round(mean(scores[m], qids, "ndcg"), 4)})
    return rows


def write_csv(rows: list[dict], sig: dict, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["group", "n_queries", "mode", "p_at_10", "ndcg_at_10"])
        w.writeheader()
        w.writerows(rows)
        fh.write("\n# significance: hybrid vs baseline, paired t-test on per-query nDCG@10 (all queries)\n")
        fh.write("# comparison,mean_ndcg_diff,t,p\n")
        for other, s in sig.items():
            fh.write(f"# hybrid_vs_{other},{s['mean_diff']:.4f},{s['t']:.3f},{s['p']:.4f}\n")


def plot(rows: list[dict], path: Path) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    groups = ["all", *TYPES]
    groups = [g for g in groups if any(r["group"] == g for r in rows)]
    colors = {"keyword": "#4C78A8", "vector": "#F58518", "hybrid": "#54A24B"}
    fig, axes = plt.subplots(1, 2, figsize=(12, 4.5))
    for ax, metric, label in [(axes[0], "ndcg_at_10", "nDCG@10"), (axes[1], "p_at_10", "P@10")]:
        x = np.arange(len(groups))
        w = 0.26
        for i, m in enumerate(MODES):
            vals = [next((r[metric] for r in rows if r["group"] == g and r["mode"] == m), 0) for g in groups]
            ax.bar(x + (i - 1) * w, vals, w, label=m, color=colors[m])
        ax.set_xticks(x)
        ax.set_xticklabels([g if g != "all" else "all" for g in groups])
        ax.set_ylim(0, 1)
        ax.set_ylabel(label)
        ax.set_title(f"{label} by query type and mode")
        ax.grid(axis="y", alpha=0.3)
    axes[0].legend(title="mode")
    fig.tight_layout()
    fig.savefig(path, dpi=130)
    print("wrote", path)


# ---------------------------------------------------------------- main

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--no-plot", action="store_true", help="skip the chart")
    args = ap.parse_args(argv)

    queries = load_queries(QUERIES)
    pool = json.loads(POOL.read_text(encoding="utf-8"))
    qrels, skipped = load_qrels(pool)
    if not qrels:
        print("no query is fully graded yet - fill a judging sheet first", file=sys.stderr)
        return 1

    scores = per_query_scores(pool, qrels)
    rows = build_table(scores, qrels, queries)
    sig = significance(scores, sorted(qrels))

    # console summary
    print(f"evaluable queries: {len(qrels)} ({', '.join(sorted(qrels))})")
    if skipped:
        print(f"skipped (judge grades incomplete): {len(skipped)} - {', '.join(skipped)}")
    print(f"\n{'group':11} {'n':>2}  {'mode':8} {'P@10':>6} {'nDCG@10':>8}")
    for r in rows:
        print(f"{r['group']:11} {r['n_queries']:>2}  {r['mode']:8} {r['p_at_10']:>6} {r['ndcg_at_10']:>8}")
    print("\nhybrid vs baseline (paired t-test on per-query nDCG@10, all queries):")
    for other, s in sig.items():
        star = " *" if s["p"] < 0.05 else ""
        print(f"  hybrid - {other:8} mean ΔnDCG={s['mean_diff']:+.4f}  t={s['t']:+.3f}  p={s['p']:.4f}{star}")

    agr = agreement()
    if agr:
        print(f"\nagreement q01-q05 (n={agr['n']}): raw={agr['raw']:.3f}  Cohen κ={agr['kappa']:.3f}")
    else:
        print("\nagreement q01-q05: needs both sheets graded (Biniyam's q01-q05 still pending)")

    write_csv(rows, sig, RESULTS / "quality.csv")
    print("\nwrote", RESULTS / "quality.csv")
    if not args.no_plot:
        plot(rows, RESULTS / "quality.png")
    return 0


if __name__ == "__main__":
    sys.exit(main())
