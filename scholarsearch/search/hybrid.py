"""Hybrid (client-side RRF) search — stub (filled in T15, DESIGN.md §7.3)."""

from __future__ import annotations

from scholarsearch.models import Filters, SearchResponse


def hybrid_search(es, q: str, filters: Filters, size: int = 10) -> SearchResponse:
    raise NotImplementedError("hybrid search is implemented in T15 (#15)")
