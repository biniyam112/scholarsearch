"""Embedding pipeline tests (T12). Fake model, no GPU/model download; the
Parquet round-trip skips when pyarrow is absent."""

import json

import pytest

from scholarsearch.embed import embed as E
from scholarsearch.embed import query as Q


class FakeModel:
    """Returns a fixed-length vector per text; records the normalize flag."""

    def __init__(self, dims=E.DIMS):
        self.dims = dims
        self.saw_normalize = None

    def encode(self, texts, normalize_embeddings=False, batch_size=32):
        self.saw_normalize = normalize_embeddings
        if isinstance(texts, str):
            return [0.5] * self.dims
        return [[0.5] * self.dims for _ in texts]


# --- pure helpers ---


def test_doc_text_joins_and_collapses_whitespace():
    assert E.doc_text("Attention   Is  All", "You\nneed\tit") == "Attention Is All. You need it"


def test_load_subset_ids(tmp_path):
    p = tmp_path / "ids.txt"
    p.write_text("2310.06825\nmath/0406594\n\n")
    assert E.load_subset_ids(p) == {"2310.06825", "math/0406594"}


def test_iter_subset_records_filters_and_builds_text(tmp_path):
    snap = tmp_path / "snap.json"
    snap.write_text(
        "\n".join(
            json.dumps(r)
            for r in [
                {"id": "a", "title": "T a", "abstract": "A a"},
                {"id": "b", "title": "T b", "abstract": "A b"},
            ]
        )
    )
    out = list(E.iter_subset_records(snap, {"b"}))
    assert out == [("b", "T b. A b")]


# --- core encode loop ---


def test_embed_subset_skips_done_batches_and_normalizes():
    model = FakeModel()
    written = []
    recs = [("a", "ta"), ("b", "tb"), ("c", "tc")]
    stats = E.embed_subset(
        recs, model, done_ids={"b"}, write_chunk=lambda ids, vs: written.append((ids, vs)),
        chunk_size=1, batch_size=8,
    )
    assert stats == {"encoded": 2, "skipped": 1}
    assert model.saw_normalize is True
    ids_written = [i for ids, _ in written for i in ids]
    assert ids_written == ["a", "c"]
    # vectors are plain floats of the right length
    first_vec = written[0][1][0]
    assert len(first_vec) == E.DIMS and all(isinstance(x, float) for x in first_vec)


def test_embed_query_returns_normalized_float_list(monkeypatch):
    monkeypatch.setattr(Q, "get_model", lambda: FakeModel())
    vec = Q.embed_query("large language models")
    assert isinstance(vec, list) and len(vec) == E.DIMS
    assert all(isinstance(x, float) for x in vec)


# --- Parquet round-trip (resumability) ---


def test_parquet_parts_write_resume_and_finalize(tmp_path):
    pytest.importorskip("pyarrow")
    out = tmp_path / "emb.parquet"
    parts = E.parts_dir_for(out)

    writer = E.make_chunk_writer(parts)
    writer(["a", "b"], [[0.0] * E.DIMS, [1.0] * E.DIMS])
    # resume: a and b are now "done"
    assert E.done_ids_from_parts(parts) == {"a", "b"}
    writer(["c"], [[0.5] * E.DIMS])

    n = E.finalize(parts, out, "sentence-transformers/all-MiniLM-L6-v2")
    assert n == 3

    import pyarrow.parquet as pq

    tbl = pq.read_table(out)
    assert set(tbl.column("arxiv_id").to_pylist()) == {"a", "b", "c"}
    assert tbl.schema.metadata[b"model"] == b"sentence-transformers/all-MiniLM-L6-v2"
    assert tbl.schema.metadata[b"dims"] == b"384"
