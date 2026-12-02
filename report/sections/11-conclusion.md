# 11. Conclusion

<!-- Owner: both. Skeleton by Biniyam; fill once Sections 7–10 have results. -->

## 11.1 Findings

- **Search quality (Section 7):** `[TBD: hybrid vs keyword vs vector, P@10 / nDCG@10, and where each mode wins — exact-term vs paraphrase queries.]`
- **Scalability (Section 8):** Median query latency grew 3× (30 to 89 ms) while the data grew 13× (250k to 3.27M documents). The p95 grew 11× (60 to 665 ms), mostly through the facet queries (44 to 440 ms). At 1M documents, 3 shards instead of 1 cost about 1.9× the median latency, and 6 shards cost 2.9×. Going from one node to three on one host did not change query latency and raised indexing speed by 23%.
- **Availability (Section 9):** Losing one node, including the master, failed none of the 11,173 requests sent while it was down, and the cluster was green 48 to 89 s after the node returned. Losing two of three nodes failed 93 requests, and the cluster answered again 21 s after the nodes were restarted.
- **Against PostgreSQL (Section 10):** `[TBD: keyword and facet latency vs PostgreSQL full-text search at the same sizes.]`

## 11.2 Lessons about the database

- **Design for the queries:** with no joins, the document model follows the queries. Denormalizing the taxonomy and flattening authors made every facet a single aggregation.
- **Pin defaults that change between versions:** Elasticsearch's default vector quantization changed three times within 9.x. Pinning it keeps results reproducible.
- **Search-time synonyms with an updateable set:** the vocabulary can change without reindexing 3.2M documents.
- **Aliases and versioned indices:** a schema change becomes a build-then-switch operation with no downtime and a one-call rollback.
- **Defaults that shape availability:** settings like `delayed_timeout` directly shape what an outage looks like, so they belong in an availability experiment.
- **Test against a real cluster early:** several behaviours only showed up on a live cluster. One was component-template validation. Another was runtime scripts that can't read text fields. A third was Elasticsearch not seeing the host disk from inside Docker.
- **Test against real data, not only a sample:** a per-year top-N aggregation silently dropped a whole field from the trend chart, and only real data showed it.
- **Runtime fields read `_source` for text fields:** a query-time field computed from a text field has to read every document's stored source. A plain `exists` filter answers the same question from the index, several times faster.
- **Kibana objects as code:** create them through the API rather than by importing them. Hand-built saved objects without a version stamp go through Kibana's legacy upgrade steps on import, and those fail on modern Lens visualizations.

## 11.3 Limitations

- All three nodes ran on one machine, so adding nodes added parallelism and fault tolerance but not hardware (Section 2).
- Embeddings cover about 300k computer-science papers, not the full corpus. The quality evaluation therefore uses that subset for every mode.
- Relevance judgments come from two people on 30 queries, and are pooled from the systems being compared.
- There is no author disambiguation, no full text, and no citation graph.

## 11.4 Future work

`[TBD: e.g. embeddings for all papers, BBQ/bbq_disk under a different license, multi-host deployment, learning-to-rank on top of the fused list.]`
