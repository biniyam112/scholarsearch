"""Tests for facet aggregations and trends (T09)."""

from __future__ import annotations

import pytest

from scholarsearch.models import Filters
from scholarsearch.search import facets


def test_facet_aggs_fields_and_sizes():
    aggs = facets.facet_aggs({"authors": 5})
    assert aggs["groups"]["terms"] == {"field": "groups", "size": 10}
    assert aggs["primary_category"]["terms"]["size"] == 15
    assert aggs["authors"]["terms"] == {"field": "authors.keyword", "size": 5}
    assert aggs["year"]["histogram"] == {"field": "year", "interval": 1, "min_doc_count": 1}


def test_parse_facets_shapes_every_facet_as_str_int_pairs():
    aggs = {
        "groups": {"buckets": [{"key": "cs", "doc_count": 7}, {"key": "math", "doc_count": 2}]},
        "primary_category": {"buckets": [{"key": "cs.CL", "doc_count": 5}]},
        "authors": {"buckets": [{"key": "Ada Example", "doc_count": 3}]},
        "year": {"buckets": [{"key": 2023.0, "doc_count": 4}, {"key": 2024.0, "doc_count": 5}]},
    }
    out = facets.parse_facets(aggs)
    assert out == {
        "groups": [("cs", 7), ("math", 2)],
        "primary_category": [("cs.CL", 5)],
        "authors": [("Ada Example", 3)],
        "year": [("2023", 4), ("2024", 5)],
    }
    assert facets.parse_facets(None) == {}


def test_bool_query_uses_shared_filters_in_filter_context():
    q = facets._bool(Filters(groups=["cs"], year_from=2020), {"match": {"title": "x"}})
    assert q["bool"]["must"] == [{"match": {"title": "x"}}]
    assert {"terms": {"groups": ["cs"]}} in q["bool"]["filter"]
    assert {"range": {"year": {"gte": 2020}}} in q["bool"]["filter"]
    assert facets._bool(Filters(), None) == {"match_all": {}}


def test_trends_body_and_bad_dimension():
    body = facets.trends_body(Filters(categories=["cs.CL"]), by="primary_category", top=3)
    per_year = body["aggs"]["per_year"]
    assert per_year["date_histogram"]["field"] == "published"
    assert per_year["date_histogram"]["calendar_interval"] == "year"
    assert per_year["aggs"]["by"]["terms"] == {"field": "primary_category", "size": 3}
    assert body["size"] == 0
    with pytest.raises(ValueError):
        facets.trends_body(Filters(), by="authors")


def test_parse_trends_fills_missing_years_with_zero():
    resp = {"aggregations": {
        "top": {"buckets": [{"key": "cs"}, {"key": "math"}]},
        "per_year": {"buckets": [
            {"key_as_string": "2022", "doc_count": 3, "by": {"buckets": [{"key": "cs", "doc_count": 3}]}},
            {"key_as_string": "2023", "doc_count": 5, "by": {"buckets": [
                {"key": "math", "doc_count": 4}, {"key": "cs", "doc_count": 2}]}},
        ]},
    }}
    assert facets.parse_trends(resp) == {
        "years": [2022, 2023], "total": [3, 5], "series": {"cs": [3, 2], "math": [0, 4]},
    }


# ---------------------------------------------------------------- live cluster

@pytest.fixture(scope="module")
def live_es():
    try:
        from scholarsearch.config import get_client, get_settings
        es = get_client()
        if not es.ping() or not es.indices.exists_alias(name=get_settings().index_alias):
            pytest.skip("no cluster or no `papers` alias")
        if es.count(index=get_settings().index_alias)["count"] == 0:
            pytest.skip("`papers` is empty (run ingestion first)")
    except Exception as exc:
        pytest.skip(f"no Elasticsearch cluster: {exc}")
    return es


def test_live_facets_and_trends(live_es):
    f = facets.facet_counts(live_es, Filters())
    assert f["groups"] and f["year"]
    narrowed = facets.facet_counts(live_es, Filters(groups=[f["groups"][0][0]]))
    assert narrowed["groups"][0][0] == f["groups"][0][0]
    t = facets.trends(live_es, Filters(), by="groups", top=3)
    assert len(t["years"]) == len(t["total"]) and len(t["series"]) <= 3


def test_trends_body_with_keys_counts_exactly_those_keys_every_year():
    body = facets.trends_body(Filters(), by="groups", top=4, keys=["physics", "cs", "math", "stat"])
    terms = body["aggs"]["per_year"]["aggs"]["by"]["terms"]
    assert terms == {"field": "groups", "size": 4, "include": ["physics", "cs", "math", "stat"]}


class _TwoStepES:
    """First call returns the overall top keys; second returns per-year counts."""

    def __init__(self):
        self.calls = []

    def search(self, index, **body):
        self.calls.append(body)
        if len(self.calls) == 1:
            return {"aggregations": {"top": {"buckets": [{"key": "cs"}, {"key": "stat"}]}}}
        assert body["aggs"]["per_year"]["aggs"]["by"]["terms"]["include"] == ["cs", "stat"]
        return {"aggregations": {
            "top": {"buckets": [{"key": "cs"}, {"key": "stat"}]},
            "per_year": {"buckets": [{"key_as_string": "2025", "doc_count": 9, "by": {"buckets": [
                {"key": "cs", "doc_count": 8}, {"key": "stat", "doc_count": 1}]}}]}}}


def test_trends_two_step_keeps_small_series():
    """Regression from real data: a top-4 group missing from one year's own top-4 read as 0."""
    es = _TwoStepES()
    out = facets.trends(es, Filters(), by="groups", top=2, index="papers")
    assert len(es.calls) == 2 and out["series"] == {"cs": [8], "stat": [1]}
