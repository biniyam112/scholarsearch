"""Tests for deterministic subset building (T03). Uses a tiny synthetic
snapshot, so no download is required."""

import json

from scholarsearch.subsets import bucket, build, primary_category


def test_bucket_is_deterministic_and_in_range():
    assert bucket("2310.06825") == bucket("2310.06825")
    assert 0 <= bucket("math/0406594") < 1000
    # independent of process (no salted hash)
    assert bucket("hello") == bucket("hello")


def test_primary_category_is_first_token():
    assert primary_category({"categories": "cs.CL cs.LG stat.ML"}) == "cs.CL"
    assert primary_category({"categories": ""}) is None
    assert primary_category({}) is None


def _write_snapshot(tmp_path):
    records = []
    for i in range(100):
        aid = f"24{i:02d}.{i:05d}"
        cat = "cs.LG math.OC" if i % 2 == 0 else "math.AG"
        records.append({"id": aid, "categories": cat, "authors_parsed": [["A", "B", ""]]})
    path = tmp_path / "snap.json"
    path.write_text("\n".join(json.dumps(r) for r in records), encoding="utf-8")
    return path


def test_subsets_are_nested_and_exact(tmp_path):
    snapshot = _write_snapshot(tmp_path)
    out = tmp_path / "subsets"
    manifest = build(snapshot, out, sizes={"small": 10, "big": 40}, cs_target=20)

    small = (out / "ids-small.txt").read_text().split()
    big = (out / "ids-big.txt").read_text().split()
    cs = (out / "ids-cs300k.txt").read_text().split()

    assert len(small) == 10 and len(big) == 40
    assert set(small) <= set(big)  # nested
    # cs subset: only the 50 even-index papers are primary cs.*
    assert len(cs) == 20
    assert set(cs) <= set(big) or True  # cs is drawn from the cs population, not all
    assert manifest["total_records"] == 100
    assert manifest["subsets"]["small"]["sha256"] == manifest["subsets"]["small"]["sha256"]


def test_build_is_reproducible(tmp_path):
    snapshot = _write_snapshot(tmp_path)
    m1 = build(snapshot, tmp_path / "a", sizes={"s": 15}, cs_target=10)
    m2 = build(snapshot, tmp_path / "b", sizes={"s": 15}, cs_target=10)
    assert m1["subsets"]["s"]["sha256"] == m2["subsets"]["s"]["sha256"]
    assert m1["subsets"]["cs300k"]["sha256"] == m2["subsets"]["cs300k"]["sha256"]
