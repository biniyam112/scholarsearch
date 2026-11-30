"""Tests for ingestion cleaning and the bulk action stream (T07)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scholarsearch.ingest import clean
from scholarsearch.ingest import index_admin as ia
from scholarsearch.ingest.load import Stats, iter_actions, iter_jsonl

FIXTURE = Path(__file__).parent / "fixtures" / "arxiv_sample.jsonl"
MAPPED = set(ia.load_json("scholar-mappings.json")["template"]["mappings"]["properties"])


@pytest.fixture(scope="module")
def records():
    return list(iter_jsonl(FIXTURE))


@pytest.fixture(scope="module")
def docs(records):
    return {aid: d for aid, d in (clean.to_doc(r) for r in records if clean.to_doc(r))}


# ---------------------------------------------------------------- helpers

def test_normalize_ws():
    assert clean.normalize_ws("  a\n  b\t c ") == "a b c"
    assert clean.normalize_ws(None) == ""


@pytest.mark.parametrize("raw,expected", [
    ('Schr\\"odinger', "Schrödinger"),
    ("Fran{\\c c}ois", "François"),
    ("Erd\\H{o}s", "Erdős"),
    ("G\\'{e}rard", "Gérard"),
    ("{\\O}stergaard", "Østergaard"),
    ("Stra\\ss e", "Straße"),
    ("Plain Name", "Plain Name"),
])
def test_detex(raw, expected):
    assert clean.detex(raw) == expected


def test_author_names_from_parsed_with_suffix_and_dedupe():
    parsed = [["Doe", "Jane", ""], ["Smith", "John", "Jr"], ["Doe", "Jane", ""]]
    assert clean.author_names(parsed) == ["Jane Doe", "John Smith Jr"]


def test_author_names_fallback_to_raw_string():
    assert clean.author_names(None, "A. One, B. Two and C. Three") == ["A. One", "B. Two", "C. Three"]


def test_parse_rfc2822_to_utc():
    dt = clean.parse_rfc2822("Mon, 2 Apr 2007 19:18:42 GMT")
    assert dt.isoformat() == "2007-04-02T19:18:42+00:00"
    assert clean.parse_rfc2822("garbage") is None
    assert clean.parse_rfc2822(None) is None


# ---------------------------------------------------------------- to_doc

def test_every_doc_field_is_mapped(docs):
    """dynamic: strict would reject any field outside the schema contract."""
    for d in docs.values():
        assert set(d) <= MAPPED, set(d) - MAPPED


def test_no_null_or_empty_values(docs):
    for d in docs.values():
        for k, v in d.items():
            assert v not in (None, "", []), k


def test_modern_record(docs):
    d = docs["2310.01234"]
    assert d["title"] == "Measuring Factual Errors in Large Language Models"
    assert d["title_suggest"] == d["title"]
    assert d["abstract"].startswith("We study when large language models state incorrect")
    assert d["categories"] == ["cs.CL", "cs.AI"]          # de-duplicated, order kept
    assert d["primary_category"] == "cs.CL"
    assert d["archives"] == ["cs"] and d["groups"] == ["cs"]
    assert d["published"] == "2023-10-02T17:59:01+00:00" and d["year"] == 2023
    assert d["updated"] == "2024-01-09" and d["version_count"] == 2
    assert d["authors"] == ["Ada Example", "Bo Sample", "C. Placeholder"]
    assert d["comments"] == "12 pages, 4 figures"
    assert d["has_embedding"] is False
    assert "doi" not in d and "journal_ref" not in d


def test_old_style_id_tex_names_and_multiple_dois(docs):
    d = docs["math/0406594"]
    assert d["authors"] == ["E. Schrödinger", "J. François Jr"]
    assert d["doi"] == ["10.1000/abc.123", "10.1000/xyz"]
    assert d["archives"] == ["math", "math-ph"]
    assert d["groups"] == ["math", "physics"]               # math-ph belongs to Physics
    assert d["journal_ref"].startswith("J. Imag. Math.")
    assert "license" not in d


def test_legacy_archive_and_missing_versions(docs):
    d = docs["cmp-lg/9404001"]
    assert d["groups"] == ["cs"]                            # cmp-lg -> cs (T03 taxonomy)
    assert d["published"].startswith("2008-02-03")          # falls back to update_date
    assert "version_count" not in d
    assert d["authors"] == ["Old Author"]                   # from the raw string


def test_invalid_record_is_dropped(docs):
    assert "2401.00002" not in docs                         # blank title


def test_unknown_archive_omits_groups_and_bad_date_falls_back(docs):
    d = docs["2402.00003"]
    assert "groups" not in d and "abstract" not in d
    assert d["year"] == 2024


# ---------------------------------------------------------------- action stream

def test_actions_use_arxiv_id_as_id_and_count_stats(records):
    stats = Stats()
    acts = list(iter_actions(records, "papers-v9", stats))
    assert [a["_id"] for a in acts] == ["2310.01234", "math/0406594", "cmp-lg/9404001", "2402.00003"]
    assert all(a["_index"] == "papers-v9" and a["_op_type"] == "index" for a in acts)
    assert stats.read == 5 and stats.invalid == 1
    assert stats.unknown_archives["zz"] == 1


def test_subset_filter_and_limit(records):
    stats = Stats()
    acts = list(iter_actions(records, "i", stats, ids={"math/0406594", "2402.00003"}))
    assert [a["_id"] for a in acts] == ["math/0406594", "2402.00003"]
    assert stats.skipped_subset == 3
    assert len(list(iter_actions(records, "i", Stats(), limit=2))) == 2


class _FakeEmb:
    def __init__(self, ids):
        self.ids = set(ids)

    def get(self, aid):
        return [1.0] + [0.0] * 383 if aid in self.ids else None


def test_embedding_join_sets_flag_and_embedded_only(records):
    stats = Stats()
    acts = list(iter_actions(records, "i", stats, embeddings=_FakeEmb({"2310.01234"})))
    by_id = {a["_id"]: a["_source"] for a in acts}
    assert by_id["2310.01234"]["has_embedding"] is True and len(by_id["2310.01234"]["embedding"]) == 384
    assert by_id["math/0406594"]["has_embedding"] is False and "embedding" not in by_id["math/0406594"]
    assert stats.with_embedding == 1
    only = list(iter_actions(records, "i", Stats(), embeddings=_FakeEmb({"2310.01234"}), embedded_only=True))
    assert [a["_id"] for a in only] == ["2310.01234"]


def test_embeddings_parquet_roundtrip(tmp_path):
    np = pytest.importorskip("numpy")
    pa = pytest.importorskip("pyarrow")
    import pyarrow.parquet as pq
    from scholarsearch.ingest.load import Embeddings

    v = np.random.default_rng(0).normal(size=(3, 384)).astype("float32")
    v /= np.linalg.norm(v, axis=1, keepdims=True)
    table = pa.table({"arxiv_id": ["a", "b", "c"],
                      "embedding": pa.array(list(v), type=pa.list_(pa.float32(), 384))})
    pq.write_table(table, tmp_path / "e.parquet")
    emb = Embeddings(tmp_path / "e.parquet")
    assert len(emb) == 3 and emb.bad == 0
    assert emb.get("b") == pytest.approx(v[1].tolist(), abs=1e-6)
    assert emb.get("zzz") is None


def test_documents_are_json_serializable(docs):
    json.dumps(list(docs.values()))


# ---------------------------------------------------------------- live cluster

@pytest.fixture(scope="module")
def live_es():
    try:
        from scholarsearch.config import get_client
        es = get_client()
        if not es.ping():
            pytest.skip("no Elasticsearch cluster reachable")
    except Exception as exc:
        pytest.skip(f"no Elasticsearch cluster: {exc}")
    return es


def test_live_fixture_loads_with_strict_mapping(live_es, records):
    from scholarsearch.ingest.load import bulk_load

    ia.put_synonyms(live_es)
    ia.put_templates(live_es)
    index = "bench-test-ingest"
    if live_es.indices.exists(index=index):
        live_es.indices.delete(index=index)
    ia.create_index(live_es, index, shards=1, replicas=0)
    try:
        ok, errors = bulk_load(live_es, iter_actions(records, index, Stats()), workers=2, chunk_size=2)
        live_es.indices.refresh(index=index)
        assert errors == [] and ok == 4
        hit = live_es.get(index=index, id="math/0406594")["_source"]
        assert hit["authors"] == ["E. Schrödinger", "J. François Jr"]
        q = live_es.search(index=index, query={"match": {"title": "large language model"}})
        assert q["hits"]["hits"][0]["_id"] == "2310.01234"
    finally:
        live_es.indices.delete(index=index)
