"""Translate a :class:`~scholarsearch.models.Filters` into Elasticsearch filter
clauses (T06, DESIGN.md §7).

The returned list goes into ``bool.filter`` for keyword/hybrid search and into
``knn.filter`` for vector search, so every mode narrows the same way and facet
counts describe the filtered set. Clauses run in filter context: no scoring,
cacheable.

Pure function, standard library only — unit-tested without a cluster (T06).
"""

from __future__ import annotations

from scholarsearch.models import Filters


def build_filters(filters: Filters) -> list[dict]:
    """Return the shared list of filter clauses for ``filters``.

    Empty lists and unset bounds contribute no clause, so an empty ``Filters``
    yields ``[]`` (match everything). ``only_embedded`` adds the
    ``has_embedding`` term that restricts a search to the ~300k vector subset,
    which keeps the three-mode evaluation fair (DESIGN.md §8.1).
    """
    clauses: list[dict] = []

    if filters.groups:
        clauses.append({"terms": {"groups": filters.groups}})

    if filters.categories:
        clauses.append({"terms": {"categories": filters.categories}})

    if filters.year_from is not None or filters.year_to is not None:
        year_range: dict = {}
        if filters.year_from is not None:
            year_range["gte"] = filters.year_from
        if filters.year_to is not None:
            year_range["lte"] = filters.year_to
        clauses.append({"range": {"year": year_range}})

    if filters.authors:
        clauses.append({"terms": {"authors.keyword": filters.authors}})

    if filters.only_embedded:
        clauses.append({"term": {"has_embedding": True}})

    return clauses
