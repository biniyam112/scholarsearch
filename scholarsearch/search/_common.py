"""Shared helpers for turning an Elasticsearch search response into the
``SearchResponse`` contract (used by keyword/vector/hybrid/related).

Pure functions, standard library only — unit-tested without a cluster.
"""

from __future__ import annotations

from scholarsearch.models import Hit, SearchResponse


def snippet_from_highlight(es_hit: dict) -> str | None:
    """Return a highlighted fragment for a hit, preferring the abstract."""
    highlight = es_hit.get("highlight") or {}
    for field in ("abstract", "title"):
        fragments = highlight.get(field)
        if fragments:
            return " … ".join(fragments)
    return None


def hit_from_es(es_hit: dict, score: float | None = None) -> Hit:
    """Build a :class:`Hit` from one Elasticsearch hit.

    ``score`` overrides ``_score`` when a mode computes its own (e.g. the RRF
    score in hybrid search).
    """
    src = es_hit.get("_source", {})
    return Hit(
        arxiv_id=src.get("arxiv_id") or es_hit.get("_id", ""),
        score=float(score if score is not None else (es_hit.get("_score") or 0.0)),
        title=src.get("title", ""),
        authors=list(src.get("authors", []) or []),
        year=int(src.get("year") or 0),
        primary_category=src.get("primary_category", ""),
        snippet=snippet_from_highlight(es_hit),
    )


def _total(hits: dict) -> int:
    total = hits.get("total", 0)
    if isinstance(total, dict):  # ES returns {"value": n, "relation": "eq"}
        return int(total.get("value", 0))
    return int(total or 0)


def parse_response(resp: dict) -> SearchResponse:
    """Parse a full ES search response into a :class:`SearchResponse`.

    When the request carried the T09 facet aggregations, ``facets`` is filled
    (``{name: [(key, count), ...]}``); otherwise it stays ``None``.
    """
    from scholarsearch.search.facets import parse_facets  # local: keeps this module import-light

    hits = resp.get("hits", {})
    aggs = resp.get("aggregations")
    return SearchResponse(
        hits=[hit_from_es(h) for h in hits.get("hits", [])],
        total=_total(hits),
        took_ms=float(resp.get("took", 0)),
        facets=parse_facets(aggs) if aggs else None,
    )
