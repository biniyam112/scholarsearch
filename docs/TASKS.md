# ScholarSearch: Task Plan and Split

Each task has a matching GitHub issue: **Tn = issue #n**. The phases follow step 1–6 of the proposal and appear as milestones. The design behind every task is in [DESIGN.md](DESIGN.md).

## How the work is split

The split follows the system's two paths. Each person owns whole folders, so you rarely edit the same files.

| | **Biniyam: cluster, storage and write path** | **Bereket: data, read path and evaluation** |
|---|---|---|
| Owns | the cluster, index templates and aliases, ingestion, aggregations and autocomplete, Kibana, load generator, scalability and availability experiments | dataset profiling and subsets, synonyms, the shared Python contract, keyword/MLT/vector/hybrid queries, embeddings, Streamlit app, PostgreSQL baseline, quality evaluation |
| Folders | `cluster/`, `es/templates/`, `es/setup.py`, `scholarsearch/ingest/`, `scholarsearch/search/facets.py`, `scholarsearch/search/autocomplete.py`, `kibana/`, `bench/` | `es/synonyms/`, `scholarsearch/config.py`, `scholarsearch/models.py`, `scholarsearch/search/{filters,keyword,vector,hybrid,related}.py`, `scholarsearch/embed/`, `app/`, `baseline_pg/`, `eval/` |
| Report sections | Cluster and index design, ingestion, scalability, availability | Data and analysis, vector/hybrid search, search-quality evaluation, PostgreSQL baseline, app |

**Joint tasks:** T01 (freeze the schema), T20 (relevance judging, 15 queries each plus 5 shared), T25 (report and demo).

The workload is balanced by effort, not by task count. Biniyam has fewer tasks, but ingestion and the two experiment suites are the longest-running ones.

## The three contracts that keep you unblocked

1. **The document schema** (DESIGN.md §3). Frozen at T01. Ingestion (Biniyam) writes it, and every query (Bereket) reads it. Changing it needs both approvals.
2. **The Python search contract** (T06, `scholarsearch/models.py`):
   ```python
   @dataclass
   class Filters:
       groups: list[str] = field(default_factory=list)
       categories: list[str] = field(default_factory=list)
       year_from: int | None = None
       year_to: int | None = None
       authors: list[str] = field(default_factory=list)
       only_embedded: bool = False      # restricts to the ~300k vector subset

   @dataclass
   class Hit:
       arxiv_id: str; score: float; title: str; authors: list[str]
       year: int; primary_category: str; snippet: str | None

   @dataclass
   class SearchResponse:
       hits: list[Hit]; total: int; took_ms: float
       facets: dict[str, list[tuple[str, int]]] | None = None

   def search(es, q: str, mode: Literal["keyword", "vector", "hybrid"],
              filters: Filters, size: int = 10) -> SearchResponse: ...
   ```
   The app, the evaluation and the load generator call only this. Each person builds behind it on their own.
3. **The results format.** Every experiment writes CSV files to `results/<experiment>/` with the environment recorded (ES version, heap, dataset, settings). T16 defines the columns.

## Who works on what, phase by phase

| Phase | Biniyam | Bereket | Sync point at the end |
|---|---|---|---|
| 1 Foundations | T02 cluster, T04 templates/aliases | T03 data profile and subsets, T05 synonyms, T06 package contract | T01 freeze. `es/setup.py` builds the index on both laptops |
| 2 Ingestion and keyword | T07 ingestion (**10k sample early**), T09 facets, T10 autocomplete | T08 keyword search, T11 more-like-this | Full 3.2M load. Keyword search with facets works |
| 3 Vectors and hybrid | T13 papers-v2 and alias swap, T16 load generator | T12 embeddings, T14 kNN, T15 hybrid RRF | All three modes behind `search()` |
| 4 Interface and baseline | T18 Kibana, start T22 (S1 runs) | T17 Streamlit app, T19 PostgreSQL | Demo runs end to end |
| 5 Experiments | T22 scalability, T23 availability, T20 judging | T21 quality evaluation, T20 judging, (T24 stretch) | All `results/` committed |
| 6 Report | T25 | T25 | Rehearsed demo |

