# baseline_pg/
Owner: **Bereket**. PostgreSQL full-text baseline (T19). See docs/DESIGN.md §8.4.

A keyword-only baseline to compare against Elasticsearch: the **same cleaned
records** (`scholarsearch.ingest.clean`), a generated weighted `tsvector`, and
the **same query mix** the load generator uses. Keyword search is
`websearch_to_tsquery` + `ts_rank_cd`; the category facet is
`GROUP BY unnest(categories)`. Out of scope (DESIGN §8.4): pgvector and quality
judgments.

## Files
| File | What |
| --- | --- |
| `docker-compose.yml` | Postgres 16 on host port **5433**, bulk-load tuned |
| `schema.sql` | `papers` table + generated `tsv` + GIN(`tsv`), GIN(`categories`), btree(`year`) |
| `load.py` | clean → bulk `COPY` at 250k / 1M / 3.2M (drops & rebuilds indexes) |
| `bench.py` | runs `queries.txt`, writes p50/p95 CSVs to `results/postgres/` |
| `queries.txt` | shared keyword query mix (also used by the T16 loadgen) |

## Run it

```bash
pip install -e ".[baseline]"          # psycopg
docker compose -f baseline_pg/docker-compose.yml up -d
```

Load one size (needs `data/raw/arxiv-metadata-oai-snapshot.json` and, for
250k/1M, the T03 subset lists in `data/subsets/`):

```bash
python -m baseline_pg.load --size 250k     # or 1m, or 3.2m (whole corpus)
```

Benchmark and write the latency CSV:

```bash
python -m baseline_pg.bench --size 250k     # -> results/postgres/latency-250k.csv
```

Repeat for `1m` and `3.2m` to get the three-size comparison. Tear down with
`docker compose -f baseline_pg/docker-compose.yml down -v`.

## Tests
`tests/test_baseline_pg.py` covers the pure logic (clean→row mapping, schema
index extraction, query-file parsing, percentile math) with **no database** — the
live load/bench is exercised by the run above.
