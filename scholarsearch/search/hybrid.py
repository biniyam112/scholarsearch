"""Hybrid search with client-side Reciprocal Rank Fusion (T15, DESIGN.md §7.3).

The built-in ``rrf`` retriever is Enterprise-licensed (403 on Basic), so we fuse
in Python:

1. One ``_msearch`` with two searches — keyword (§7.1) and kNN (§7.2), each with
   ``size = rank window = 50`` and the same filters — so it's one round trip.
2. ``rrf(d) = Σ_s 1 / (60 + rank_s(d))`` over the two result lists (k = 60,
   Cormack et al. 2009). A document missing from a list contributes nothing.
3. Return the top ``size`` by RRF score, taking the snippet from the keyword hit
   when there is one.

``reciprocal_rank_fusion`` is a pure function, unit tested on hand-made lists.
``build_knn_query``/``embed_query`` come from T14/T12; the import tolerates them
not being merged yet so this PR stays independent.
"""

from __future__ import annotations

from scholarsearch.config import get_settings
from scholarsearch.models import Filters, SearchResponse
from scholarsearch.search._common import hit_from_es
from scholarsearch.search.facets import parse_facets
from scholarsearch.search.keyword import build_keyword_query

try:  # T14 (vector) provides these; T12 provides the embedder underneath
    from scholarsearch.search.vector import build_knn_query, embed_query
except Exception:  # pragma: no cover - resolved when T14 (#14) merges

    def build_knn_query(query_vector, filters, k=10, num_candidates=100):  # type: ignore
        raise RuntimeError("hybrid needs build_knn_query from T14 (scholarsearch.search.vector)")

    def embed_query(text):  # type: ignore
        raise RuntimeError("hybrid needs the query embedder from T12/T14")


RANK_WINDOW = 50  # size of each per-mode list fed to RRF
RRF_K = 60  # the fusion constant (Cormack et al. 2009)


def reciprocal_rank_fusion(
    ranked_lists: list[list[str]], k: int = RRF_K
) -> list[tuple[str, float]]:
    """Fuse ranked id lists into ``(doc_id, score)`` sorted by score desc.

    ``score(d) = Σ_s 1 / (k + rank_s(d))`` with 1-based ranks; a doc absent from
    a list contributes nothing from it. Ties break by doc id for determinism.
    """
    scores: dict[str, float] = {}
    for ranked in ranked_lists:
        for rank, doc in enumerate(ranked, start=1):
            scores[doc] = scores.get(doc, 0.0) + 1.0 / (k + rank)
    return sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))


def _id_of(es_hit: dict) -> str:
    return es_hit.get("_source", {}).get("arxiv_id") or es_hit.get("_id", "")


def hybrid_search(es, q: str, filters: Filters, size: int = 10) -> SearchResponse:
    """Run keyword + kNN in one _msearch and fuse with RRF (DESIGN §7.3)."""
    query_vector = embed_query(q)
    # facets come from the keyword half: counts over every keyword match under the filters
    kw_body = build_keyword_query(q, filters, size=RANK_WINDOW, with_facets=True)
    knn_body = build_knn_query(query_vector, filters, k=RANK_WINDOW)

    index = get_settings().index_alias
    result = es.msearch(index=index, searches=[{}, kw_body, {}, knn_body])
    responses = result["responses"]
    kw_hits = responses[0].get("hits", {}).get("hits", [])
    knn_hits = responses[1].get("hits", {}).get("hits", [])

    # Keep one es-hit per id, preferring the keyword hit (it carries highlights).
    by_id: dict[str, dict] = {}
    for h in knn_hits:
        by_id.setdefault(_id_of(h), h)
    for h in kw_hits:
        by_id[_id_of(h)] = h

    fused = reciprocal_rank_fusion(
        [[_id_of(h) for h in kw_hits], [_id_of(h) for h in knn_hits]], RRF_K
    )
    top = fused[:size]
    hits = [hit_from_es(by_id[doc_id], score=score) for doc_id, score in top]
    took = float(responses[0].get("took", 0)) + float(responses[1].get("took", 0))
    aggs = responses[0].get("aggregations")
    return SearchResponse(hits=hits, total=len(fused), took_ms=took,
                          facets=parse_facets(aggs) if aggs else None)
