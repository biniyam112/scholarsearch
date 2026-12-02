# 8. Scalability

<!-- Owner: Biniyam. Sources: scholarsearch/bench/{scalability,loadgen}.py, results/scalability/runs.csv, report/figures/s1-3.png -->

## 8.1 Method

We varied one factor at a time and kept everything else fixed (Table 8.1).

| Run set | Varied | Fixed |
|---|---|---|
| S1 data growth | 250k, 1M, full (3,269,967) documents | 3 nodes, 3 primaries, 1 replica |
| S2 shard count | 1, 3, 6 primary shards | 1M documents, 3 nodes, 1 replica |
| S3 node count | 1, 2, 3 nodes | 1M documents, 3 primaries, 0 replicas |

**Data subsets.** The subsets are nested (250k ⊂ 1M ⊂ full) and chosen by hashing the arXiv ID. Taking the first N lines of the file would have selected mostly old papers.

**Each run:**
1. loads a fresh index with production settings, recording indexing throughput
2. replays a fixed query workload 2 times
3. records storage size per document

**Query workload.** 8 concurrent clients replay a seeded mix of queries drawn from 126 query strings spread across arXiv groups:
- 50% keyword queries
- 30% keyword queries with a field and year-range filter
- 20% keyword queries with facet aggregations

Each repetition has a 15 s warm-up followed by 120 s of measurement. Every search sets `request_cache=false`, so repeated queries don't measure the shard request cache. We report the median over repetitions of p50 latency, p95 latency and throughput.

**Shrinking the cluster for S3** follows the documented decommission procedure:
1. An allocation filter moves every shard, including system indices, off the leaving nodes.
2. The leaving nodes are excluded from the master voting configuration.
3. Only then are they stopped.

Without step 2, stopping two of three master-eligible nodes would leave the remaining node without a quorum, and so without a master. S3 uses 0 replicas because a replica can never be placed on the same node as its primary.

## 8.2 Results

All nine loads ran on one machine: an Apple-silicon Mac (macOS, 16 GB RAM) with three Elasticsearch 9.5.7 containers, each with a 1 GB heap (`results/scalability/runs.csv`, columns `es_version` and `heap_max_bytes`). Each row is the median of the load's two repetitions. No query failed in any of the 18 repetitions.

![Figure 8.1: latency and throughput against documents (S1)](../figures/s1.png)

![Figure 8.2: against primary shards (S2)](../figures/s2.png)

![Figure 8.3: against nodes (S3)](../figures/s3.png)

**Table 8.2: all runs.** The 1M, 3-shard, 1-replica configuration was loaded twice, once as part of S1 and once as part of S2.

| Run | Docs | Index docs/s | Bytes/doc | Queries/s | p50 ms | p95 ms |
|---|---|---|---|---|---|---|
| S1 250k | 250,000 | 4,143 | 4,113 | 245 | 30 | 60 |
| S1 1M, 3 shards | 1,000,000 | 4,853 | 4,221 | 116 | 50 | 194 |
| S1 full | 3,269,967 | 4,105 | 3,006 | 48 | 89 | 665 |
| S2 1 shard | 1,000,000 | 4,081 | 4,482 | 141 | 29 | 230 |
| S2 3 shards | 1,000,000 | 3,981 | 3,702 | 106 | 55 | 217 |
| S2 6 shards | 1,000,000 | 3,497 | 3,403 | 78 | 84 | 242 |
| S3 3 nodes | 1,000,000 | 7,160 | 3,432 | 110 | 54 | 208 |
| S3 2 nodes | 1,000,000 | 6,596 | 4,029 | 110 | 52 | 218 |
| S3 1 node | 1,000,000 | 5,833 | 4,104 | 110 | 53 | 208 |

**Table 8.3: median latency by query type, S1.**

| Run | Keyword p50 ms | Filtered p50 ms | Aggregation p50 ms |
|---|---|---|---|
| S1 250k | 28 | 28 | 44 |
| S1 1M, 3 shards | 44 | 46 | 134 |
| S1 full | 75 | 81 | 440 |

## 8.3 What the numbers show

- **Data growth.** The data grew 13× (250k to 3.27M documents). Median latency grew 3.0× (30 to 89 ms) and throughput fell 5.1× (245 to 48 queries/s). The tail grew faster than the median: p95 rose 11× (60 to 665 ms). Most of the growth comes from the facet queries: their median rose from 44 to 440 ms, against 28 to 75 ms for plain keyword queries. A facet has to visit every matching document, while a keyword query only has to find the best ten. On the full index the first repetition was slower than the second (p50 101 against 77 ms), which we read as a cold page cache, so the median of two repetitions hides some of that cost.
- **Shard count.** More shards were slower, as the over-sharding guidance predicts. At 1M documents the median latency was 29 ms with 1 shard, 55 ms with 3 and 84 ms with 6, and throughput fell from 141 to 106 to 78 queries/s. Every shard adds fixed work to each query, and on one host the shards also share the same cores. The p95 barely moved (230, 217 and 242 ms), and neither did the median of the facet queries (150, 154 and 171 ms). The extra cost fell on the keyword queries, whose median rose from 25 to 49 to 76 ms: a query that is already cheap pays the per-shard overhead in full. We still run 3 shards for the reasons in Section 3. This measures the price of that choice: about 1.9× the median latency of a single shard at this size.
- **Node count.** Going from 1 to 3 nodes changed nothing for queries: median latency was 53, 52 and 54 ms and throughput 110, 110 and 110 queries/s. That is what we expected, since all three nodes share one machine's cores (Section 2), so extra nodes bring no extra capacity. Indexing did improve a little, from 5,833 to 6,596 to 7,160 documents/s (+23% from 1 to 3 nodes).
- **Replicas.** The 3-node run with no replicas indexed at 7,160 documents/s. The same configuration with one replica indexed at 4,853 and 3,981 documents/s in its two loads, 32% to 44% slower, because every document is written twice. Query throughput did not change (110 against 116 and 106 queries/s).

**How far to trust these numbers.**
- **Repeatability:** the repeated 1M, 3-shard load gave a median latency of 50 and 55 ms and an indexing rate of 4,853 and 3,981 documents/s. Differences of about 10% in latency and 20% in indexing speed between identical runs are noise, so smaller differences than that mean nothing. The shard-count effect (a factor of three) and the data-growth effect are well above it. The node-count result is a flat line within it.
- **Bytes per document** ranged from 3,403 to 4,482 and was 4,221 and 3,702 for the repeated load. The store size was read right after each load, before background merging had settled, so we don't draw storage conclusions from this column.
- **One machine, one hardware configuration, two repetitions per run.** The conclusions are about how the work is distributed, not capacity planning for separate machines.
