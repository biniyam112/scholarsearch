# ScholarSearch

A search engine for arXiv papers that combines keyword and semantic search, running on a three-node Elasticsearch cluster.
Course project for NoSQL Database Systems (CISC-5640-L01), by Bereket Tilahun and Biniyam Zergaw.

- **Keyword search:** BM25 with custom English analyzers, search-time CS synonyms (LLM ↔ large language model) and typo tolerance.
- **Vector search:** all-MiniLM-L6-v2 embeddings (384 dimensions) in an `int8_hnsw` `dense_vector` field, covering about 300k CS papers.
- **Hybrid search:** keyword and kNN results merged with Reciprocal Rank Fusion. The fusion runs in Python because the built-in RRF needs a paid license.
- **Also:** facets, autocomplete, related papers (more-like-this) and Kibana trend dashboards.
- **Experiments:** search quality (P@10, nDCG@10), scalability (250k → 3.2M documents, 1–6 shards, 1–3 nodes), availability (node failure during load) and a PostgreSQL full-text baseline.

## Documents

| Doc | What it holds |
|---|---|
| [docs/DESIGN.md](docs/DESIGN.md) | Database design: document model, mapping, analyzers, sharding, cluster, query and experiment design, with sources |
| [docs/TASKS.md](docs/TASKS.md) | Task split between Biniyam and Bereket, folder ownership, contracts, phase plan. Task Tn = issue #n |
| [Issues](../../issues) and [Milestones](../../milestones) | Live tracking. One milestone per phase |

## Repository layout

```
cluster/        Docker Compose: 3 ES nodes + Kibana              (Biniyam)
es/             index templates, analyzers, aliases, synonyms     (Biniyam / Bereket)
scholarsearch/  Python package: config, ingest, embed, search     (shared, see TASKS.md)
app/            Streamlit UI                                      (Bereket)
kibana/         dashboard exports                                 (Biniyam)
bench/          load generator, scalability + availability runs   (Biniyam)
baseline_pg/    PostgreSQL full-text baseline                     (Bereket)
eval/           queries, judgments, quality metrics               (Bereket + joint)
results/        experiment CSVs and plots
report/         final report and slides
data/           dataset, subsets, embeddings (gitignored)
```

## Quick start

The cluster setup (T02), ingestion (T07) and app (T17) add their commands here as they land.

```powershell
copy .env.example .env      # then set passwords
docker compose -f cluster/docker-compose.yml up -d
python es/setup.py          # synonyms -> templates -> papers-v1 + alias
python -m scholarsearch.ingest.load --subset 250k
streamlit run app/streamlit_app.py
```

## Data

arXiv metadata snapshot by Cornell University (CC0 1.0). Download it to `data/raw/arxiv-metadata-oai-snapshot.json`. It is not committed.
