"""Shared data contract for every search mode (T06).

These dataclasses are the boundary between the three search implementations
(keyword/vector/hybrid, built by Bereket behind ``search()``) and the three
callers (the Streamlit app, the evaluation harness, the load generator).
Everything crosses this boundary and nothing else, so a change here needs both
teammates' approval (see CODEOWNERS and docs/TASKS.md).

Only the standard library is imported, so this module can be used without the
Elasticsearch client installed.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

Mode = Literal["keyword", "vector", "hybrid"]


@dataclass
class Filters:
    """Shared filter object applied, in filter context, by every search mode.

    Maps to the clause list in ``scholarsearch.search.filters.build_filters``
    (DESIGN.md §7). Empty lists and ``None`` fields contribute no clause.
    """

    groups: list[str] = field(default_factory=list)
    categories: list[str] = field(default_factory=list)
    year_from: int | None = None
    year_to: int | None = None
    authors: list[str] = field(default_factory=list)
    only_embedded: bool = False  # restricts to the ~300k vector subset (has_embedding)


@dataclass
class Hit:
    """One result row. ``snippet`` is a highlighted fragment when available."""

    arxiv_id: str
    score: float
    title: str
    authors: list[str]
    year: int
    primary_category: str
    snippet: str | None = None


@dataclass
class SearchResponse:
    """What ``search()`` returns to the app / evaluation / load generator.

    ``facets`` is filled by the aggregation code (T09) when present: a mapping
    from facet name (e.g. ``"groups"``) to ``(bucket_key, doc_count)`` pairs.
    """

    hits: list[Hit]
    total: int
    took_ms: float
    facets: dict[str, list[tuple[str, int]]] | None = None
