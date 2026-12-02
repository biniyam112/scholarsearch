"""Facet counts and publication trends (T09, DESIGN.md §7.4).

Two ways to use it:

* **Inside a search request** (keyword/hybrid, T08/T15): add ``facet_aggs()``
  to the request body as ``aggs`` and turn the response's ``aggregations``
  into ``SearchResponse.facets`` with ``parse_facets()``. The shared filters
  sit in ``bool.filter``, so the counts describe the filtered result set.

* **Standalone**: ``facet_counts(es, filters, query=...)`` runs a size-0
  request; ``trends(es, filters, by=...)`` returns per-year series for the
  trend chart (app, T17) and the report.

Facet names in ``SearchResponse.facets``: ``groups``, ``primary_category``,
``authors``, ``year``.
"""

from __future__ import annotations

from typing import Any

from scholarsearch.models import Filters
from scholarsearch.search.filters import build_filters

DEFAULT_SIZES = {"groups": 10, "primary_category": 15, "authors": 10}

# facet name -> field
FACET_FIELDS = {
    "groups": "groups",
    "primary_category": "primary_category",
    "authors": "authors.keyword",
}

TREND_FIELDS = {"groups": "groups", "primary_category": "primary_category", "archives": "archives"}


def facet_aggs(sizes: dict[str, int] | None = None) -> dict[str, Any]:
    """Aggregation clauses for the facet sidebar (terms + year histogram)."""
    sizes = {**DEFAULT_SIZES, **(sizes or {})}
    aggs: dict[str, Any] = {
        name: {"terms": {"field": field, "size": sizes[name]}}
        for name, field in FACET_FIELDS.items()
    }
    aggs["year"] = {"histogram": {"field": "year", "interval": 1, "min_doc_count": 1}}
    return aggs


def parse_facets(aggregations: dict[str, Any] | None) -> dict[str, list[tuple[str, int]]]:
    """``response["aggregations"]`` -> ``{facet: [(key, doc_count), ...]}``.

    Terms facets keep Elasticsearch's order (count desc); ``year`` is
    chronological with integer keys rendered as strings, so every facet has
    the same ``(str, int)`` shape required by ``SearchResponse.facets``.
    """
    if not aggregations:
        return {}
    out: dict[str, list[tuple[str, int]]] = {}
    for name in FACET_FIELDS:
        if name in aggregations:
            out[name] = [(str(b["key"]), int(b["doc_count"])) for b in aggregations[name]["buckets"]]
    if "year" in aggregations:
        out["year"] = [(str(int(b["key"])), int(b["doc_count"])) for b in aggregations["year"]["buckets"]]
    return out


def _bool(filters: Filters, query: dict | None) -> dict[str, Any]:
    clauses = build_filters(filters)
    if query is None and not clauses:
        return {"match_all": {}}
    body: dict[str, Any] = {"bool": {"filter": clauses}}
    if query is not None:
        body["bool"]["must"] = [query]
    return body


def facet_counts(es, filters: Filters, query: dict | None = None, index: str | None = None,
                 sizes: dict[str, int] | None = None) -> dict[str, list[tuple[str, int]]]:
    """Facet counts for ``filters`` (and an optional scoring ``query`` clause), without hits."""
    index = index or _alias()
    resp = es.search(index=index, size=0, query=_bool(filters, query), aggs=facet_aggs(sizes),
                     track_total_hits=False, request_cache=True)
    return parse_facets(resp.get("aggregations"))


def trends_body(filters: Filters, by: str = "groups", top: int = 8,
                keys: list[str] | None = None) -> dict[str, Any]:
    """Request body for the trend chart.

    ``keys`` are the overall top values (from a first request). Each year then
    counts exactly those keys (``include``). Without it, a year's own top-N can
    leave out an overall top key, which would then wrongly read as 0 for that
    year (seen on real data: `stat` showing 0 in 2023-2026).
    """
    if by not in TREND_FIELDS:
        raise ValueError(f"by must be one of {sorted(TREND_FIELDS)}")
    field = TREND_FIELDS[by]
    per_year_terms: dict[str, Any] = {"field": field, "size": top}
    if keys is not None:
        per_year_terms = {"field": field, "size": max(len(keys), 1), "include": keys}
    return {
        "size": 0,
        "query": _bool(filters, None),
        "aggs": {
            "per_year": {
                "date_histogram": {"field": "published", "calendar_interval": "year",
                                   "format": "yyyy", "min_doc_count": 0},
                "aggs": {"by": {"terms": per_year_terms}},
            },
            # the overall top buckets, so every year reports the same series
            "top": {"terms": {"field": field, "size": top}},
        },
    }


def parse_trends(resp: dict[str, Any]) -> dict[str, Any]:
    """Return ``{"years": [...], "total": [...], "series": {key: [count per year]}}``."""
    aggs = resp["aggregations"]
    keys = [b["key"] for b in aggs["top"]["buckets"]]
    years: list[int] = []
    total: list[int] = []
    series: dict[str, list[int]] = {k: [] for k in keys}
    for yb in aggs["per_year"]["buckets"]:
        years.append(int(yb["key_as_string"]))
        total.append(int(yb["doc_count"]))
        counts = {b["key"]: int(b["doc_count"]) for b in yb["by"]["buckets"]}
        for k in keys:
            series[k].append(counts.get(k, 0))
    return {"years": years, "total": total, "series": series}


def trends(es, filters: Filters | None = None, by: str = "groups", top: int = 8,
           index: str | None = None) -> dict[str, Any]:
    """Papers per publication year, overall and for the ``top`` values of ``by``.

    ``total`` counts every paper in the year. A paper in several groups
    counts once in each of its groups, so the series can sum to more than
    ``total``.
    """
    filters = filters or Filters()
    index = index or _alias()
    if by not in TREND_FIELDS:
        raise ValueError(f"by must be one of {sorted(TREND_FIELDS)}")
    # 1) overall top keys  2) every year counts exactly those keys
    first = es.search(index=index, size=0, query=_bool(filters, None),
                      aggs={"top": {"terms": {"field": TREND_FIELDS[by], "size": top}}})
    keys = [b["key"] for b in first["aggregations"]["top"]["buckets"]]
    resp = es.search(index=index, **trends_body(filters, by=by, top=top, keys=keys))
    return parse_trends(resp)


def _alias() -> str:
    from scholarsearch.config import get_settings

    return get_settings().index_alias
