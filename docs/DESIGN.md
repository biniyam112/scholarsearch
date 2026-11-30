# ScholarSearch: Database Design

This document holds the database design decisions for ScholarSearch. It covers the document model, mapping, analyzers, index layout, cluster topology, ingestion, query design and the experiment design. Each decision gives its reason. Where we turned down a reasonable alternative, the document says why.

**Status:** v1 draft. Task T01 freezes it. After the freeze, any change to §3 (the document schema) needs both teammates to approve the pull request, because ingestion and every search mode depend on it.

**Target version:** Elasticsearch **9.5.x** (9.5.7 was current on 2026-11-23), Basic (free) license. Pin the exact version in `.env` (`STACK_VERSION`), so both laptops and the report use the same one.

---

## 1. Design principles

1. **Model for the queries, not for the source file.** Elasticsearch has no joins. Each paper is one self-contained document holding everything a search, filter, facet or result row needs.
2. **Be explicit about anything that changes between versions.** Elasticsearch defaults have changed across minor releases (vector quantization, for example). We set those options explicitly, so experiment results don't depend on which 9.x patch a laptop runs.
3. **Basic license only.** Built-in RRF, the linear retriever, ELSER and `bbq_disk` need a paid license. We avoid them on purpose, and the report says so.
4. **Store data only when we need it.** Fields we never search, filter, aggregate or display are dropped (`submitter`, `report-no`, `authors_parsed` as a structure). Display-only fields are stored but not indexed.
5. **Everything can be rebuilt.** The raw snapshot and the embedding file are the sources of truth. Any index can be dropped and rebuilt with one command, which the scalability experiments rely on.

---

## 2. Source data: arXiv metadata snapshot

- File: `arxiv-metadata-oai-snapshot.json` (Cornell University, CC0). It is JSON Lines: one JSON object per line, about 3.2M records. T03 records the exact snapshot date, record count and file size.
- Raw fields: `id`, `submitter`, `authors` (free-text string), `title`, `comments`, `journal-ref`, `doi`, `report-no`, `categories` (space-separated string), `license`, `abstract`, `versions` (list of `{version, created}`), `update_date` (`YYYY-MM-DD`), `authors_parsed` (list of `[last, first, suffix]`).
- Known quirks that ingestion must handle:
  - Old-style IDs contain a slash (`math/0406594`). New-style IDs are `YYMM.NNNNN`. Both are valid `_id`s, but the slash must be URL-encoded in GET/DELETE by ID. The Python client does this for us.
  - `title` and `abstract` contain hard line breaks, runs of spaces and LaTeX (`$\alpha$`). Collapse the whitespace and keep the LaTeX as is.
  - `versions[].created` uses RFC 2822 dates (`Mon, 2 Apr 2007 19:18:42 GMT`). Parse it to ISO-8601.
  - `doi`, `journal-ref`, `comments`, `report-no` and `license` are often `null`.
  - The first entry in `categories` is assumed to be the primary category. T03 checks this against a sample.

---

## 3. Document model (the schema contract)

### 3.1 One index, one document per paper, natural `_id`

| Decision | Choice | Why |
|---|---|---|
| Granularity | One document per paper | Search results are papers. Authors and categories are only ever read through a paper. |
| `_id` | arXiv ID (for example `2310.06825`) | Re-running ingestion becomes an idempotent upsert with no duplicates. Relevance judgments (qrels) and "more like this" can refer to papers by a stable ID. **Trade-off:** Elastic's indexing-speed guide notes that auto-generated IDs skip a per-document existence check and index faster. The scalability experiment states this cost instead of hiding it. |
| Authors | Embedded array of strings `["Geoffrey Hinton", ...]`, **not** `nested` | We only filter and facet on single author names. We never need to match "first name X **and** last name Y of the same author". A `nested` mapping would index every author as a hidden Lucene document. At about 4 authors per paper that is roughly 3–4× more Lucene documents, and every author query would need `nested` query and aggregation syntax. A flat keyword array is cheaper and fits the access pattern. |
| Categories | Embedded keyword arrays, plus derived `archives` and `groups` | This denormalizes the arXiv taxonomy into each document, so faceting by broad field (Physics, CS…) is a plain `terms` aggregation with no lookup. The code-to-name table (`cs.CL` → "Computation and Language") stays in the app as a static dict, because it is display-only and never changes per paper. |
| Embeddings | Same index, optional `embedding` field, on about 300k CS papers | kNN only looks at documents that have a vector, so papers without one cost nothing in the HNSW graph. Keeping one index lets a single filter (`has_embedding: true`) give every search mode the same corpus during evaluation. We turned down a separate `papers-vectors` index, because hybrid search would then have to join two indices by ID in the application. |
| Versions | Only `published` (v1 date), `updated` and `version_count` | Nothing queries the full version history. |

