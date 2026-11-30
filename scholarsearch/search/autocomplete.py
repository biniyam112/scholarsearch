"""Title autocomplete with ``search_as_you_type`` (T10, DESIGN.md §7.5).

``title_suggest`` is indexed with shingle subfields (``._2gram``, ``._3gram``)
and an ``._index_prefix`` subfield. A ``bool_prefix`` multi_match over them
matches the last, still-being-typed term as a prefix and ranks titles higher
when the typed words appear in order. No fuzziness: it does not combine cleanly
with ``bool_prefix``.
"""

from __future__ import annotations

import statistics
import time
from dataclasses import dataclass
from typing import Any

from scholarsearch.models import Filters
from scholarsearch.search.filters import build_filters

SUGGEST_FIELDS = ["title_suggest", "title_suggest._2gram", "title_suggest._3gram"]


@dataclass
class Suggestion:
    arxiv_id: str
    title: str
    year: int | None = None


def suggest_body(prefix: str, size: int = 5, filters: Filters | None = None) -> dict[str, Any]:
    query: dict[str, Any] = {
        "multi_match": {"query": prefix, "type": "bool_prefix", "fields": SUGGEST_FIELDS}
    }
    clauses = build_filters(filters) if filters else []
    if clauses:
        query = {"bool": {"must": [query], "filter": clauses}}
    return {
        "size": size,
        "query": query,
        "_source": ["title", "year"],
        "track_total_hits": False,
    }


def parse_suggestions(resp: dict[str, Any]) -> list[Suggestion]:
    out, seen = [], set()
    for h in resp["hits"]["hits"]:
        title = h["_source"].get("title", "")
        key = title.casefold()
        if key in seen:  # identical titles (e.g. errata, replications) shown once
            continue
        seen.add(key)
        out.append(Suggestion(arxiv_id=h["_id"], title=title, year=h["_source"].get("year")))
    return out


def suggest(es, prefix: str, size: int = 5, filters: Filters | None = None,
            index: str | None = None) -> list[Suggestion]:
    """Up to ``size`` title suggestions for what the user has typed so far."""
    prefix = prefix.strip()
    if not prefix:
        return []
    if index is None:
        from scholarsearch.config import get_settings

        index = get_settings().index_alias
    # fetch a few extra so de-duplication can still fill `size`
    body = suggest_body(prefix, size=size + 3, filters=filters)
    return parse_suggestions(es.search(index=index, **body))[:size]


def measure_latency(es, prefixes: list[str], repeats: int = 5, index: str | None = None) -> dict[str, float]:
    """p50/p95 client-side latency (ms) of ``suggest`` over ``prefixes`` (T10 acceptance check)."""
    samples: list[float] = []
    for _ in range(repeats):
        for p in prefixes:
            t0 = time.perf_counter()
            suggest(es, p, index=index)
            samples.append((time.perf_counter() - t0) * 1000)
    samples.sort()
    return {
        "n": len(samples),
        "p50_ms": round(statistics.median(samples), 1),
        "p95_ms": round(samples[max(0, int(0.95 * len(samples)) - 1)], 1),
    }
