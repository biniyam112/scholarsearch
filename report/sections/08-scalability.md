# 8. Scalability

<!-- Owner: Biniyam. Sources: scholarsearch/bench/{scalability,loadgen}.py, results/scalability/runs.csv, report/figures/s1-3.png -->

## 8.1 Method

We varied one factor at a time and kept everything else fixed (Table 8.1).

| Run set | Varied | Fixed |
|---|---|---|
| S1 data growth | 250k, 1M, full (`[TBD: 3.2M]`) documents | 3 nodes, 3 primaries, 1 replica |
| S2 shard count | 1, 3, 6 primary shards | 1M documents, 3 nodes, 1 replica |
| S3 node count | 1, 2, 3 nodes | 1M documents, 3 primaries, 0 replicas |

**Data subsets.** The subsets are nested (250k ⊂ 1M ⊂ full) and chosen by hashing the arXiv ID. Taking the first N lines of the file would have selected mostly old papers.

**Each run:**
1. loads a fresh index with production settings, recording indexing throughput
2. replays a fixed query workload `[TBD: 2]` times
3. records storage size per document

**Query workload.** `[TBD: 8]` concurrent clients replay a seeded mix of queries drawn from 125 query strings across all arXiv groups:
- 50% keyword queries
- 30% keyword queries with a field and year-range filter
- 20% keyword queries with facet aggregations

Each repetition has a `[TBD: 15]` s warm-up followed by `[TBD: 120]` s of measurement. Every search sets `request_cache=false`, so repeated queries don't measure the shard request cache. We report the median over repetitions of p50 latency, p95 latency and throughput.

**Shrinking the cluster for S3** follows the documented decommission procedure:
1. An allocation filter moves every shard, including system indices, off the leaving nodes.
2. The leaving nodes are excluded from the master voting configuration.
3. Only then are they stopped.

Without step 2, stopping two of three master-eligible nodes would leave the remaining node without a quorum, and so without a master. S3 uses 0 replicas because a replica can never be placed on the same node as its primary.

## 8.2 Results

<!-- Figure 8.1: report/figures/s1.png — latency and throughput vs documents -->
<!-- Figure 8.2: report/figures/s2.png — vs primary shards -->
<!-- Figure 8.3: report/figures/s3.png — vs nodes -->

| Run | Docs | Index docs/s | Bytes/doc | Queries/s | p50 ms | p95 ms |
|---|---|---|---|---|---|---|
| `[TBD: fill from results/scalability/runs.csv]` | | | | | | |

**To discuss once the numbers are in:**
- **Data growth:** how latency grows as the data grows, given that BM25 cost scales with the length of the posting lists.
- **Shard count:** whether 6 small shards are slower than 3, as Elastic's over-sharding guidance predicts, because each extra shard adds fixed per-shard work to every query.
- **Node count:** what adding nodes does on one physical host. We expect query parallelism to improve, but no new CPU capacity (Section 2).