### 3.2 Fields

| Field | ES type | Source / derivation | Used for |
|---|---|---|---|
| `arxiv_id` | `keyword` | `id` (also the `_id`) | display, `ids` lookups |
| `title` | `text` (`en_index` / `en_search`) + `title.exact` (`standard`) | whitespace-normalized `title` | BM25 (boost ×3); `.exact` boosts exact, unstemmed matches (model names) |
| `title_suggest` | `search_as_you_type` (max_shingle_size 3) | copy of `title`, written by ingestion | autocomplete |
| `abstract` | `text` (`en_index` / `en_search`) | whitespace-normalized `abstract` | BM25, highlighting, more-like-this |
| `authors` | `text` (`name` analyzer) + `authors.keyword` (`keyword`, `ignore_above: 256`) | `authors_parsed` → `"First Last"` (suffix appended when present) | name search; exact author filter and facet |
| `categories` | `keyword` | `categories.split()` | filter, facet |
| `primary_category` | `keyword` | `categories[0]` | facet, display |
| `archives` | `keyword` | category prefix (`cs.CL` → `cs`, `hep-th` → `hep-th`) | facet |
| `groups` | `keyword` | archive → arXiv group (`cs`, `math`, `physics`, `stat`, `q-bio`, `q-fin`, `eess`, `econ`); legacy archives mapped by T03 | top-level field facet, trends |
| `published` | `date` | `versions[0].created` (RFC 2822 → ISO) | date filter, `date_histogram` trends |
| `updated` | `date` | `update_date` | display, sort |
| `year` | `short` | year of `published` | cheap `terms`/`range` year facet |
| `version_count` | `short` | `len(versions)` | display |
| `doi` | `keyword` | lower-cased `doi`, missing when null | exact lookup, `exists` filter ("published with DOI") |
| `journal_ref` | `text` | `journal-ref` | light searching, display |
| `comments` | `text`, `index: false` | `comments` | display only (no inverted index) |
| `license` | `keyword` | `license` | facet/filter |
| `has_embedding` | `boolean` | set when a vector is attached | limits keyword search to the vector subset, which makes evaluation fair |
| `embedding` | `dense_vector` (384, `dot_product`, `int8_hnsw`) | all-MiniLM-L6-v2 on `title + ". " + abstract`, L2-normalized | kNN search |

Missing values are **left out of the document**, never stored as `null` or `""`. This keeps `exists` queries meaningful and is the "flexible schema" point the proposal makes.

### 3.3 Mapping (component template `scholar-schema`)

```json
{
  "template": {
    "mappings": {
      "dynamic": "strict",
      "properties": {
        "arxiv_id":         { "type": "keyword" },
        "title": {
          "type": "text", "analyzer": "en_index", "search_analyzer": "en_search",
          "fields": { "exact": { "type": "text", "analyzer": "standard" } }
        },
        "title_suggest":    { "type": "search_as_you_type", "max_shingle_size": 3 },
        "abstract":         { "type": "text", "analyzer": "en_index", "search_analyzer": "en_search" },
        "authors": {
          "type": "text", "analyzer": "name",
          "fields": { "keyword": { "type": "keyword", "ignore_above": 256 } }
        },
        "categories":       { "type": "keyword" },
        "primary_category": { "type": "keyword" },
        "archives":         { "type": "keyword" },
        "groups":           { "type": "keyword" },
        "published":        { "type": "date" },
        "updated":          { "type": "date" },
        "year":             { "type": "short" },
        "version_count":    { "type": "short" },
        "doi":              { "type": "keyword" },
        "journal_ref":      { "type": "text" },
        "comments":         { "type": "text", "index": false },
        "license":          { "type": "keyword" },
        "has_embedding":    { "type": "boolean" },
        "embedding": {
          "type": "dense_vector", "dims": 384, "index": true, "similarity": "dot_product",
          "index_options": { "type": "int8_hnsw", "m": 16, "ef_construction": 100 }
        }
      }
    }
  }
}
```

