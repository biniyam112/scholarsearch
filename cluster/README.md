# cluster/

Owner: **Biniyam** (T02). A three-node Elasticsearch 9.5.7 cluster plus Kibana, using Docker Compose. Design: [DESIGN.md §6.1](../docs/DESIGN.md).

| Container | Role | Host port |
|---|---|---|
| `es01`, `es02`, `es03` | master + data + ingest | `127.0.0.1:9200`, `:9201`, `:9202` |
| `kibana` | dashboards (T18) | `127.0.0.1:5601` |
| `setup` | one-shot: generates the CA and node certificates in `cluster/certs/` (gitignored), sets the `kibana_system` password | – |

Security is on (TLS + passwords), as in Elastic's official multi-node example. Every node publishes its HTTP port, so the Python client lists all three in `ES_HOSTS` and fails over when one goes down.

## First start

Run from the repo root:

```powershell
copy .env.example .env          # set ELASTIC_PASSWORD and KIBANA_PASSWORD (letters and digits only)
docker compose --env-file .env -f cluster/docker-compose.yml up -d --wait
python -m venv .venv; .venv\Scripts\activate; pip install -e .[dev]
python cluster/health.py --wait # prints health, nodes, user indices and shards
```

The first start takes 3–5 minutes: the images are about 2.3 GB each, and certificates are created on the first run. Kibana runs at http://localhost:5601. Log in as `elastic` with `ELASTIC_PASSWORD`.

## Everyday commands

```powershell
docker compose --env-file .env -f cluster/docker-compose.yml up -d es01 es02 es03   # without Kibana (saves ~1 GB RAM)
docker compose --env-file .env -f cluster/docker-compose.yml stop                    # stop, keep data
docker compose --env-file .env -f cluster/docker-compose.yml down                    # remove containers, keep data volumes
docker compose --env-file .env -f cluster/docker-compose.yml down -v                 # wipe everything (data + Kibana state)
```

To check the cluster with curl:

```powershell
curl.exe --cacert cluster/certs/ca/ca.crt -u elastic:$env:ELASTIC_PASSWORD https://localhost:9200/_cat/nodes?v
```

## Memory

Each node gets `ES_HEAP` of heap inside a `MEM_LIMIT` container. Heap stays at or under 50%, and the rest is OS page cache for Lucene and HNSW.

| Laptop RAM | `ES_HEAP` | `MEM_LIMIT` | Total for 3 nodes + Kibana |
|---|---|---|---|
| 16 GB | `1g` | 2 GiB | about 7 GB |
| 32 GB | `2g` | 4 GiB | about 13 GB |

Docker Desktop must give its VM at least that much memory (Settings → Resources). **Record `ES_HEAP` with every experiment result.**

## Windows notes

- `vm.max_map_count` must be at least 262144 in the Docker VM. Check it with `docker run --rm --entrypoint sysctl docker.elastic.co/elasticsearch/elasticsearch:9.5.7 vm.max_map_count`. If it's lower, run `wsl -d docker-desktop -u root sysctl -w vm.max_map_count=262144`. That setting resets when Docker restarts.
- **Disk:** Elasticsearch sees the Docker VM's virtual disk, not your `C:` drive. `disk.used_percent` can read 7% while `C:` is nearly full, so the disk watermarks won't protect you. Check free space on `C:` yourself before large loads. A full 3.2M load with 1 replica plus the raw snapshot needs roughly 20–25 GB free.

## Troubleshooting

- **`setup` exits with "Set ELASTIC_PASSWORD"**: `.env` is missing, or you didn't pass `--env-file .env`.
- **A node keeps restarting with exit 137**: it ran out of memory. Lower `ES_HEAP`/`MEM_LIMIT`, or give Docker more memory.
- **Status stays yellow right after the first start**: Kibana creates its system indices over the first minute or two. Run `python cluster/health.py --wait`.
- **Start over completely**: run `down -v`, then delete `cluster/certs/`.
