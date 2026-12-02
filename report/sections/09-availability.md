# 9. Availability

<!-- Owner: Biniyam. Sources: scholarsearch/bench/availability.py, results/availability/*.json, report/figures/a*.png -->

## 9.1 Method

Each run starts from a green three-node cluster serving the full `papers` index (3 primaries, 1 replica). Throughout the run:
- **Search load:** 4 clients replay the query mix.
- **Indexing load:** a writer indexes 10 documents per second into a separate index.
- **Health polling:** a poller records cluster health and the elected master every second, with a 2-second timeout and no retries. A cluster that can't answer is logged as unreachable instead of stalling the timeline.

Nodes are failed with `docker kill`, which simulates a crash, not a graceful shutdown. Each failed node stays down for 120 s and is then restarted.

| Scenario | Failure | Expected behaviour |
|---|---|---|
| A1 | one non-master node | yellow: replicas on the lost node are gone and replicas elsewhere are promoted to primaries. Green on two nodes once replicas are rebuilt, then rebalancing when the node returns |
| A2 | the elected master | as A1, plus a short window with no master while a new one is elected |
| A3 | as A1, with `index.unassigned.node_left.delayed_timeout: 0s` | replicas are rebuilt at once instead of after the default 1-minute wait |
| A4 | two nodes | the quorum is lost, there is no master, and requests fail until a node returns |

**Delayed allocation (A3).** The 1-minute default delay exists because a node that comes back quickly can reuse its own data instead of having it copied across the network. A3 measures what giving that up costs: replicas are rebuilt sooner, at the price of copying data.

## 9.2 Results

All four runs used the same machine and cluster as Section 8 (an Apple-silicon Mac with 16 GB of RAM and three 1 GB-heap nodes) and the full `papers` index: 3,269,967 documents, 3 primaries, 1 replica, 9.7 GB of primary data. The client settings were those of Section 9.1 (4 search clients, 10 indexed documents per second, 120 s down, 30 s baseline).

![Figure 9.1: A2, the master killed (health and nodes, search latency with failures, failed requests per second)](../figures/a2.png)

![Figure 9.2: A4, two of three nodes killed](../figures/a4.png)

**Table 9.2: timings and failures.** "Green after restart" is counted from the moment the killed node was restarted. "Green while down" is the time to a green cluster on the remaining nodes while the node was still down; no scenario got there within its 120 s. We attribute that to the time needed to copy the missing replicas of a 9.7 GB index, but we did not measure the copy separately.

| Scenario | Detect (s) | To yellow (s) | Green while down (s) | Green after restart (s) | No-master polls | Failed search | Failed index |
|---|---|---|---|---|---|---|---|
| A1 | 2 | 2 | not reached | 89 | 0 | 0 | 0 |
| A2 | 9 | 9 | not reached | 72 | 0 | 0 | 0 |
| A3 | 2.99 | 2.99 | not reached | 48 | 0 | 0 | 0 |
| A4 | 1 | 142 | not reached | 25 | 0 | 78 | 15 |

**Table 9.3: failed requests by phase.**

| Scenario | Requests while the node(s) were down | Failed while down | Failed while recovering | Failed in total |
|---|---|---|---|---|
| A1 | 5,064 | 0 | 0 | 0 |
| A2 | 3,270 | 0 | 0 | 0 |
| A3 | 2,839 | 0 | 0 | 0 |
| A4 | 102 | 90 | 3 | 93 |

## 9.3 What the numbers show

- **What clients see versus what the cluster reports.** In A1, A2 and A3 the cluster reported yellow from 2 to 9 s after the kill until 48 to 89 s after the node returned, and yet no request failed: 5,064, 3,270 and 2,839 requests were answered while the node was down. A yellow cluster still answers every query. The client is configured with all three nodes (`ES_HOSTS`, as in `.env.example`) and fails over to another when one does not answer, and we expect that is a large part of why nothing failed. We did not run a client that knows only one node, so we cannot separate that effect from the cluster's own behaviour.
- **Master loss (A2).** The killed node was the master (`es01`) and `es02` took over. The 1-second health poller never caught the cluster without a master (0 no-master polls), and no request failed. The election is fast enough to disappear between two polls.
- **Delayed allocation (A3).** With `delayed_timeout: 0s` the cluster was green 48 s after the node returned, against 89 s in A1 and 72 s in A2. This is the direction we expected, since replicas are rebuilt at once instead of after a one-minute wait. But there is one run per scenario and we do not know the spread between two runs of the same scenario, so we read this as a hint, not a result. Nothing was green while the node was down, even with the delay off.
- **Quorum loss (A4).** The surviving node (`es02`) was the master, but with one of three master-eligible nodes it could not form a quorum, so no master could be elected: the health poller got no answer for 141 one-second polls. During the 121 s the two nodes were down, 77 of 88 searches and 13 of 14 indexing requests failed, 93 failures in the whole run. Health answered again 21 s after the nodes were restarted, and the cluster was green 25 s after the restart. The errors were connection failures (49) and timeouts (40) and a few TLS errors during the restarts (4), not HTTP error responses. Without a master, writes are blocked and replicas cannot be promoted, which is how Elasticsearch avoids two halves of a split cluster accepting different writes. The surviving node held only some of the shard copies (a 3-shard index with 1 replica has 6 copies over 3 nodes), so even a node still willing to answer could not have served every shard. We did not investigate why 11 of the 88 searches still succeeded.

**How far to trust these numbers.**
- **Failed means no usable response.** A request counts as successful if any response came back. Elasticsearch can answer with partial results when some shards are unreachable, and the load generator does not read `_shards.failed`, so "no failed requests" in A1 to A3 means no errors, not necessarily complete answers.
- **The baselines are short.** Each run has a 30 s baseline that starts with a cold page cache, so the latency in that window is higher than later (Figure 9.1), and we do not compare latency across phases. We compare failure counts.
- **One run per scenario, one machine.** A docker kill on a laptop shows how the cluster reacts, not how a fleet of separate machines would.