Notes on the mapping:

- **`dynamic: strict`.** If a document carries a field that isn't in the mapping, Elasticsearch rejects it instead of silently adding the field. This catches cleaning bugs during ingestion early and prevents mapping explosion.
- **`title_suggest` is a separate field, not a multi-field.** The official examples always declare `search_as_you_type` at the top level, so we follow that. It costs one extra copy of the title in `_source`, roughly 100 bytes per document, which is acceptable.
- **`authors.keyword` keeps the raw spelling** (no normalizer). Facet buckets then show the real name, and clicking a bucket filters by exactly that value.

### 3.4 Vector field decisions

| Option | Choice | Why |
|---|---|---|
| `dims` | 384 | Output size of all-MiniLM-L6-v2. |
| `similarity` | `dot_product` on L2-normalized vectors | The model is trained for cosine similarity. With unit vectors, dot product equals cosine, and Elasticsearch documents `dot_product` as the optimized way to compute it. We call `encode(..., normalize_embeddings=True)` for both documents **and** queries. If a non-unit vector slips through, indexing fails loudly. |
| `index_options.type` | **`int8_hnsw`, set explicitly** | The default has moved between releases: `int8_hnsw` in 9.0, `bbq_hnsw` for ≥384 dims from 9.1, and `bbq_disk` (Enterprise only) from 9.4 when licensed. At exactly 384 dims, 9.5 on Basic would silently choose BBQ, which is 1-bit, about 32× compression. Our vector set is small, so we don't need that much compression. int8 gives 4× compression with near-float recall. Setting the type explicitly keeps results reproducible. |
| `m`, `ef_construction` | 16, 100 (the documented defaults) | No reason to tune at 300k vectors. Search-time accuracy is tuned with `num_candidates` (§7.2) instead. |
| Vectors in `_source` | Left at the 9.2+ default (`index.mapping.exclude_source_vectors: true`) | Since 9.2, vectors are dropped from stored `_source` and rebuilt from the vector format when needed (reindex, recovery). This saves disk. The Parquet embedding file (§6.3) remains the source of truth anyway. |

**Memory estimate:** 300k × 384 × 4 B ≈ 460 MB of raw floats on disk, plus about 115 MB of int8 vectors and the HNSW graph, which must sit in the OS page cache for fast kNN. That fits easily, even on a laptop. T12/T14 replace this estimate with measured numbers.

---

## 4. Text analysis

### 4.1 Analyzers (also in component template `scholar-schema`)

```json
{
  "template": {
    "settings": {
      "analysis": {
        "filter": {
          "english_stop":               { "type": "stop", "stopwords": "_english_" },
          "english_stemmer":            { "type": "stemmer", "language": "english" },
          "english_possessive_stemmer": { "type": "stemmer", "language": "possessive_english" },
          "cs_synonyms":                { "type": "synonym_graph", "synonyms_set": "cs-synonyms", "updateable": true }
        },
        "analyzer": {
          "en_index":  { "tokenizer": "standard",
                         "filter": ["english_possessive_stemmer", "lowercase", "english_stop", "english_stemmer"] },
          "en_search": { "tokenizer": "standard",
                         "filter": ["english_possessive_stemmer", "lowercase", "english_stop", "cs_synonyms", "english_stemmer"] },
          "name":      { "tokenizer": "standard", "filter": ["lowercase", "asciifolding"] }
        }
      }
    }
  }
}
```

| Decision | Why |
|---|---|
| A custom rebuild of the built-in `english` analyzer, not `"analyzer": "english"` | We need the synonym filter at a specific point in the chain, and the built-in analyzer can't be extended. |
| **Synonyms at search time only**, through the **Synonyms API** (`PUT _synonyms/cs-synonyms`) with `updateable: true` | Synonym sets from the Synonyms API can only be used at search time. Updating the set reloads the search analyzers, so **adding a synonym never requires reindexing 3.2M documents**. Index-time synonyms would inflate the index and need a full reindex for every edit. |
| `synonym_graph`, not `synonym` | Multi-word synonyms ("llm" ↔ "large language model") need the graph filter to produce correct phrase and position handling. |
| Synonyms after `stop` and before the stemmer | Rules are written lower-case and unstemmed ("large language model"). The stemmer then reduces the expanded tokens the same way the index-time analyzer did. **Rule for authors of synonyms:** leave stop words out of rules. |
| `name` analyzer with `asciifolding` | `Schrödinger` and `Schrodinger` match. No stemming on names. |
| No stemming on `title.exact` | Keeps the distinction between "Transformers" (library) and "transformer". It is a ranking boost only. |

