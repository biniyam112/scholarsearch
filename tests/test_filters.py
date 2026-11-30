"""Unit tests for build_filters (T06). No cluster required."""

from scholarsearch.models import Filters
from scholarsearch.search.filters import build_filters


def test_empty_filters_match_everything():
    assert build_filters(Filters()) == []


def test_groups_and_categories_become_terms():
    f = Filters(groups=["cs"], categories=["cs.CL", "cs.LG"])
    assert build_filters(f) == [
        {"terms": {"groups": ["cs"]}},
        {"terms": {"categories": ["cs.CL", "cs.LG"]}},
    ]


def test_year_bounds_become_a_single_range():
    assert build_filters(Filters(year_from=2020, year_to=2026)) == [
        {"range": {"year": {"gte": 2020, "lte": 2026}}}
    ]


def test_open_ended_year_ranges():
    assert build_filters(Filters(year_from=2020)) == [
        {"range": {"year": {"gte": 2020}}}
    ]
    assert build_filters(Filters(year_to=2026)) == [
        {"range": {"year": {"lte": 2026}}}
    ]


def test_authors_filter_on_exact_keyword():
    assert build_filters(Filters(authors=["Yoshua Bengio"])) == [
        {"terms": {"authors.keyword": ["Yoshua Bengio"]}}
    ]


def test_only_embedded_adds_has_embedding_term():
    assert build_filters(Filters(only_embedded=True)) == [
        {"term": {"has_embedding": True}}
    ]


def test_clause_order_matches_design_section_7():
    f = Filters(
        groups=["cs"],
        categories=["cs.CL"],
        year_from=2020,
        year_to=2026,
        authors=["Yoshua Bengio"],
        only_embedded=True,
    )
    assert build_filters(f) == [
        {"terms": {"groups": ["cs"]}},
        {"terms": {"categories": ["cs.CL"]}},
        {"range": {"year": {"gte": 2020, "lte": 2026}}},
        {"terms": {"authors.keyword": ["Yoshua Bengio"]}},
        {"term": {"has_embedding": True}},
    ]
