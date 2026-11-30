# 9. Availability

<!-- Owner: Biniyam. Sources: scholarsearch/bench/availability.py, results/availability/*.json, report/figures/a*.png -->

## 9.1 Method

Each run starts from a green three-node cluster serving the full `papers` index (3 primaries, 1 replica). Throughout the run:
- **Search load:** `[TBD: 4]` clients replay the query mix.
- **Indexing load:** a writer indexes `[TBD: 10]` documents per second into a separate index.
- **Health polling:** a poller records cluster health and the elected master every second, with a 2-second timeout and no retries. A cluster that can't answer is logged as unreachable instead of stalling the timeline.

Nodes are failed with `docker kill`, which simulates a crash, not a graceful shutdown. Each failed node stays down for `[TBD: 120]` s and is then restarted.

| Scenario | Failure | Expected behaviour |
|---|---|---|
| A1 | one non-master node | yellow: replicas on the lost node are gone and replicas elsewhere are promoted to primaries. Green on two nodes once replicas are rebuilt, then rebalancing when the node returns |
| A2 | the elected master | as A1, plus a short window with no master while a new one is elected |
| A3 | as A1, with `index.unassigned.node_left.delayed_timeout: 0s` | replicas are rebuilt at once instead of after the default 1-minute wait |
| A4 | two nodes | the quorum is lost, there is no master, and requests fail until a node returns |

**Delayed allocation (A3).** The 1-minute default delay exists because a node that comes back quickly can reuse its own data instead of having it copied across the network. A3 measures what giving that up costs: replicas are rebuilt sooner, at the price of copying data.

## 9.2 Results

| Scenario | Detect (s) | To yellow (s) | Green while down (s) | Green after restart (s) | No-master polls | Failed search | Failed index |
|---|---|---|---|---|---|---|---|
| A1 | `[TBD]` | | | | | | |
| A2 | | | | | | | |
| A3 | | | | | | | |
| A4 | | | | | | | |

<!-- Figure 9.1: timeline of A2 (health + nodes, latency with failures, failed requests per second) -->

**To discuss once the numbers are in:**
- **What clients see versus what the cluster reports:** a yellow cluster still answers every query.
- **Effect of the client knowing all three nodes:** the client retries on another node when one fails.
- **Master election and A4:** how long the election takes, and why losing two of three nodes stops the cluster entirely even though one copy of every shard may survive.
