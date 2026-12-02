"""Postgres baseline tests (T19). Pure logic only — no database required.

The cleaning→row mapping, the schema index extraction, the query-file parser and
the percentile math are all unit tested here; the actual load/bench against a
live Postgres is exercised by the docker-compose run in the README.
"""
from __future__ import annotations

import json

from baseline_pg import bench, load


# --- cleaning -> row --------------------------------------------------------


def test_doc_to_row_full_and_defaults():
    doc = {
        "arxiv_id": "2301.00001", "title": "Deep Nets", "abstract": "We study X.",
        "authors": ["A B", "C D"], "categories": ["cs.LG", "cs.AI"],
        "primary_category": "cs.LG", "groups": ["cs"], "year": 2023,
    }
    assert load.doc_to_row(doc) == (
        "2301.00001", "Deep Nets", "We study X.", ["A B", "C D"],
        ["cs.LG", "cs.AI"], "cs.LG", ["cs"], 2023,
    )
    # a minimal doc (no abstract/authors/groups/year) falls back to safe defaults
    minimal = {"arxiv_id": "x", "title": "T", "categories": ["math.CO"],
               "primary_category": "math.CO"}
    assert load.doc_to_row(minimal) == ("x", "T", "", [], ["math.CO"], "math.CO", [], None)


def test_iter_rows_cleans_and_filters(tmp_path):
    snap = tmp_path / "snap.json"
    recs = [
        {"id": "2301.00001", "title": "Graph Nets", "categories": "cs.LG cs.AI",
         "abstract": "About graphs.", "authors": "Ada Lovelace",
         "versions": [{"created": "Mon, 2 Jan 2023 00:00:00 GMT"}],
         "update_date": "2023-01-02"},
        {"id": "2301.00002", "title": "Other", "categories": "math.CO",
         "abstract": "x", "versions": [{"created": "Tue, 3 Jan 2023 00:00:00 GMT"}]},
        {"id": "bad", "title": "", "categories": ""},  # unusable -> dropped by to_doc
    ]
    snap.write_text("\n".join(json.dumps(r) for r in recs))

    # ids=None -> every usable record (2 of 3)
    all_rows = list(load.iter_rows(snap, None))
    assert {r[0] for r in all_rows} == {"2301.00001", "2301.00002"}

    # filtered to one id
    rows = list(load.iter_rows(snap, {"2301.00001"}))
    assert len(rows) == 1
    r = rows[0]
    assert r[0] == "2301.00001" and r[1] == "Graph Nets"
    assert r[4] == ["cs.LG", "cs.AI"] and r[5] == "cs.LG" and r[7] == 2023


# --- schema index extraction ------------------------------------------------


def test_index_statements_and_names_match_schema():
    sql = load.SCHEMA.read_text()
    stmts = load.index_statements(sql)
    names = load.index_names(sql)
    assert len(stmts) == 3 and len(names) == 3
    assert names == ["papers_tsv_gin", "papers_categories_gin", "papers_year_btree"]
    assert any("USING gin (tsv)" in s for s in stmts)
    assert all(s.strip().lower().startswith("create index") and s.endswith(";") for s in stmts)


# --- query file + percentile ------------------------------------------------


def test_load_queries_skips_comments_and_blanks(tmp_path):
    p = tmp_path / "q.txt"
    p.write_text("# header\n\nlarge language models\n  graph neural network \n# tail\n")
    assert bench.load_queries(p) == ["large language models", "graph neural network"]


def test_shared_query_file_is_nonempty():
    # the real mix ships with the baseline and is shared with the loadgen (T16)
    assert len(bench.load_queries(bench.QUERIES)) >= 20


def test_percentile_interpolates():
    assert bench.percentile([], 50) == 0.0
    assert bench.percentile([42.0], 95) == 42.0
    assert bench.percentile([0, 10], 50) == 5.0
    assert bench.percentile([0, 10], 95) == 9.5
    assert bench.percentile([1, 2, 3, 4], 50) == 2.5


def test_sql_uses_designed_constructs():
    assert "websearch_to_tsquery" in bench.SEARCH_SQL and "ts_rank_cd" in bench.SEARCH_SQL
    assert "unnest(categories)" in bench.FACET_SQL and "group by" in bench.FACET_SQL.lower()
