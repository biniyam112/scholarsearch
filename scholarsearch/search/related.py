"""Related papers via more_like_this (T11, DESIGN.md §7.6).

Lexical "more like this" on a paper's title + abstract, keyed by arXiv id. The
MLT query excludes its seed documents by default, so the source paper is left
out of the results. A semantic variant (kNN on the paper's own embedding) is an
optional follow-up once vectors exist (T13/T14).

``build_related_query`` is pure and unit tested without a cluster.
"""

from __future__ import annotations

from scholarsearch.config import get_settings
from scholarsearch.models import SearchResponse
from scholarsearch.search._common import parse_response

# DESIGN §7.6 parameters.
MIN_TERM_FREQ = 1
MAX_QUERY_TERMS = 25
MIN_DOC_FREQ = 5


def build_related_query(arxiv_id: str, size: int = 10, index: str | None = None) -> dict:
    """Return the Elasticsearch request body for related-papers search."""
    index = index or get_settings().index_alias
    return {
        "size": size,
        "query": {
            "more_like_this": {
                "fields": ["title", "abstract"],
                "like": [{"_index": index, "_id": arxiv_id}],
                "min_term_freq": MIN_TERM_FREQ,
                "max_query_terms": MAX_QUERY_TERMS,
                "min_doc_freq": MIN_DOC_FREQ,
            }
        },
        "highlight": {"fields": {"abstract": {"number_of_fragments": 2}}},
    }


def related(es, arxiv_id: str, size: int = 10) -> SearchResponse:
    """Return papers similar to ``arxiv_id`` (the source paper excluded)."""
    index = get_settings().index_alias
    body = build_related_query(arxiv_id, size, index=index)
    resp = es.search(index=index, **body)
    return parse_response(resp)
