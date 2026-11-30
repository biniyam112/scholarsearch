# bench/

Owner: **Biniyam**. The benchmark harness (T16), scalability runs (T22) and availability runs (T23). Design: [DESIGN.md §8.2–§8.3](../docs/DESIGN.md).

The code lives in the `scholarsearch.bench` package. This folder holds the workload definition (`queries/terms.txt`) and these notes.

## Load generator (T16)

```powershell
python -m scholarsearch.bench.loadgen --index papers --clients 8 --duration 120 --warmup 15 --name s1-250k
python -m scholarsearch.bench.loadgen --index papers --clients 4 --duration 300 --trickle-rate 20 --name a1
```

- **Workload:** a seeded mix of 50% keyword, 30% filtered (random group plus year range) and 20% aggregation (the T09 facets) queries. Query text is drawn from `queries/terms.txt`.
  - Queries are sent as raw request bodies rather than through `search()`, so the benchmark doesn't change when T08 re-tunes boosts.
  - `request_cache=false` on every search.
  - Each client thread gets its own seed (`seed + client_id`), so a run is reproducible.
- **Indexing trickle:** `--trickle-rate` adds a writer thread that indexes N docs/s into `bench-trickle`, separate from the serving index.
- **Outputs:**
  - `results/raw/<name>/requests.csv`: one row per request (`t, kind, latency_ms, ok, error, hits, warmup`). Gitignored.
  - `results/loadgen/<name>.json`: the summary. It has throughput, p50/p95/p99 and error counts per query kind, measured after warm-up, plus the environment (ES version, nodes, heap, git commit) and index stats (docs, shards, replicas, store size).

## Health poller

```powershell
python -m scholarsearch.bench.health --duration 300 --out results/raw/a1/health.csv
```

Polls once per second with a 2 s timeout and no client retries. Each row records `status, nodes, active/unassigned/initializing/relocating shards, active %, master`. An unreachable cluster is logged as `unreachable`, and a cluster with no elected master as `red`, instead of the timeline stalling.

## Cluster control

`scholarsearch.bench.docker_ctl` kills, stops and starts nodes. `resize(es, n)` shrinks the cluster safely:
1. It first adds the leaving nodes to the voting-config exclusions (`POST _cluster/voting_config_exclusions`).
2. Without that step, stopping 2 of the 3 master-eligible nodes would leave no quorum and no master.
3. When the cluster grows back to 3 nodes, it clears the exclusions.

## Rules for runs that go in the report

- Stop Kibana during benchmarks (`docker compose ... stop kibana`), so it doesn't compete for memory.
- Keep everything fixed except the variable under test: `ES_HEAP`, client count, duration, seed and the terms file. Every summary records them.
- Run each configuration at least twice. Report the median, and mention any outlier.