The synonym set must exist **before** any index that refers to it is created. `es/setup.py` enforces this order.

### 4.2 Typo tolerance

`fuzziness: "AUTO"` with `prefix_length: 1` on the keyword `multi_match`. A prefix length of 1 keeps fuzzy expansion cheap on a 3.2M-document term dictionary. As documented, fuzziness doesn't apply to terms expanded by synonyms. That is acceptable, because a synonym-expanded term already matched something we chose.

---

## 5. Index layout, sharding and replication

### 5.1 Names, aliases and templates

```
component templates:  scholar-schema   (analysis + mapping: ES validates each component alone)
index templates:      papers  (index_patterns: papers-*, priority 200)  -> 3 primaries, 1 replica
                      bench   (index_patterns: bench-*,  priority 200)  -> shards/replicas set per experiment run
indices:              papers-v1, papers-v2, ...                         (versioned, immutable schema)
alias:                papers  -> current version                        (the app and eval only ever use the alias)
benchmark indices:    bench-{docs}-{p}p{r}r-n{nodes}                    e.g. bench-1m-3p1r-n3
```

- **Aliases let us reindex with zero downtime.** After the embeddings exist (T13), ingestion builds `papers-v2` with vectors, then switches the `papers` alias in one atomic `_aliases` call. Search is never down, and reverting means flipping the alias back. This is a NoSQL schema-evolution pattern we can demo.
- **Composable templates** keep one mapping definition. The `papers` and `bench` templates differ only in shard and replica settings, so benchmark indices are guaranteed to use the production mapping.

### 5.2 Shard count

The size estimate: 3.2M documents with an average abstract of about 1 KB gives a few GB of primary data (T07 measures the real number). Elastic's guidance is shards of **10–50 GB** and under 200M documents each. By that rule alone, **one primary shard would be enough**.

We still choose **3 primaries × 1 replica** (6 shard copies, 2 per node) for `papers-v*`:
- With 3 primaries, the shards spread over all three nodes, so a search runs on all of them in parallel and indexing spreads across them too.
- One replica per shard means any single node can be lost with no data loss and no search outage (§5.3).
- The shards end up under the 10 GB guideline. That is a deliberate choice for this dataset, and **the scalability experiment measures it** (1 vs 3 vs 6 primaries). The report can then say whether oversharding a small index costs latency, as Elastic's guidance predicts.

### 5.3 Replicas and failure behaviour

- `number_of_replicas: 1`. With 3 nodes, every primary has a copy on another node. Losing one node turns the cluster **yellow**: all data is still searchable, and replicas are promoted to primaries. After reallocation, or once the node returns, it goes back to **green**.
- `index.unassigned.node_left.delayed_timeout` defaults to **1m**. Elasticsearch waits a minute before rebuilding lost replicas elsewhere, in case the node comes back. This directly shapes the "time to green" metric in the availability experiment, so we record it and run the experiment at both `1m` and `0s` (§8.3).
- All 3 nodes are master-eligible (quorum = 2). The cluster survives the loss of **one** node, including the elected master after a new election. Losing **two** nodes leaves no quorum, so the cluster stops serving, even though shard copies exist. The availability experiment demonstrates this as one extra run.

### 5.4 Index settings during bulk load

These follow Elastic's indexing-speed guide. The ingestion script applies and reverts them automatically:

| Setting | During initial load | After load |
|---|---|---|
| `refresh_interval` | `-1` | `1s` (default) |
| `number_of_replicas` | `0` | `1` |
| force merge | — | `_forcemerge?max_num_segments=5`, optional, done once on the final index |

The scalability experiment measures indexing throughput **with production settings** (`refresh 1s`, replicas 1), so results reflect a live cluster. The bulk-load settings are reported separately.

---

## 6. Cluster and ingestion

### 6.1 Cluster topology