Long, unattended jobs can overlap: embeddings (T12) can run overnight while ingestion work (T07) goes on.

```mermaid
graph LR
  T01 --> T02 & T04 & T05 & T06
  T03 --> T07 & T12
  T04 --> T07
  T06 --> T07 & T08 & T09
  T07 --> T08 & T09 & T10 & T11 & T13 & T19 & T22
  T12 --> T13 --> T14 --> T15
  T08 --> T15 & T16
  T09 --> T16
  T13 --> T18
  T16 --> T19 & T22 & T23
  T08 & T09 & T10 & T11 & T15 --> T17
  T08 & T14 & T15 --> T20 --> T21
  T21 & T22 & T23 --> T25
```

## Workflow

- `main` is protected. Work on `biniyam/<task-id>-short-name` or `bereket/<task-id>-short-name` branches, open a PR that says `Closes #n`, and the other person reviews it. Keep reviews quick (same day) and PRs small.
- `CODEOWNERS` requests review automatically. Changes to `docs/DESIGN.md` §3, `scholarsearch/models.py` or `es/templates/` always need both of you.
- Never commit data, embeddings, `.env` or certificates. `data/`, `results/raw/` and `cluster/certs/` are gitignored.
- When a measured number replaces an estimate in DESIGN.md (shard size, recall, `num_candidates`), update DESIGN.md in the same PR.

## Task overview


### Phase 1 - Foundations (cluster, schema, data)

