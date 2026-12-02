"""Keyword (BM25) search (T08, DESIGN.md §7.1).

Implements the keyword mode behind the ``search()`` contract: a ``bool`` query
with a fuzzy ``multi_match`` over title/abstract/authors, phrase and exact-title
boosts in ``should``, the shared filters in ``filter`` context, and highlighting
on title + abstract.

The query building (``build_keyword_query``) is a pure function and is unit
tested without a cluster. Boost values are the DESIGN §7.1 starting values; the
final hand-tuned values (on dev queries kept out of the eval set) and the live
"returns hits on the full index" check land once ingestion (T07) has loaded data.
"""

from __future__ import annotations

from scholarsearch.config import get_settings
from scholarsearch.models import Filters, SearchResponse
from scholarsearch.search._common import parse_response
from scholarsearch.search.filters import build_filters

# DESIGN §7.1 starting boosts (tuned later on dev queries).
TITLE_BOOST = 3
AUTHORS_BOOST = 2
TITLE_PHRASE_BOOST = 2
TITLE_EXACT_BOOST = 1


def build_keyword_query(q: str, filters: Filters, size: int = 10, with_facets: bool = False) -> dict:
    """Return the Elasticsearch request body for keyword search.

    ``with_facets`` attaches the T09 facet aggregations (DESIGN §7.4): counts
    over every matching paper under the same filters, not just the top ``size``.
    """
    body = {
        "size": size,
        "query": {
            "bool": {
                "must": [
                    {
                        "multi_match": {
                            "query": q,
                            "type": "best_fields",
                            "fields": [
                                f"title^{TITLE_BOOST}",
                                "abstract",
                                f"authors^{AUTHORS_BOOST}",
                            ],
                            "fuzziness": "AUTO",
                            "prefix_length": 1,
                        }
                    }
                ],
                "should": [
                    {
                        "match_phrase": {
                            "title": {"query": q, "slop": 2, "boost": TITLE_PHRASE_BOOST}
                        }
                    },
                    {"match": {"title.exact": {"query": q, "boost": TITLE_EXACT_BOOST}}},
                ],
                "filter": build_filters(filters),
            }
        },
        "highlight": {
            "fields": {"abstract": {"number_of_fragments": 2}, "title": {}}
        },
    }
    if with_facets:
        from scholarsearch.search.facets import facet_aggs

        body["aggs"] = facet_aggs()
    return body


def keyword_search(es, q: str, filters: Filters, size: int = 10) -> SearchResponse:
    """Run keyword search; the response carries facet counts (``SearchResponse.facets``)."""
    body = build_keyword_query(q, filters, size, with_facets=True)
    resp = es.search(index=get_settings().index_alias, **body)
    return parse_response(resp)