- **3 Elasticsearch nodes + 1 Kibana**, from Elastic's official 9.5.7 Docker Compose example. That example keeps security on, generates TLS certificates in a setup container, and reads `ELASTIC_PASSWORD` and `KIBANA_PASSWORD` from `.env`. We keep security on: it is the default, the official file handles it, and turning it off would be a change we'd have to justify.
- All nodes have roles `master, data, ingest`. A dedicated master node isn't worth it with 3 nodes on one machine.
- **Memory:** `ES_JAVA_OPTS=-Xms2g -Xmx2g` per node, with a container memory limit of about 4 GB. Heap stays at or under 50% of the container's memory, and the rest goes to the OS page cache that Lucene and HNSW rely on. Fallback for low-RAM laptops: 1 GB heap and a 2.5 GB limit. **The heap size is recorded with every experiment result.**
- `ES_PORT=127.0.0.1:9200`, so the cluster is only reachable from the host.
- **Windows/WSL2:** `vm.max_map_count` must be at least 262144 inside the Docker Desktop VM (`wsl -d docker-desktop -u root sysctl -w vm.max_map_count=262144`).
- **Known limitation, which the report must state:** all three nodes share one machine's CPU, disk and RAM. "Adding nodes" therefore shows distribution overhead and fault tolerance, not true added hardware capacity.

### 6.2 Ingestion pipeline (Python, `scholarsearch/ingest/`)

```
snapshot.jsonl ──stream line by line──▶ clean() ──▶ to_doc() ──▶ helpers.streaming_bulk / parallel_bulk ──▶ papers-vN
                                          │                        (index op, _id = arxiv_id)
                     subset filter (hash) ┘     optional join: embeddings.parquet (id → vector)
```

- **Streaming:** the multi-GB file is never loaded into memory.
- **Cleaning in Python, not an ES ingest pipeline.** The cleaning has unit tests, runs the same way for the Elasticsearch load and the PostgreSQL baseline load, and leaves ingest nodes free during benchmarks. (An ingest pipeline would be a valid alternative; the report can mention it.)
- **Bulk sizing:** follow Elastic's method. Start at 100 documents per request and double until throughput levels off, staying well under a few tens of MB per request. Then raise parallel workers until CPU or I/O saturates. On `429 Too Many Requests`, back off exponentially (`max_retries`, `initial_backoff` in the helpers).
- **Subsets** for scaling: `hash(arxiv_id) mod 1000 < t` is deterministic and representative, and the subsets nest (250k ⊂ 1M ⊂ 3.2M). Taking the first N lines would instead bias toward old papers, because the file is ordered by ID.
- **Output:** each run prints and saves documents per second, total time, failed documents and the final `_cat/indices` store size. These are the scalability metrics.

### 6.3 Embeddings (`scholarsearch/embed/`)

- **Subset:** papers whose **primary** category is `cs.*`, then a deterministic hash sample down to about 300k. T03 produces the ID list.
- **Input text:** `title + ". " + abstract`. MiniLM truncates at 256 word pieces, so very long abstracts lose their tail. T03 measures how many are affected.
- **Computed outside Elasticsearch,** with `sentence-transformers` on a CPU, or a free Colab GPU if the CPU is too slow. Running the model inside Elasticsearch, through the inference API or a deployed trained model, needs ML nodes and features outside the plan. A client-side model also lets the app embed queries with exactly the same code.
- **Output:** `data/embeddings/cs300k-minilm.parquet` with columns `arxiv_id` and `embedding: float32[384]`, plus the model name and version in the file metadata. Ingestion joins on `arxiv_id` when it builds `papers-v2`.

---

## 7. Query design

All search modes take the same `Filters` object, which becomes one shared list of filter clauses (`scholarsearch/search/filters.py`):

```json
[
  { "terms": { "groups": ["cs"] } },
  { "terms": { "categories": ["cs.CL", "cs.LG"] } },
  { "range": { "year": { "gte": 2020, "lte": 2026 } } },
  { "term":  { "authors.keyword": "Yoshua Bengio" } },
  { "term":  { "has_embedding": true } }
]
```

Filters run in **filter context**: no scoring, and the results are cacheable.

### 7.1 Keyword (BM25)

```json
{
  "query": { "bool": {
    "must":   [ { "multi_match": { "query": "<q>", "type": "best_fields",
                  "fields": ["title^3", "abstract", "authors^2"],
                  "fuzziness": "AUTO", "prefix_length": 1 } } ],
    "should": [ { "match_phrase": { "title":       { "query": "<q>", "slop": 2, "boost": 2 } } },
                { "match":        { "title.exact": { "query": "<q>", "boost": 1 } } } ],
    "filter": [ "...shared filters..." ]
  } },
  "highlight": { "fields": { "abstract": { "number_of_fragments": 2 }, "title": {} } }
}
```

