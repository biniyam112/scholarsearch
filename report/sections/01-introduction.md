# 1. Introduction

<!-- Owner: both. Draft by Biniyam from the proposal; Bereket to revise. -->

Researchers searching the literature run into two problems. The first is **volume**: arXiv alone holds `[TBD: 3,269,967]` papers (snapshot of 30 November 2026, Section 5), and thousands more arrive every week. The second is **vocabulary mismatch**.
- **Keyword search** misses papers that describe the same idea in other words. "LLM hallucination" and "factual errors in large language models" share no terms.
- **Purely semantic search** has the opposite weakness: it can miss the exact model names, acronyms and author names that researchers type deliberately.

We built **ScholarSearch**, a search engine for arXiv papers that combines both approaches on a distributed document store. Users can:
- search with typos and loose wording
- filter by research field, year and author, and see facet counts for each
- get title suggestions as they type
- find papers related to one they're reading
- see how fields have grown over time

## 1.1 Why Elasticsearch

Elasticsearch is a distributed document store built on Apache Lucene, and the problem maps onto its features directly:

| Need | Elasticsearch feature | Section |
|---|---|---|
| Papers with many optional fields (DOI, journal reference, …) | schema-flexible JSON documents, with optional fields simply left out | 3 |
| Fast, typo-tolerant keyword search | inverted index, BM25, custom analyzers, search-time synonyms | 3, 6 |
| Search by meaning | `dense_vector` fields with approximate kNN (HNSW), on the free Basic license | 3, 6 |
| Facets and trends | aggregations computed at query time | 6 |
| Scale and fault tolerance | sharding and replication across nodes | 8, 9 |

## 1.2 Contributions

1. **A document model and index design** for academic metadata: denormalized taxonomy, flat author arrays, an explicitly pinned vector quantization, search-time synonyms, and versioned indices behind an alias (Section 3).
2. **A hybrid search mode** that fuses keyword and vector results with Reciprocal Rank Fusion in the application. The built-in fusion needs a paid license (Section 6).
3. **An evaluation of search quality:** keyword vs vector vs hybrid on 30 hand-judged queries, measured with P@10 and nDCG@10 (Section 7).
4. **Measurements of scalability** (data size, shard count, node count; Section 8) and **availability** (node and master failures under load; Section 9) on a three-node cluster, plus a PostgreSQL full-text baseline (Section 10).

## 1.3 Results in brief

`[TBD: two or three sentences once Sections 7–9 have numbers — e.g. hybrid vs keyword nDCG@10, latency growth from 250k to 3.2M, failed requests during a node failure.]`
