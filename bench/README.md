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

## Scalability runs (T22)

```powershell
pip install -e .[bench]                                        # matplotlib for plots
python -m scholarsearch.bench.scalability plan                 # run matrix + disk estimate
python -m scholarsearch.bench.scalability run --set S1 --dry-run
python -m scholarsearch.bench.scalability run --set S1 --repeats 2 --clients 8 --duration 120
python -m scholarsearch.bench.plots scalability                # results/scalability/s1.png, s2.png, s3.png
```

- **The run matrix (DESIGN §8.2):**
  - S1 varies the data size (250k / 1M / full) with 3 nodes and 3p/1r.
  - S2 varies the primary shards (1 / 3 / 6) with 1M docs.
  - S3 varies the node count (1 / 2 / 3) with 1M docs and **0 replicas**.
  - `bench-1m-3p1r-n3` is shared by S1 and S2, so it runs once.
- **Each run:**
  1. resizes the cluster
  2. loads a **fresh** bench index with production settings (`--prod-settings`), so indexing throughput reflects a live cluster
  3. replays the query mix `--repeats` times and appends one row per repeat to `results/scalability/runs.csv`
  4. deletes the index (`--keep` keeps it)
- **Disk:** run `plan` first. The full-size index with a replica needs roughly 10 GB more on `C:`.
- **Requires:** T07 ingestion and T03 subset lists (`data/subsets/ids-*.txt`).

## Availability runs (T23)

```powershell
python -m scholarsearch.bench.availability run --scenario A1 --dry-run
python -m scholarsearch.bench.availability run --scenario A1 --down 120     # ~5 min
python -m scholarsearch.bench.availability plot a1-20261201-101500          # timeline PNG
```

| Scenario | Failure | What it shows |
|---|---|---|
| A1 | `docker kill` one non-master node | yellow → replicas promoted → green on 2 nodes after the 1 m delayed allocation → node back → green on 3 |
| A2 | kill the elected master | adds a master election gap: polls with no master, and the master changes |
| A3 | A1 with `index.unassigned.node_left.delayed_timeout: 0s` | replicas rebuilt at once, so green comes earlier but with more data copied |
| A4 | kill two nodes | quorum lost: no master, requests fail until the nodes return |

- **Each run:**
  1. starts from a green 3-node cluster
  2. runs the search load plus an indexing trickle the whole time
  3. kills the target(s) after `--baseline`, keeps them down for `--down`, then restarts them with `docker start`
  4. waits for green on 3 nodes, then keeps measuring for a short tail
- **Metrics** (`results/availability/<run>.json`):
  - time to detect, time to yellow, green while down, green after restart
  - polls with no master, and master changes
  - failed search and index requests, the error window
  - latency per phase (before / node down / recovering / after)
- **Restore:** A3 restores `delayed_timeout` to `1m` afterwards.

## Full real-data run (one command)

```powershell
python -m scholarsearch.bench.full_run preflight --serving full   # checks only, changes nothing
python -m scholarsearch.bench.full_run run --dry-run              # every command, in order
python -m scholarsearch.bench.full_run run                        # resumable: --resume after a failure
```

- **Steps, in order:**
  1. `bench`: T22 sets S1/S2/S3. The S1 full-size run, a full load with 0 failures, is the T07 evidence.
  2. `serving`: reset, then `papers-v1` behind the alias.
  3. `papers_v2`: T13 with the T12 embeddings.
  4. `t23`: scenarios A1–A4.
  5. `perf`: the T10 latency target.
  6. `plots`.
- **Bench indices** are deleted after each run, so they never sit next to the serving index.
- **Preflight** blocks on:
  - too little disk for the peak phase
  - a missing snapshot or subset lists
  - a cluster that isn't green with 3 nodes

  It only warns on low RAM, on `ES_HEAP` below 1g, and on a missing embeddings file (the T13 step is then skipped).
- **Disk estimate:** uses 2,705 bytes per paper, measured on the real 250k load before a force merge, plus 25% headroom:

  | Phase | Peak |
  |---|---|
  | S1 full-size run (3.27M papers + replica) | ~20.6 GiB |
  | Serving index, full corpus | ~20.6 GiB |
  | T13 with full v1 + v2 side by side | ~42.6 GiB |
  | T13 with `--serving 1m` | ~14 GiB |

  A 16 GB laptop with about 8 GB free can't do the full run. It needs a machine with about 45 GB free, or the 1M serving variant plus about 21 GB free for S1.

### Scaled preset (default): for a machine that cannot hold the whole corpus

```powershell
python -m scholarsearch.bench.full_run preflight          # --scale scaled is the default
python -m scholarsearch.bench.full_run run --dry-run
python -m scholarsearch.bench.full_run run                # add --skip t23 if A1-A4 were run separately
```

| | `--scale full` | `--scale scaled` |
|---|---|---|
| S1 data growth | 250k, 1M, 3.27M | 250k, 500k, 1M |
| S2 shards (1, 3, 6) | at 1M | at 500k |
| S3 replicas and nodes | at 1M | at 500k |
| Serving index | whole corpus | the 300k CS papers (the ones with vectors) |
| Peak disk | about 42.6 GiB | about 6.3 GiB (1M with a replica) |

- **The `bench` step starts with `es/setup.py --reset`**, which drops the local `papers-*` and `bench-*` indices, so the old serving index never sits next to the biggest bench index. The `serving` and `papers_v2` steps rebuild it afterwards.
- **One scalability call runs all three sets.** Runs shared between sets, such as 500k with 3 shards and 1 replica, are loaded once.
- **Nothing is measured above 1M**, so the report must not make claims about the full 3.27M corpus for Elasticsearch.
- **The 500k list** (`ids-500k.txt`) nests between the 250k and 1M lists and leaves their contents and checksums unchanged. Rebuild the lists with `python -m scholarsearch.subsets` to get it.
