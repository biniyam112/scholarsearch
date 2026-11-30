"""The fixed benchmark query mix (T16, DESIGN.md §8.2).

Benchmarks replay raw request bodies rather than calling ``search()``: the
experiments measure the database, so the workload must not change when T08
re-tunes boosts. The keyword body is the core of DESIGN.md §7.1, filtered
queries add the shared filter clauses, and aggregation queries attach the T09
facet aggregations.

Every worker gets its own ``random.Random(seed + worker_id)``, so a run is
reproducible for a given (seed, clients) pair.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from scholarsearch.models import Filters
from scholarsearch.search.facets import facet_aggs
from scholarsearch.search.filters import build_filters

TERMS_FILE = Path(__file__).resolve().parents[2] / "bench" / "queries" / "terms.txt"
GROUPS = ["cs", "math", "physics", "stat", "q-bio", "q-fin", "eess", "econ"]
DEFAULT_WEIGHTS = {"keyword": 0.5, "filtered": 0.3, "aggregation": 0.2}


@dataclass(frozen=True)
class QuerySpec:
    kind: str
    text: str
    body: dict[str, Any]


def load_terms(path: Path = TERMS_FILE) -> list[str]:
    lines = path.read_text(encoding="utf-8").splitlines()
    return [ln.strip() for ln in lines if ln.strip() and not ln.lstrip().startswith("#")]


def keyword_query(text: str) -> dict[str, Any]:
    return {"multi_match": {"query": text, "type": "best_fields",
                            "fields": ["title^3", "abstract", "authors^2"],
                            "fuzziness": "AUTO", "prefix_length": 1}}


def keyword_body(text: str, size: int = 10) -> dict[str, Any]:
    return {"size": size, "query": keyword_query(text), "_source": ["title", "year"]}


def filtered_body(text: str, filters: Filters, size: int = 10) -> dict[str, Any]:
    return {"size": size, "_source": ["title", "year"],
            "query": {"bool": {"must": [keyword_query(text)], "filter": build_filters(filters)}}}


def aggregation_body(text: str) -> dict[str, Any]:
    return {"size": 0, "query": keyword_query(text), "aggs": facet_aggs(), "track_total_hits": True}


class QueryMix:
    def __init__(self, terms: list[str], weights: dict[str, float] | None = None, seed: int = 42,
                 year_span: tuple[int, int] = (1995, 2026)):
        if not terms:
            raise ValueError("empty term list")
        self.terms = terms
        self.weights = weights or DEFAULT_WEIGHTS
        unknown = set(self.weights) - set(DEFAULT_WEIGHTS)
        if unknown:
            raise ValueError(f"unknown query kinds: {unknown}")
        self.kinds = list(self.weights)
        self.cum = list(self.weights.values())
        self.rng = random.Random(seed)
        self.year_span = year_span

    def random_filters(self) -> Filters:
        lo = self.rng.randint(self.year_span[0], self.year_span[1] - 1)
        return Filters(groups=[self.rng.choice(GROUPS)], year_from=lo,
                       year_to=self.rng.randint(lo, self.year_span[1]))

    def next(self) -> QuerySpec:
        kind = self.rng.choices(self.kinds, weights=self.cum)[0]
        text = self.rng.choice(self.terms)
        if kind == "keyword":
            return QuerySpec(kind, text, keyword_body(text))
        if kind == "filtered":
            return QuerySpec(kind, text, filtered_body(text, self.random_filters()))
        return QuerySpec(kind, text, aggregation_body(text))


def parse_weights(spec: str | None) -> dict[str, float] | None:
    """``"keyword=0.6,filtered=0.4"`` -> ``{"keyword": 0.6, "filtered": 0.4}``."""
    if not spec:
        return None
    out = {}
    for part in spec.split(","):
        k, _, v = part.partition("=")
        out[k.strip()] = float(v)
    return out
