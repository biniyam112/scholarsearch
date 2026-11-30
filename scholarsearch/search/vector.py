"""Vector (approximate kNN) search (T14, DESIGN.md §7.2).

Embeds the query with the same MiniLM model used at index time (T12) and runs an
approximate kNN over the ``embedding`` field, with the shared filters applied
*inside* ``knn.filter`` so the k results all match the filter.

``build_knn_query`` and ``build_exact_query`` are pure and unit tested without a
cluster. ``build_exact_query`` (``script_score`` + ``dotProduct``) is the exact
ground truth the num_candidates tuning compares against (``knn_tuning.py``).
"""

from __future__ import annotations

from scholarsearch.config import get_settings
from scholarsearch.models import Filters, SearchResponse
from scholarsearch.search._common import parse_response
from scholarsearch.search.filters import build_filters

try:  # T12 provides the query embedder; tolerate it not being present/merged yet
    from scholarsearch.embed.query import embed_query
except Exception:  # pragma: no cover - resolved once T12 (#12) is on main

    def embed_query(text: str) -> list[float]:
        raise RuntimeError(
            "vector search needs the query embedder from T12 "
            "(scholarsearch.embed.query); install deps and merge T12"
        )

EMBEDDING_FIELD = "embedding"
# Provisional default; T14 tuning picks the smallest num_candidates with
# recall@10 >= 0.95 and records it here + in DESIGN §7.2.
DEFAULT_NUM_CANDIDATES = 100


def build_knn_query(
    query_vector: list[float],
    filters: Filters,
    k: int = 10,
    num_candidates: int = DEFAULT_NUM_CANDIDATES,
) -> dict:
    """Approximate kNN request body (DESIGN §7.2).

    ``num_candidates`` is raised to at least ``k`` since it must be >= k.
    """
    return {
        "size": k,
        "knn": {
            "field": EMBEDDING_FIELD,
            "query_vector": query_vector,
            "k": k,
            "num_candidates": max(k, num_candidates),
            "filter": build_filters(filters),
        },
        "_source": {"excludes": ["title_suggest"]},
    }


def build_exact_query(query_vector: list[float], filters: Filters, size: int = 10) -> dict:
    """Exact kNN ground truth via ``script_score`` + ``dotProduct`` (DESIGN §7.2).

    ``dotProduct`` on unit vectors is in [-1, 1]; +1.0 keeps the score
    non-negative as Elasticsearch requires.
    """
    return {
        "size": size,
        "query": {
            "script_score": {
                "query": {"bool": {"filter": build_filters(filters)}},
                "script": {
                    "source": f"dotProduct(params.qv, '{EMBEDDING_FIELD}') + 1.0",
                    "params": {"qv": query_vector},
                },
            }
        },
        "_source": {"excludes": ["title_suggest"]},
    }


def recall_at_k(approx_ids: list[str], exact_ids: list[str], k: int = 10) -> float:
    """Fraction of the exact top-k that the approximate search also returned."""
    exact = set(exact_ids[:k])
    if not exact:
        return 1.0
    hit = sum(1 for i in approx_ids[:k] if i in exact)
    return hit / len(exact)


def vector_search(es, q: str, filters: Filters, size: int = 10) -> SearchResponse:
    """Embed ``q`` and run approximate kNN; return the parsed response."""
    query_vector = embed_query(q)
    body = build_knn_query(query_vector, filters, k=size)
    resp = es.search(index=get_settings().index_alias, **body)
    return parse_response(resp)
