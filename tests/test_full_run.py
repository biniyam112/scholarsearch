"""Tests for the full-run orchestrator: disk plan, preflight rules, step order and resume."""

from __future__ import annotations

from scholarsearch.bench import full_run as fr

GiB = fr.GiB


def _facts(**kw):
    base = dict(free_disk=100 * GiB, free_ram=16 * GiB, heap="1g", mem_limit=2 * GiB, snapshot_ok=True,
                subsets_ok=True, embeddings_ok=True, docker_ok=True)
    return fr.Facts(**{**base, **kw})


def test_index_bytes_counts_replicas_and_headroom():
    one = fr.index_bytes(1_000_000, 0, bytes_per_doc=1000)
    assert one == int(1_000_000 * 1000 * fr.HEADROOM)
    assert fr.index_bytes(1_000_000, 1, bytes_per_doc=1000) == 2 * one


def test_disk_plan_peaks_full_corpus():
    plan = fr.disk_plan(serving="full")
    assert plan["bench_peak"] == fr.index_bytes(fr.DOCS["full"], 1)      # S1 full run with a replica
    assert plan["papers_v2_peak"] > 2 * plan["serving"]                   # v1 and v2 coexist during T13
    small = fr.disk_plan(serving="1m", sets=["S2", "S3"])
    assert small["bench_peak"] == fr.index_bytes(fr.DOCS["1m"], 1) and small["serving"] < plan["serving"]


def test_evaluate_blocks_on_disk_and_missing_inputs_warns_on_ram_and_heap():
    plan = fr.disk_plan()
    b, w = fr.evaluate(_facts(), plan)
    assert b == [] and w == []
    b, w = fr.evaluate(_facts(free_disk=8 * GiB, snapshot_ok=False, docker_ok=False), plan)
    assert any(x.startswith("disk:") for x in b) and any("snapshot" in x for x in b) and any("cluster" in x for x in b)
    b, w = fr.evaluate(_facts(free_ram=4 * GiB, heap="512m", embeddings_ok=False), plan)
    assert b == [] and any("RAM" in x for x in w) and any("ES_HEAP" in x for x in w) and any("papers_v2" in x for x in w)


def test_heap_bytes():
    assert fr.heap_bytes("1g") == GiB and fr.heap_bytes("512m") == 512 * 1024 ** 2 and fr.heap_bytes("") == 0


def test_step_order_and_commands():
    assert fr.STEPS == ["bench", "serving", "papers_v2", "t23", "perf", "plots"]
    bench = fr.step_commands("bench", "full", fr.Path("e.parquet"), 2, 8)
    assert [c[c.index("--set") + 1] for c in bench] == ["S1", "S2", "S3"]
    serving = fr.step_commands("serving", "1m", fr.Path("e.parquet"), 2, 8)
    assert serving[0][1:] == ["es/setup.py", "--reset"]            # known disk state before the big load
    assert serving[1][serving[1].index("--subset") + 1] == "1m"
    t23 = fr.step_commands("t23", "full", fr.Path("e.parquet"), 2, 8)
    assert [c[c.index("--scenario") + 1] for c in t23] == ["A1", "A2", "A3", "A4"]
    perf = fr.step_commands("perf", "full", fr.Path("e.parquet"), 2, 8)
    assert perf[0][1:] == ["-m", "scholarsearch.bench.autocomplete_latency", "--name", "full-run"]   # records a file


def test_pending_steps_resume_and_only():
    state = {"done": {"bench": {}, "serving": {}}}
    assert fr.pending_steps(state, resume=True, only=None) == ["papers_v2", "t23", "perf", "plots"]
    assert fr.pending_steps(state, resume=False, only=None) == fr.STEPS
    assert fr.pending_steps(state, resume=True, only="bench") == ["bench"]


def test_dry_run_prints_plan(capsys):
    assert fr.main(["run", "--dry-run", "--serving", "1m"]) == 0
    out = capsys.readouterr().out
    assert "## bench" in out and "## plots" in out and "es/setup.py --reset" in out
    assert "estimated peak disk" in out
