"""The full real-data run as one resumable command (T07, T13, T22, T23, T10).

    python -m scholarsearch.bench.full_run preflight              # can this machine do it? (no changes)
    python -m scholarsearch.bench.full_run run --dry-run          # print every command in order
    python -m scholarsearch.bench.full_run run                    # do it; state in results/full-run/state.json
    python -m scholarsearch.bench.full_run run --resume           # continue after a failure or a break
    python -m scholarsearch.bench.full_run run --only t23         # just one step
    python -m scholarsearch.bench.full_run run --skip t23         # everything except one step

``--scale scaled`` (the default) is for a machine that cannot hold the whole corpus: S1 at
250k / 500k / 1M, S2 and S3 at 500k, and a 300k CS serving index. ``--scale full`` is the
original plan up to all 3.27M papers.

Steps, in order (each is a plain module command you could also run by hand):

    bench      T22 scalability sets S1, S2, S3. The S1 'full' run loads all papers with
               production settings, 0 failures expected: that run record is the T07 evidence.
               Bench indices are deleted after each run, so they never coexist with the
               serving index.
    serving    es/setup.py --reset (drops local papers-*/bench-*), then papers-v1 with the
               serving subset (default: full) behind the alias (T07)
    papers_v2  next version with the T12 embeddings joined, swapped under load (T13);
               skipped when the embeddings file is missing
    t23        availability scenarios A1-A4 against the serving alias
    perf       autocomplete latency target (T10) with SCHOLARSEARCH_PERF_TESTS=1
    plots      scalability + availability figures

Order matters for disk: the bench indices are gone before the serving index is built.
The peak is either the largest bench index or papers-vN + papers-v(N+1) during T13,
which ``preflight`` estimates from the measured bytes per paper.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from scholarsearch.bench import envinfo
from scholarsearch.bench.scalability import DOCS, EST_BYTES_PER_DOC, SETS_BY_SCALE

REPO_ROOT = envinfo.REPO_ROOT
OUT = REPO_ROOT / "results" / "full-run"
STATE = OUT / "state.json"
STEPS = ["bench", "serving", "papers_v2", "t23", "perf", "plots"]
HEADROOM = 1.25          # merges, translog and segment overhead on top of the steady-state size
VECTOR_BYTES = 2_000     # per embedded paper, measured by T13's _disk_usage (float32 + int8 + HNSW)
GiB = 1024 ** 3


# ---------------------------------------------------------------- estimates (pure)

def index_bytes(docs: int, replicas: int, bytes_per_doc: int = EST_BYTES_PER_DOC) -> int:
    return int(docs * bytes_per_doc * (1 + replicas) * HEADROOM)


def disk_plan(serving: str = "full", embedded: int = 300_000, bytes_per_doc: int = EST_BYTES_PER_DOC,
              sets: list[str] | None = None, scale: str = "full") -> dict[str, int]:
    """Peak extra disk per phase (bytes). Phases never overlap, so the run needs the max."""
    ladder = SETS_BY_SCALE[scale]
    specs = [s for name in (sets or list(ladder)) for s in ladder[name]]
    bench = max((index_bytes(DOCS[s.subset], s.replicas, bytes_per_doc) for s in specs), default=0)
    serving_b = index_bytes(DOCS[serving], 1, bytes_per_doc)
    v2 = serving_b + int(embedded * VECTOR_BYTES * 2 * HEADROOM)
    return {"bench_peak": bench, "serving": serving_b, "papers_v2_peak": serving_b + v2}


@dataclass
class Facts:
    free_disk: int
    free_ram: int
    heap: str
    mem_limit: int
    snapshot_ok: bool
    subsets_ok: bool
    embeddings_ok: bool
    docker_ok: bool


def heap_bytes(heap: str) -> int:
    heap = (heap or "").strip().lower()
    mult = {"g": GiB, "m": 1024 ** 2, "k": 1024}.get(heap[-1:], 1)
    try:
        return int(float(heap.rstrip("gmk")) * mult)
    except ValueError:
        return 0


def evaluate(f: Facts, plan: dict[str, int], report_grade: bool = True) -> tuple[list[str], list[str]]:
    """Return (blockers, warnings). Blockers stop ``run``; warnings are printed."""
    blockers, warnings = [], []
    peak = max(plan.values())
    if f.free_disk < peak:
        blockers.append(f"disk: need ~{peak / GiB:.1f} GiB free at peak, have {f.free_disk / GiB:.1f} GiB "
                        f"(bench {plan['bench_peak'] / GiB:.1f}, papers-v2 phase {plan['papers_v2_peak'] / GiB:.1f})")
    need_ram = 3 * f.mem_limit + 1 * GiB
    if f.free_ram < need_ram:
        warnings.append(f"RAM: 3 nodes x {f.mem_limit / GiB:.1f} GiB + 1 GiB host ~ {need_ram / GiB:.1f} GiB, "
                        f"{f.free_ram / GiB:.1f} GiB free now - close other apps first")
    if report_grade and heap_bytes(f.heap) < GiB:
        warnings.append(f"ES_HEAP={f.heap}: below 1g, latency numbers are not report grade (DESIGN 6.1)")
    if not f.snapshot_ok:
        blockers.append("snapshot missing or wrong size: data/raw/arxiv-metadata-oai-snapshot.json")
    if not f.subsets_ok:
        blockers.append("subset ID lists missing: python -m scholarsearch.subsets --snapshot <snapshot>")
    if not f.embeddings_ok:
        warnings.append("embeddings file missing: the papers_v2 step (T13) will be skipped")
    if not f.docker_ok:
        blockers.append("cluster not reachable or not green with 3 nodes")
    return blockers, warnings


# ---------------------------------------------------------------- steps

def py(*args: str) -> list[str]:
    return [sys.executable, "-m", *args]


def step_commands(step: str, serving: str, embeddings: Path, repeats: int, clients: int,
                  scale: str = "full") -> list[list[str]]:
    if step == "bench":
        # start from a known disk state: the old serving index would otherwise sit next to the biggest bench index
        # one call for all three sets: runs shared between sets (e.g. 500k with 3 shards and 1 replica) load once
        return [[sys.executable, "es/setup.py", "--reset"],
                py("scholarsearch.bench.scalability", "run", "--set", "all", "--scale", scale,
                   "--repeats", str(repeats), "--clients", str(clients))]
    if step == "serving":
        # start from a known disk state: drop old papers-*/bench-* (local data), then build papers-v1
        return [[sys.executable, "es/setup.py", "--reset"],
                py("scholarsearch.ingest.load", "--subset", serving, "--index", "papers-v1",
                   "--run-name", f"serving-{serving}")]
    if step == "papers_v2":
        return [py("scholarsearch.ingest.build_version", "--embeddings", str(embeddings), "--subset", serving)]
    if step == "t23":
        return [py("scholarsearch.bench.availability", "run", "--scenario", s, "--name", f"full-{s.lower()}")
                for s in ("A1", "A2", "A3", "A4")]
    if step == "perf":
        return [py("pytest", "-q", "-p", "no:cacheprovider", "tests/test_autocomplete.py",
                   "-k", "latency_target")]
    if step == "plots":
        return [py("scholarsearch.bench.plots", "scalability")] + [
            py("scholarsearch.bench.plots", "availability", f"full-{s.lower()}") for s in ("a1", "a2", "a3", "a4")]
    raise ValueError(step)


def load_state() -> dict[str, Any]:
    return json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {"done": {}}


def save_state(state: dict[str, Any]) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(state, indent=2), encoding="utf-8")


def pending_steps(state: dict[str, Any], resume: bool, only: str | None, skip: tuple[str, ...] = ()) -> list[str]:
    if only:
        return [only]
    return [s for s in STEPS if s not in skip and not (resume and s in state.get("done", {}))]


# ---------------------------------------------------------------- facts from the machine

def gather_facts(embeddings: Path) -> Facts:
    from scholarsearch.config import get_client

    snap = REPO_ROOT / "data" / "raw" / "arxiv-metadata-oai-snapshot.json"
    subsets = REPO_ROOT / "data" / "subsets"
    docker_ok = False
    try:
        h = get_client().options(request_timeout=10).cluster.health()
        docker_ok = h["status"] == "green" and h["number_of_nodes"] == 3
    except Exception:
        pass
    return Facts(
        free_disk=shutil.disk_usage(REPO_ROOT).free,
        free_ram=_free_ram(),
        heap=os.environ.get("ES_HEAP", ""),
        mem_limit=int(os.environ.get("MEM_LIMIT", "0") or 0),
        snapshot_ok=snap.exists() and snap.stat().st_size == 5_744_291_988,
        subsets_ok=all((subsets / f"ids-{n}.txt").exists() for n in ("250k", "1m", "cs300k")),
        embeddings_ok=embeddings.exists(),
        docker_ok=docker_ok,
    )


def _free_ram() -> int:
    try:
        if sys.platform == "win32":
            out = subprocess.run(["powershell", "-NoProfile", "-Command",
                                  "(Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory"],
                                 capture_output=True, text=True, timeout=30).stdout
            return int(out.strip()) * 1024
        return os.sysconf("SC_AVPHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
    except Exception:
        return 0


# ---------------------------------------------------------------- main

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("preflight", "run"):
        p = sub.add_parser(name)
        p.add_argument("--scale", default="scaled", choices=list(SETS_BY_SCALE),
                       help="scaled: sizes 250k/500k/1M and a 300k CS serving index (fits a laptop with about "
                            "7 GiB free); full: up to the whole corpus (needs about 45 GiB)")
        p.add_argument("--serving", default=None, choices=["250k", "500k", "1m", "cs300k", "full"],
                       help="subset for the serving index (default: cs300k when scaled, full otherwise)")
        p.add_argument("--embeddings", type=Path, default=Path(os.environ.get(
            "EMBEDDINGS_PATH", "data/embeddings/cs300k-minilm.parquet")))
    r = sub.choices["run"]
    r.add_argument("--resume", action="store_true")
    r.add_argument("--only", choices=STEPS)
    r.add_argument("--repeats", type=int, default=2)
    r.add_argument("--clients", type=int, default=8)
    r.add_argument("--dry-run", action="store_true")
    r.add_argument("--force", action="store_true", help="run despite preflight blockers")
    r.add_argument("--skip", action="append", default=[], choices=STEPS,
                   help="leave a step out (repeatable), e.g. --skip t23 when it was run separately")
    args = ap.parse_args(argv)

    import scholarsearch.config  # noqa: F401  (loads .env)

    args.serving = args.serving or ("cs300k" if args.scale == "scaled" else "full")
    plan = disk_plan(serving=args.serving, scale=args.scale)
    if args.cmd == "run" and args.dry_run:
        state = load_state()
        for step in pending_steps(state, args.resume, args.only, tuple(args.skip)):
            print(f"## {step}")
            for cmd in step_commands(step, args.serving, args.embeddings, args.repeats, args.clients, args.scale):
                print("   ", " ".join(c if " " not in c else f'"{c}"' for c in cmd[1:]))
        print("estimated peak disk: " + ", ".join(f"{k} {v / GiB:.1f} GiB" for k, v in plan.items()))
        return 0

    facts = gather_facts(args.embeddings)
    blockers, warnings = evaluate(facts, plan)
    print(f"free disk {facts.free_disk / GiB:.1f} GiB | free RAM {facts.free_ram / GiB:.1f} GiB | "
          f"ES_HEAP {facts.heap} | serving={args.serving}")
    print("estimated peak disk: " + ", ".join(f"{k} {v / GiB:.1f} GiB" for k, v in plan.items()))
    for w in warnings:
        print("WARN ", w)
    for b in blockers:
        print("BLOCK", b)
    if args.cmd == "preflight":
        return 1 if blockers else 0
    if blockers and not args.force:
        print("not starting: fix the blockers above (or --force)")
        return 1

    state = load_state()
    for step in pending_steps(state, args.resume, args.only, tuple(args.skip)):
        if step == "papers_v2" and not facts.embeddings_ok:
            print("## papers_v2 skipped: no embeddings file")
            continue
        env = {**os.environ, **({"SCHOLARSEARCH_PERF_TESTS": "1"} if step == "perf" else {})}
        print(f"## {step}", flush=True)
        t0 = time.time()
        for cmd in step_commands(step, args.serving, args.embeddings, args.repeats, args.clients, args.scale):
            rc = subprocess.run(cmd, cwd=REPO_ROOT, env=env).returncode
            if rc != 0:
                print(f"step {step} failed (exit {rc}) on: {' '.join(cmd[1:])}\n"
                      f"fix it, then: python -m scholarsearch.bench.full_run run --resume")
                return rc
        state["done"][step] = {"finished": envinfo.now_iso(), "minutes": round((time.time() - t0) / 60, 1),
                               "git_commit": envinfo.git_commit()}
        save_state(state)
    print("full run complete; results in results/ (see results/full-run/state.json)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