| ID | Task | Owner | Depends on |
|---|---|---|---|
| T01 (#1) | Review and freeze the document schema (DESIGN.md v1) | **Both** | - |
| T02 (#2) | Three-node Elasticsearch cluster + Kibana (Docker Compose) | **Biniyam** | T01 |
| T03 (#3) | Download dataset, profile fields, build subset ID lists | **Bereket** | - |
| T04 (#4) | Index templates, analyzers, synonym set bootstrap and aliases | **Biniyam** | T01 |
| T05 (#5) | Computer-science synonym set + analyzer tests | **Bereket** | T01 |
| T06 (#6) | Shared Python package: config, models and search contract | **Bereket** | T01 |

### Phase 2 - Ingestion & keyword search

| ID | Task | Owner | Depends on |
|---|---|---|---|
| T07 (#7) | Ingestion pipeline: stream -> clean -> bulk | **Biniyam** | T03, T04, T06 |
| T08 (#8) | Keyword search: BM25 query, fuzziness, filters, highlighting | **Bereket** | T06, T07 |
| T09 (#9) | Facet counts and trend aggregations | **Biniyam** | T06, T07 |
| T10 (#10) | Autocomplete (search-as-you-type) | **Biniyam** | T07 |
| T11 (#11) | Related papers with more_like_this | **Bereket** | T07 |

### Phase 3 - Embeddings, vector & hybrid search

| ID | Task | Owner | Depends on |
|---|---|---|---|
| T12 (#12) | Generate MiniLM embeddings for the ~300k CS subset | **Bereket** | T03 |
| T13 (#13) | Build papers-v2 with embeddings and swap the alias | **Biniyam** | T07, T12 |
| T14 (#14) | Vector kNN search + num_candidates tuning | **Bereket** | T06, T12, T13 |
| T15 (#15) | Hybrid search with client-side RRF | **Bereket** | T08, T14 |
| T16 (#16) | Load generator and benchmark harness | **Biniyam** | T08, T09 |

### Phase 4 - Interface, dashboards & baseline

| ID | Task | Owner | Depends on |
|---|---|---|---|
| T17 (#17) | Streamlit web app | **Bereket** | T08, T09, T10, T11, T15 |
| T18 (#18) | Kibana dashboards: publication trends | **Biniyam** | T13 |
| T19 (#19) | PostgreSQL full-text baseline | **Bereket** | T07, T16 |

### Phase 5 - Experiments

| ID | Task | Owner | Depends on |
|---|---|---|---|
| T20 (#20) | Test query set and relevance judgments (pooling) | **Both** | T08, T14, T15 |
| T21 (#21) | Search-quality evaluation: P@10 and nDCG@10 | **Bereket** | T20 |
| T22 (#22) | Scalability experiments (data size, shards, nodes) | **Biniyam** | T07, T16 |
| T23 (#23) | Availability and failover experiments | **Biniyam** | T16 |
| T24 (#24) | (Stretch) Vector index options: hnsw vs int8_hnsw vs bbq_hnsw | **Bereket** | T14 |

### Phase 6 - Report & demo

| ID | Task | Owner | Depends on |
|---|---|---|---|
| T25 (#25) | Final report, demo and presentation | **Both** | T21, T22, T23 |

## Task details

### T01 - Review and freeze the document schema (DESIGN.md v1)

**Owner:** Both · **Area:** `design` · **Depends on:** - · **Issue:** #1

- Both read docs/DESIGN.md end to end and leave PR comments
- Resolve open points (primary category assumption, legacy archive -> group table come from T03 if ready)
- Tag the merged commit `schema-v1`

**Done when:** DESIGN.md §3-§4 approved by both; changes after this need both approvals.

### T02 - Three-node Elasticsearch cluster + Kibana (Docker Compose)

**Owner:** Biniyam · **Area:** `cluster` · **Depends on:** T01 · **Issue:** #2

- `cluster/docker-compose.yml` from Elastic's official 9.5.7 multi-node example (security on, cert setup container)
- `.env.example` with STACK_VERSION, passwords, ES_PORT=127.0.0.1:9200, heap/mem limits (DESIGN §6.1)
- `cluster/README.md`: start/stop, Windows `vm.max_map_count` step, how to get the CA cert for the Python client
- `cluster/health.py` (or curl script) printing `_cluster/health`, `_cat/nodes`, `_cat/shards`

**Done when:** Both laptops reach green with 3 nodes and log in to Kibana at http://localhost:5601.

### T03 - Download dataset, profile fields, build subset ID lists

**Owner:** Bereket · **Area:** `data` · **Depends on:** - · **Issue:** #3

- Download the arXiv snapshot; record snapshot date, line count, file size in `docs/data-profile.md`
- Profile: null rate of doi/journal-ref/comments/license; authors per paper (max, p99); categories per paper; abstract length in MiniLM word pieces (% over 256)
- Verify `categories[0]` is the primary category on a sample (spot-check arxiv.org)
- Produce the full archive -> group table incl. legacy archives (cmp-lg, alg-geom, chao-dyn, ...) as `scholarsearch/taxonomy.py`
- Deterministic hash subsets: 250k, 1M (nested) and the ~300k primary-cs.* embedding subset; write ID lists to `data/subsets/` (gitignored) + the script that makes them

**Done when:** data-profile.md merged; subset script reproduces identical ID lists on both laptops.

### T04 - Index templates, analyzers, synonym set bootstrap and aliases

**Owner:** Biniyam · **Area:** `index` · **Depends on:** T01 · **Issue:** #4

- `es/templates/scholar-settings.json`, `scholar-mappings.json` (DESIGN §3.3, §4.1)
- Index templates `papers` (3p/1r) and `bench` (per-run shard settings) composed from them
- `es/setup.py`: PUT synonym set (from es/synonyms, T05) -> component templates -> index templates -> create `papers-v1` + alias `papers` (idempotent)
- `es/setup.py --reset` to drop and recreate; alias swap helper `swap_alias(new_index)`

**Done when:** `python es/setup.py` on an empty cluster yields `papers` alias -> `papers-v1` with the frozen mapping; `GET papers/_mapping` matches DESIGN.

### T05 - Computer-science synonym set + analyzer tests

**Owner:** Bereket · **Area:** `index` · **Depends on:** T01 · **Issue:** #5

- `es/synonyms/cs-synonyms.txt`: 50-100 Solr-format rules, lower-case, unstemmed, no stop words (llm, large language model; cnn, convolutional neural network; rl, reinforcement learning; ...)
- `tests/test_analyzers.py`: uses `_analyze` against the live index to assert e.g. `LLM hallucination` and `large language models` share tokens, possessives/stemming behave, `Schrödinger` == `schrodinger` on `name`
- Document how to add a synonym without reindexing (Synonyms API update)

**Done when:** Analyzer tests pass against a cluster built by T04.

### T06 - Shared Python package: config, models and search contract

**Owner:** Bereket · **Area:** `contract` · **Depends on:** T01 · **Issue:** #6

- `pyproject.toml` / `requirements.txt` (elasticsearch 9.x client, sentence-transformers, streamlit, pandas, pyarrow, pytest)
- `scholarsearch/config.py`: settings from `.env`; `get_client()` with **all three node URLs**, CA cert, retries (DESIGN §8.3)
- `scholarsearch/models.py`: `Filters`, `Hit`, `SearchResponse` dataclasses
- `scholarsearch/search/filters.py`: `build_filters(Filters) -> list[dict]` (DESIGN §7)
- `scholarsearch/search/__init__.py`: `search(es, q, mode, filters, size)` dispatching to keyword/vector/hybrid (stubs until T08/T14/T15)

**Done when:** Both can `pip install -e .` and import the contract; any later change to models.py needs both approvals.

### T07 - Ingestion pipeline: stream -> clean -> bulk

**Owner:** Biniyam · **Area:** `ingest` · **Depends on:** T03, T04, T06 · **Issue:** #7

- `scholarsearch/ingest/clean.py`: pure functions implementing DESIGN §2 quirks + §3.2 derivations, with unit tests
- `scholarsearch/ingest/load.py`: streaming reader, `--subset {250k,1m,full}`, `--index`, `--embeddings parquet`, streaming/parallel bulk with retries/backoff
- Applies bulk-load settings and restores them (DESIGN §5.4); `--prod-settings` flag for benchmark runs
- **Early milestone:** load a 10k sample into `papers-v1` within the first days of Phase 2 so T08/T09 can develop against real data
- Writes a run record (docs/s, duration, failures, store size) to `results/ingest/*.json`

**Done when:** Full 3.2M load completes with 0 failed docs; run record committed.

### T08 - Keyword search: BM25 query, fuzziness, filters, highlighting

**Owner:** Bereket · **Area:** `search` · **Depends on:** T06, T07 · **Issue:** #8

- `scholarsearch/search/keyword.py` implementing DESIGN §7.1 behind the `search()` contract
- Tune boosts on ~5 dev queries that are NOT in the evaluation set; note final values in DESIGN
- Tests: typo query still finds the paper, synonym query matches, filters narrow results

**Done when:** `search(es, q, 'keyword', filters)` returns hits with highlights on the full index.

### T09 - Facet counts and trend aggregations

**Owner:** Biniyam · **Area:** `search` · **Depends on:** T06, T07 · **Issue:** #9

- `scholarsearch/search/facets.py`: aggs for groups, primary_category, authors.keyword, year histogram (DESIGN §7.4), attached to keyword/hybrid requests
- `trends(es, filters, by='groups')`: date_histogram + terms sub-agg
- Parse results into `SearchResponse.facets`

**Done when:** Facet counts returned with search results; trends function returns per-year series.

### T10 - Autocomplete (search-as-you-type)

**Owner:** Biniyam · **Area:** `search` · **Depends on:** T07 · **Issue:** #10

- `scholarsearch/search/autocomplete.py`: bool_prefix multi_match on `title_suggest` + shingle subfields (DESIGN §7.5)
- Measure p50 latency for 1-3 character prefixes on the full index

**Done when:** `suggest(es, 'atten')` returns 5 titles in well under 100 ms.

### T11 - Related papers with more_like_this

**Owner:** Bereket · **Area:** `search` · **Depends on:** T07 · **Issue:** #11

- `scholarsearch/search/related.py`: MLT by `_id` on title+abstract (DESIGN §7.6), excluding the source paper
- Optional: semantic related papers via kNN on the paper's own vector (after T13)

**Done when:** `related(es, arxiv_id)` returns 10 sensible papers for a few spot-checked IDs.

### T12 - Generate MiniLM embeddings for the ~300k CS subset

**Owner:** Bereket · **Area:** `vectors` · **Depends on:** T03 · **Issue:** #12

- `scholarsearch/embed/embed.py`: batch-encode `title + '. ' + abstract`, `normalize_embeddings=True`, resumable in chunks
- Output `data/embeddings/cs300k-minilm.parquet` (arxiv_id, float32[384]) + model name/version metadata
- Record throughput (papers/s) and hardware; fall back to Colab GPU if CPU estimate > ~3 h
- `scholarsearch/embed/query.py`: cached model + `embed_query(text)` used by vector/hybrid search and the app

**Done when:** Parquet with ~300k unit-length vectors; checksum + count noted in data-profile.md.

### T13 - Build papers-v2 with embeddings and swap the alias

**Owner:** Biniyam · **Area:** `index` · **Depends on:** T07, T12 · **Issue:** #13

- Run ingestion with `--embeddings` into `papers-v2` (sets `has_embedding`)
- Atomic alias swap `papers: v1 -> v2`; demonstrate search keeps working during the swap
- Record store size difference v1 vs v2 (cost of vectors) and vector-field memory estimate vs DESIGN §3.4

**Done when:** `papers` -> `papers-v2`; `GET papers/_count?q=has_embedding:true` ≈ 300k.

### T14 - Vector kNN search + num_candidates tuning

**Owner:** Bereket · **Area:** `vectors` · **Depends on:** T06, T12, T13 · **Issue:** #14

- `scholarsearch/search/vector.py` implementing DESIGN §7.2 with the shared filters inside `knn.filter`
- Exact ground truth via `script_score` + `dotProduct` on a sample of queries
- Recall@10 and latency for num_candidates in {50,100,200,500}; pick the default; write `results/knn_tuning.csv`

**Done when:** Vector mode wired into `search()`; tuning table committed and value recorded in DESIGN.

### T15 - Hybrid search with client-side RRF

**Owner:** Bereket · **Area:** `search` · **Depends on:** T08, T14 · **Issue:** #15

- `scholarsearch/search/hybrid.py`: one `_msearch` (keyword + knn, rank window 50) -> RRF k=60 -> top 10 (DESIGN §7.3)
- Unit test RRF on hand-made ranked lists
- Optional 4th mode: single-request `query` + `knn` linear score sum (Basic-licensed)

**Done when:** `search(es, q, 'hybrid', filters)` works; RRF tests pass.

### T16 - Load generator and benchmark harness

**Owner:** Biniyam · **Area:** `bench` · **Depends on:** T08, T09 · **Issue:** #16

- `bench/loadgen.py`: N concurrent clients, warm-up, fixed duration, query mix (keyword / filtered / aggregation), `request_cache=false`, optional indexing trickle
- Per-request log (timestamp, latency, ok/error) to CSV; summary p50/p95/throughput
- `bench/health_poll.py`: 1 s `_cluster/health` poller writing a timeline CSV
- Results schema shared by T22/T23 (+ T19 for PostgreSQL)

**Done when:** One command produces a CSV + summary for a given index and concurrency.

### T17 - Streamlit web app

**Owner:** Bereket · **Area:** `app` · **Depends on:** T08, T09, T10, T11, T15 · **Issue:** #17

- `app/streamlit_app.py`: search box with autocomplete, mode switch (keyword / vector / hybrid), facet sidebar (groups, category, year range, author), result list with highlights, 'related papers' button, trend chart
- Uses only the `scholarsearch.search` contract - no raw queries in the UI
- README section: how to run

**Done when:** Demo script (5 queries) runs end to end in the app.

### T18 - Kibana dashboards: publication trends

**Owner:** Biniyam · **Area:** `analytics` · **Depends on:** T13 · **Issue:** #18

- Data view on alias `papers` (time field `published`)
- Dashboards: papers per year by group, top categories over time, top authors in a field, share of papers with DOI
- Export saved objects to `kibana/dashboards.ndjson` + import instructions

**Done when:** Importing the ndjson on a fresh cluster recreates the dashboards.

### T19 - PostgreSQL full-text baseline

**Owner:** Bereket · **Area:** `baseline` · **Depends on:** T07, T16 · **Issue:** #19

- `baseline_pg/docker-compose.yml` + `schema.sql` (DESIGN §8.4: generated tsvector, GIN, btree)
- `baseline_pg/load.py` reusing `ingest/clean.py` (same cleaned records) at 250k / 1M / 3.2M
- Query runner with the same query list as the loadgen keyword mix; p50/p95 + facet GROUP BY timing

**Done when:** Latency CSVs for Postgres at three sizes in `results/postgres/`.

### T20 - Test query set and relevance judgments (pooling)

**Owner:** Both · **Area:** `eval` · **Depends on:** T08, T14, T15 · **Issue:** #20

- `eval/queries.yaml`: 30 queries (10 exact-term, 10 paraphrase, 10 mixed) with a one-line information need each
- `eval/pool.py`: top-10 union per query from the 3 modes, shuffled, mode hidden -> judging sheet
- Split: Biniyam judges q01-q15, Bereket q16-q30, both judge q01-q05 (agreement)
- `eval/qrels.txt` in TREC format (0/1/2)

**Done when:** qrels cover every pooled doc for all 30 queries.

### T21 - Search-quality evaluation: P@10 and nDCG@10

**Owner:** Bereket · **Area:** `eval` · **Depends on:** T20 · **Issue:** #21

- `eval/run_eval.py`: produce TREC runs per mode, compute P@10 / nDCG@10 (ranx), paired significance test
- Agreement on the 5 doubly-judged queries
- Per-query-type breakdown (exact vs paraphrase vs mixed) - the core argument for hybrid search

**Done when:** `results/quality.csv` + a chart, ready for the report.

### T22 - Scalability experiments (data size, shards, nodes)

**Owner:** Biniyam · **Area:** `bench` · **Depends on:** T07, T16 · **Issue:** #22

- Run sets S1/S2/S3 from DESIGN §8.2 using `bench-*` indices
- Collect indexing docs/s, query p50/p95, throughput, store size; record env (version, heap, bulk size, workers, concurrency)
- Plots + short interpretation (incl. single-host limitation)

**Done when:** `results/scalability/*.csv` + plots committed.

### T23 - Availability and failover experiments

**Owner:** Biniyam · **Area:** `bench` · **Depends on:** T16 · **Issue:** #23

- Runs A1-A4 from DESIGN §8.3 (kill non-master, kill master, delayed_timeout 0s, two nodes down)
- Timeline plots: health colour, failed requests, latency around the failure; time to yellow / back to green
- Short write-up of what clients see vs what the cluster reports

**Done when:** `results/availability/*` + plots committed.

### T24 - (Stretch) Vector index options: hnsw vs int8_hnsw vs bbq_hnsw

**Owner:** Bereket · **Area:** `vectors` · **Depends on:** T14 · **Issue:** #24

- Three small indices with the CS subset only, same vectors, different `index_options.type`
- Recall@10 vs exact, p50 latency, store size

**Done when:** Table for the report; skip if Phase 5 runs late.

### T25 - Final report, demo and presentation

**Owner:** Both · **Area:** `report` · **Depends on:** T21, T22, T23 · **Issue:** #25

- Report sections: each owner writes the design + results of their tasks; Biniyam: cluster, index design, ingestion, scalability, availability; Bereket: data, analysis, vector/hybrid, quality eval, PostgreSQL baseline, app
- Shared: intro, conclusions, limitations; each reviews the other's sections
- Demo script + slides; rehearse once on a fresh `docker compose up`

**Done when:** Report PDF + slides in `report/`; demo rehearsed.
