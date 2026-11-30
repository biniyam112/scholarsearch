"""The single search entry point (T06).

``search()`` dispatches to the per-mode implementations, which each person
builds behind this boundary:

  - ``keyword`` -> ``scholarsearch.search.keyword``  (T08)
  - ``vector``  -> ``scholarsearch.search.vector``   (T14)
  - ``hybrid``  -> ``scholarsearch.search.hybrid``   (T15)

The app, the evaluation harness and the load generator call only this function.
Mode modules are imported lazily so the contract (``build_filters``, the
dataclasses) is usable before those modules exist, and so importing this package
never pulls in the Elasticsearch client.
"""

from __future__ import annotations

from scholarsearch.models import Filters, Hit, SearchResponse, Mode
from scholarsearch.search.filters import build_filters

__all__ = ["search", "build_filters", "Filters", "Hit", "SearchResponse"]


def search(
    es,
    q: str,
    mode: Mode,
    filters: Filters,
    size: int = 10,
) -> SearchResponse:
    """Run query ``q`` in ``mode`` with ``filters`` and return the top ``size``.

    Parameters
    ----------
    es : elasticsearch.Elasticsearch
        A client from :func:`scholarsearch.config.get_client`.
    q : str
        The user query. For ``vector``/``hybrid`` it is embedded with the same
        MiniLM model used at index time (T12).
    mode : {"keyword", "vector", "hybrid"}
    filters : Filters
        Shared filters, applied in filter context (see ``build_filters``).
    size : int
        Number of hits to return (default 10).
    """
    if mode == "keyword":
        from scholarsearch.search.keyword import keyword_search

        return keyword_search(es, q, filters, size)
    if mode == "vector":
        from scholarsearch.search.vector import vector_search

        return vector_search(es, q, filters, size)
    if mode == "hybrid":
        from scholarsearch.search.hybrid import hybrid_search

        return hybrid_search(es, q, filters, size)
    raise ValueError(
        f"unknown mode {mode!r}; expected 'keyword', 'vector' or 'hybrid'"
    )
