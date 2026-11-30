"""Vector (approximate kNN) search — stub (filled in T14, DESIGN.md §7.2)."""

from __future__ import annotations

from scholarsearch.models import Filters, SearchResponse


def vector_search(es, q: str, filters: Filters, size: int = 10) -> SearchResponse:
    raise NotImplementedError("vector search is implemented in T14 (#14)")
