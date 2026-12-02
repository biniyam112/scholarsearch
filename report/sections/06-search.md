# 6. Search

<!-- Owners: Bereket (6.1–6.4, 6.7), Biniyam (6.5–6.6). Each writes their own subsections; this file only gives the skeleton. -->

Every search mode sits behind one function, `search(es, query, mode, filters, size)`. It returns ranked hits plus facet counts, and the app, the evaluation harness and the benchmarks all call it. Filters (field, category, year range, author) become one shared list of filter clauses. Those clauses run in filter context, so they skip scoring and their results can be cached, and every mode narrows its results the same way.

## 6.1 Keyword search (BM25)
`[Bereket: multi_match over title^3 / abstract / authors^2, fuzziness AUTO with prefix_length 1, title phrase and exact-title boosts, highlighting; final boost values from the dev queries.]`

## 6.2 Query embeddings
`[Bereket: all-MiniLM-L6-v2, normalization, encoding throughput and hardware from T12.]`

## 6.3 Vector search (approximate kNN)
`[Bereket: kNN with filters applied during the HNSW search; num_candidates tuning — recall@10 vs exact search and latency per value (results/knn_tuning.csv).]`

## 6.4 Hybrid search with client-side RRF
`[Bereket: one _msearch, rank window 50, k = 60; why not the built-in retriever (403 on Basic); example where hybrid wins.]`

## 6.5 Facets and trends

Keyword and hybrid requests carry their facet aggregations in the same request:
- `terms` on field group, primary category and author
- a per-year `histogram`

The filters sit in the query's filter context, so the counts describe every paper that matches the query under the current filters, not only the ten hits on screen. Hybrid search takes its counts from its keyword half. In vector mode, an aggregation would only count the k nearest neighbours, which would be misleading in a sidebar, so the app asks for facet counts separately with the same filters.

Publication trends use a `date_histogram` on the publication date with a `terms` sub-aggregation, either by field or by category.
- **Two requests, not one:** the first finds the overall top categories, and the second counts exactly those categories in every year (an `include` list).
- **Why:** the obvious single request keeps each year's *own* top N. On real data that silently dropped Statistics from 2023–2026, because it fell outside those years' own top four, and the chart drew it as zero.
- **Alignment:** years with no papers are filled with zeros, so the series line up. The Kibana dashboards (T18) use the same fields. They also add display names and "has DOI" / "has journal reference" splits as runtime fields, which are computed at query time and cost no index space or mapping change.

Author facets show a benefit of cleaning author names at ingestion (Section 4.1). TeX-accented spellings such as `Schr\"odinger` are converted to Unicode, so they merge with the plain spelling into one bucket. A counter-example is still possible: authors who appear under different forms of their name (initials versus full first name) stay in separate buckets, because we don't do author disambiguation (Section 11).

## 6.6 Autocomplete

`title_suggest` is a `search_as_you_type` field. At index time, Elasticsearch adds 2- and 3-word shingles and an edge-prefix sub-field, so a `bool_prefix` query matches the word still being typed as a prefix. Titles whose words appear in the typed order rank higher. No separate suggester index is needed, and the field costs one extra copy of the title per document.

The median suggestion latency on the full 3,269,967-paper index was 4.2 ms (p95 15.6 ms) over 1 to 3 character prefixes, against a target of under 100 ms. <!-- Source: the T10 comment on issue #10; replace with results/autocomplete/full-run.json once that file is committed. --> The sample run was 23 ms (p50).

## 6.7 Related papers
`[Bereket: more_like_this on title + abstract by _id; optional vector-based related papers for the CS subset.]`