The boosts are starting values. T08 tunes them by hand on a few development queries that are kept separate from the 30 evaluation queries.

### 7.2 Vector (approximate kNN)

```json
{
  "knn": { "field": "embedding", "query_vector": [/* 384 floats */],
           "k": 10, "num_candidates": 100, "filter": [ "...shared filters..." ] },
  "_source": { "excludes": ["title_suggest"] }
}
```

- The `filter` inside `knn` is applied **during** the HNSW search, so you still get `k` results that match the filter. Filtering afterwards could return fewer than `k`.
- `num_candidates` is the accuracy/latency knob. T14 measures recall@10 against exact search (`script_score` with `dotProduct`) for 50, 100, 200 and 500, then picks the smallest value with recall@10 ≥ 0.95.

### 7.3 Hybrid (client-side Reciprocal Rank Fusion)

The built-in `rrf` retriever returns **403 on Basic** (it is Enterprise-licensed, and so is the `linear` retriever). We do the fusion in Python:

1. Send **one `_msearch`** with two searches: keyword (§7.1) and kNN (§7.2), each with `size = k = 50` (the rank window) and the same filters. One round trip.
2. `rrf(d) = Σ_s 1 / (60 + rank_s(d))` over the two lists (k = 60, the constant from Cormack et al., 2009). A document missing from one list contributes nothing from that list.
3. Return the top 10 by RRF score, with highlights taken from the keyword hit when there is one.

Optional comparison if time allows: putting a top-level `query` and `knn` in the same request **is** allowed on Basic. Elasticsearch then adds the boosted scores together (a linear combination). It is a cheap fourth mode for the evaluation.

### 7.4 Facets and trends (aggregations)

- In the same request as the keyword or hybrid search: `terms` on `groups`, `primary_category` (size 15) and `authors.keyword` (size 10), plus `histogram` on `year` (interval 1).
- Filters stay in `bool.filter`, so facet counts describe the current filtered result set. We decided against `post_filter` with multi-select facets because it adds UI complexity the project doesn't need.
- Trends: `date_histogram` on `published` (`calendar_interval: year`) with a `terms` sub-aggregation on `groups` or `primary_category`. The Kibana dashboards use the same fields.

### 7.5 Autocomplete

`multi_match` with `type: bool_prefix` on `title_suggest`, `title_suggest._2gram` and `title_suggest._3gram`, size 5, returning only `title`. No fuzziness, since `bool_prefix` and fuzziness don't combine cleanly.

### 7.6 Related papers

- **Lexical (required):** `more_like_this` with `like: [{ "_index": "papers", "_id": "<id>" }]`, fields `title` and `abstract`, `min_term_freq: 1`, `max_query_terms: 25`, `min_doc_freq: 5`. It works on the stored `_source`, so no term vectors need to be stored.
- **Semantic (optional, CS subset only):** a kNN query using the paper's own embedding, excluding the paper itself.

---

## 8. Experiment design

### 8.1 Search quality

- **Queries:** 30 queries in `eval/queries.yaml`. About 10 are exact-term (acronyms, model and author names), 10 are conceptual paraphrases (the "factual errors in LLMs" kind) and 10 are mixed.
- **Corpus:** every mode runs with `has_embedding: true`, so all three modes search the **same 300k CS papers**. Otherwise keyword search would have about 10× more documents to choose from, and the comparison would be unfair.
- **Judgments by pooling:** take the union of the top 10 from keyword, vector and hybrid for each query (at most 30 documents per query). Judge each document as 0, 1 or 2, in **shuffled order, without seeing which mode found it**. Each teammate judges 15 queries. 5 queries are judged by both, to report agreement.
- **Metrics:** Precision@10 (relevant means grade ≥ 1) and nDCG@10 (graded), averaged over queries, per mode. The results are stored in TREC qrels/run format, so a library such as `ranx` can compute them and run a significance test.

### 8.2 Scalability

