# 2. Cluster architecture and deployment

<!-- Owner: Biniyam. Sources: cluster/docker-compose.yml, DESIGN.md §6.1, results/ingest/*.json (environment blocks). -->

ScholarSearch runs on a three-node Elasticsearch 9.5.7 cluster with Kibana, deployed with Docker Compose on a single laptop. We started from Elastic's official multi-node Compose example and kept its security model:
- A one-shot `setup` container creates a certificate authority and one certificate per node.
- Every node encrypts both node-to-node (transport) and client (HTTP) traffic with TLS.
- Clients authenticate with a password.

The cluster runs on the free Basic license. We chose not to use any feature that needs a paid license (the built-in RRF and linear retrievers, ELSER, and disk-based BBQ vector indexing), and Section 6 explains how we replaced RRF.

**Node roles.** All three nodes are master-eligible data and ingest nodes. With three master-eligible nodes, a master needs two votes (a quorum of 2). The cluster can therefore lose any one node, including the elected master, and still elect a master and keep serving. It can't lose two. Section 9 tests both cases. At three nodes, dedicated master nodes would only add containers on the same hardware.

**Client access.** Each node publishes its HTTP port on the loopback interface (9200–9202), and the Python client is configured with all three addresses. This matters for the availability experiments. A client that knows a single node reports that node's failure as an outage, even though the cluster itself is still serving.

**Memory.** Each node runs in a container with a memory limit of 2 GiB and a fixed JVM heap of 1 GB. Elastic recommends keeping the heap at or below half of the available memory. The rest goes to the operating system's page cache, which Lucene's index files and the HNSW vector graph rely on for fast reads. Kibana gets 1 GiB and is stopped during benchmarks. Two unused features are turned off to save memory and CPU: the machine-learning subsystem (we use no trained models or ELSER) and the GeoIP database downloader. A smaller profile (512 MB heap in 1 GiB) runs the full functional test suite, but its tail latency is too noisy for the numbers we report.

**Limitations of a single-host cluster.** All three nodes share one machine's CPU cores, disk and memory (an Apple-silicon Mac running macOS with 16 GB of RAM; `[TBD: core count and disk type]`). So "adding a node" in our experiments adds parallelism and fault tolerance, but not hardware. We read the scalability results (Section 8) as a measure of how Elasticsearch distributes work, not as capacity planning for separate machines.

Two practical issues came up on Windows with Docker Desktop:
- **`vm.max_map_count`:** Elasticsearch requires at least 262144 for its memory-mapped index files. Docker Desktop's VM already met this.
- **Disk visibility:** Elasticsearch sees the Docker VM's virtual disk, not the host drive. Its disk watermarks reported `[TBD: 7]` % used while the host drive was nearly full, so they can't protect the host. We check host disk space before every large load.
