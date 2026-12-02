"""Tests for the T20 query set and eval/pool.py (pooling, blind sheets, qrels)."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location("pool", Path(__file__).resolve().parents[1] / "eval" / "pool.py")
pool = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pool)


def test_query_set_matches_the_plan():
    qs = pool.load_queries()
    assert len(qs) == 30 and {q["type"] for q in qs} == {"exact", "paraphrase", "mixed"}
    # each judge's half has 5 queries of each type
    for lo, hi in ((1, 15), (16, 30)):
        half = [q["type"] for q in qs if lo <= int(q["id"][1:]) <= hi]
        assert {t: half.count(t) for t in pool.TYPES} == {"exact": 5, "paraphrase": 5, "mixed": 5}
    # the doubly-judged queries mix all three types
    assert {q["type"] for q in qs[:5]} == {"exact", "paraphrase", "mixed"}
    assert len({q["query"].lower() for q in qs}) == 30


def test_judging_split():
    assert pool.judges_for("q01") == pool.judges_for("q05") == ("biniyam", "bereket")
    assert pool.judges_for("q06") == pool.judges_for("q15") == ("biniyam",)
    assert pool.judges_for("q16") == pool.judges_for("q30") == ("bereket",)
    assert pool.qrels_judge("q03") == "biniyam" and pool.qrels_judge("q20") == "bereket"


def test_union_and_shuffle_hide_the_mode():
    per = {"keyword": ["a", "b", "c"], "vector": ["c", "d"], "hybrid": ["b", "e"]}
    assert pool.union_in_order(per) == ["a", "b", "c", "d", "e"]
    s1, s2 = pool.shuffled("q01", ["a", "b", "c", "d", "e"]), pool.shuffled("q01", ["e", "d", "c", "b", "a"])
    assert s1 == s2 and sorted(s1) == ["a", "b", "c", "d", "e"]   # order independent of the mode lists


def _setup(tmp_path):
    qs = pool.load_queries()
    p = {q["id"]: {"keyword": [f"{q['id']}-k"], "vector": [f"{q['id']}-v"], "hybrid": [f"{q['id']}-k"]} for q in qs}
    docs = {d: {"title": f"T {d}", "authors": ["Yoshua Bengio", "A. Author"], "abstract": "x" * 2000}
            for per in p.values() for d in pool.union_in_order(per)}
    rows = pool.sheet_rows(qs, p, docs)
    paths = pool.write_sheets(rows, tmp_path)
    return qs, p, rows, paths


def test_sheets_follow_the_split_and_hide_modes(tmp_path):
    qs, p, rows, paths = _setup(tmp_path)
    assert [x.name for x in paths] == ["biniyam.csv", "bereket.csv"]
    bin_q = {r["qid"] for r in rows["biniyam"]}
    ber_q = {r["qid"] for r in rows["bereket"]}
    assert bin_q == {f"q{i:02d}" for i in range(1, 16)} and ber_q == {f"q{i:02d}" for i in list(range(1, 6)) + list(range(16, 31))}
    assert set(rows["biniyam"][0]) == set(pool.SHEET_FIELDS) and "mode" not in rows["biniyam"][0]
    assert len(rows["biniyam"][0]["abstract"]) == pool.ABSTRACT_CHARS
    assert rows["biniyam"][0]["authors"] == "Yoshua Bengio; A. Author"   # judges need authors (q25)
    assert pool._authors("Single Name") == "Single Name" and pool._authors(None) == ""
    with pytest.raises(FileExistsError):          # never overwrite sheets that may hold grades
        pool.write_sheets(rows, tmp_path)


def _fill(path, grade_for):
    import csv
    with path.open(newline="", encoding="utf-8-sig") as fh:
        rs = list(csv.DictReader(fh))
    for r in rs:
        r["grade"] = grade_for(r)
    with path.open("w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=pool.SHEET_FIELDS)
        w.writeheader()
        w.writerows(rs)


def test_qrels_use_the_assigned_judge_and_report_missing(tmp_path):
    qs, p, rows, paths = _setup(tmp_path)
    _fill(tmp_path / "biniyam.csv", lambda r: "2")
    _fill(tmp_path / "bereket.csv", lambda r: "0" if r["qid"] != "q30" else "")   # q30 left ungraded
    grades = {j: pool.read_grades(tmp_path / f"{j}.csv") for j in pool.JUDGES}
    lines, missing = pool.build_qrels(p, grades)
    assert "q01 0 q01-k 2" in lines            # q01-q05: biniyam's grade, bereket's only for agreement
    assert "q16 0 q16-v 0" in lines
    assert missing and all(m.startswith("bereket: q30") for m in missing)
    assert all(len(x.split()) == 4 for x in lines)   # TREC: qid 0 docid grade


def test_bad_grade_is_rejected(tmp_path):
    _setup(tmp_path)
    _fill(tmp_path / "biniyam.csv", lambda r: "3")
    with pytest.raises(ValueError, match="grade must be 0, 1 or 2"):
        pool.read_grades(tmp_path / "biniyam.csv")