| Run set | Varied | Fixed |
|---|---|---|
| S1 data growth | 250k, 1M, 3.2M documents | 3 nodes, 3p/1r |
| S2 shards | 1, 3, 6 primaries | 1M documents, 3 nodes, 1 replica |
| S3 nodes | 1, 2, 3 nodes | 1M documents, 3 primaries, **0 replicas** (replicas can't be allocated on 1 node) |

- **Indexing:** documents per second from the ingestion run, with fixed bulk size and workers.
- **Query latency:** a fixed mix of keyword, filtered and aggregation queries replayed by the load generator. That means a warm-up, then N concurrent clients for a fixed time, recording p50 and p95 latency and throughput. Send `request_cache=false` so latencies reflect real search work.
- **Storage:** `_cat/indices` store size per run (bytes per document, the cost of vectors and of `title_suggest`).
- Each result row records the ES version, heap, bulk size, workers, client concurrency and dataset.

### 8.3 Availability

- **Load:** continuous search load plus a steady indexing trickle, both from the load generator.
- **The client is configured with all three node URLs** and retries. If it only knew one node, stopping that node would show up as a client failure, not a cluster failure.
- **Runs:** (A1) `docker kill` a non-master node, (A2) kill the elected master, (A3) A1 with `delayed_timeout: 0s`, (A4) kill two nodes (expected: no quorum). Restart and observe recovery after each.
- **Recorded data:** cluster health polled every second (green/yellow/red), and every request's timestamp, latency and success. From that: failed request count, time to detect the failure, time to yellow, time back to green, and how latency behaved while it was recovering.

### 8.4 PostgreSQL baseline (keyword only)

- Table `papers` with the same cleaned fields. Add a `tsv tsvector GENERATED ALWAYS AS (setweight(to_tsvector('english', title),'A') || setweight(to_tsvector('english', abstract),'B')) STORED` column, a GIN index on `tsv`, a GIN index on `categories text[]` and a btree index on `year`.
- Query: `websearch_to_tsquery` + `ts_rank_cd`. Facets: `GROUP BY` with `unnest(categories)`.
- Compare keyword latency (p50/p95) and facet-count latency at the same 3 data sizes, using the same queries. **Out of scope:** pgvector and quality judgments for Postgres.

---

## 9. Out of scope

To stay inside the proposal, we are not doing:
- Paid features: built-in RRF or linear retrievers, ELSER, `bbq_disk`, ML nodes.
- Full-text PDFs, citation graphs, author disambiguation.
- Embeddings for the full 3.2M documents.
- Multi-machine deployment, Kubernetes, cross-cluster replication.
- Authentication or user accounts in the app.

---

## 10. Sources

- Elasticsearch release and download pages (9.5.7, 2026-11-23): https://www.elastic.co/downloads/elasticsearch
- Dense vector field type: index types, defaults by version, `exclude_source_vectors`: https://www.elastic.co/docs/reference/elasticsearch/mapping-reference/dense-vector
- Approximate kNN search: https://www.elastic.co/docs/solutions/search/vector/knn/approximate-knn
- RRF/linear retrievers need an Enterprise license (Elastic staff reply): https://discuss.elastic.co/t/use-of-retrievers-in-the-search-api/379145
- Hybrid search on Basic, client-side RRF: https://dev.to/u11d/reciprocal-rank-fusion-on-free-elasticsearch-licensing-workarounds-and-the-opensearch-alternative-56jk
- Synonyms API and search-time `synonym_graph`: https://www.elastic.co/guide/en/elasticsearch/reference/current/search-with-synonyms.html
- Nested field type and its per-object document cost: https://www.elastic.co/docs/reference/elasticsearch/mapping-reference/nested
- Size your shards (10–50 GB, under 200M documents): https://www.elastic.co/docs/deploy-manage/production-guidance/optimize-performance/size-shards
- Tune for indexing speed: https://www.elastic.co/docs/deploy-manage/production-guidance/optimize-performance/indexing-speed
- Delayed allocation when a node leaves: https://www.elastic.co/docs/deploy-manage/distributed-architecture/shard-allocation-relocation-recovery/delaying-allocation-when-node-leaves
- Search-as-you-type field type: https://www.elastic.co/guide/en/elasticsearch/reference/current/search-as-you-type.html
- Docker Compose multi-node install: https://www.elastic.co/docs/deploy-manage/deploy/self-managed/install-elasticsearch-docker-compose
- arXiv dataset schema (mirror documenting `versions`, `authors_parsed`): https://huggingface.co/datasets/arxiv-community/arxiv_dataset
- Cormack, Clarke & Büttcher (2009), *Reciprocal Rank Fusion outperforms Condorcet and individual rank learning methods*, SIGIR.
