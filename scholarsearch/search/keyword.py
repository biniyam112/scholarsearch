"""Keyword (BM25) search — stub (filled in T08, DESIGN.md §7.1)."""

from __future__ import annotations

from scholarsearch.models import Filters, SearchResponse


def keyword_search(es, q: str, filters: Filters, size: int = 10) -> SearchResponse:
    raise NotImplementedError("keyword search is implemented in T08 (#8)")
