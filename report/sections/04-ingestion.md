# 4. Ingestion pipeline

<!-- Owner: Biniyam. Sources: scholarsearch/ingest/{clean,load,build_version}.py, results/ingest/*.json. -->

The arXiv snapshot is a 5.7 GB JSON Lines file (5,744,291,988 bytes) with 3,269,967 records (Section 5). Ingestion streams it one line at a time, so memory use stays flat however large the file is. Each record is turned into a document by a pure, unit-tested cleaning function, and the documents are sent with the Bulk API.

## 4.1 Cleaning

The source has several quirks that the cleaning step resolves:

| Quirk in the source | Treatment |
|---|---|
| Hard line breaks and runs of spaces in titles and abstracts | collapsed to single spaces; LaTeX left as written |
| Author names with TeX accents (`Schr\"odinger`, `Fran{\c c}ois`) | converted to Unicode (`Schrödinger`, `François`), so the same author forms one facet bucket |
| Free-text author string plus a parsed `[last, first, suffix]` list | parsed list used ("First Last Suffix"); raw string as fallback |
| Version dates in RFC 2822 (`Mon, 2 Apr 2007 19:18:42 GMT`) | first version → `published` (ISO 8601, UTC) and `year`; `update_date` as fallback |
| Space-separated categories, legacy archives (`cmp-lg`, `alg-geom`) | category list → primary category, archives and groups through a taxonomy table that includes retired archives |
| Several DOIs in one field, mixed case | split and lower-cased |
| Missing values | field omitted |

The same cleaning function feeds the PostgreSQL baseline (Section 10), so both systems hold identical data.

On a 250,000-paper real subset:
- **Invalid records:** none (no record lacked an ID, a title or a category).
- **Unknown archives:** none, so the taxonomy table covers every archive in the corpus, including the retired ones.
- **Rejected documents:** none. The strict mapping rejected nothing, which confirms that every field the cleaning function produces is in the schema. The full 3,269,967-paper load gave the same result: 0 invalid records, 0 unknown archives, 0 failed documents.

## 4.2 Bulk loading

- **Request size and parallelism:** we followed Elastic's indexing-speed guidance.
  - Requests carry 500 documents each (the loader's default, used for every run in this report).
  - 4 worker threads send requests in parallel (also the default).
- **Retries on 429:** each worker runs the client's `streaming_bulk` helper over one shared, thread-safe document stream. Unlike `parallel_bulk`, it retries `429 Too Many Requests` rejections with exponential backoff, so a busy cluster slows the load down instead of losing documents.
- **Initial-load settings:** for the initial load, refresh is disabled (`refresh_interval: -1`) and replicas are set to 0. Both are restored afterwards, and we then measure how long the replicas take to build.
- **Benchmark loads:** these keep production settings (refresh every 1 s, 1 replica), so the throughput in Section 8 reflects a live cluster.

| Load | Documents | Time | Throughput | Failed | Replica build |
|---|---|---|---|---|---|
| Initial load (`papers-v1`, bulk settings) | 3,269,967 | 8.0 min (481 s) | 6,802 docs/s | 0 | 165 s |
| `papers-v2` with 300,000 vectors | 3,269,967 | 13.1 min (783 s) | 4,175 docs/s | 0 | 201 s |

Full corpus on the three-node cluster with 1 GB heaps (`results/ingest/`, run names `serving-full` and `build-papers-v2`). Adding the vectors made the load 63% longer. Both loads read all 3,269,967 records with 0 invalid records and 0 unknown archives, and failed none.

## 4.3 Adding embeddings: a new index version

Embeddings were generated outside Elasticsearch (Section 6) and stored in a Parquet file keyed by arXiv ID. Rather than updating 300,000 documents in place, which Elasticsearch implements as a delete plus a full re-index of each document, we rebuilt the whole index as `papers-v2` with the vectors joined in during the load. Before the alias was switched to it, `papers-v2` was checked automatically:
- **Document count:** within 0.1% of `papers-v1`
- **Embedded papers:** the number of papers with `has_embedding: true` matches the vector file
- **Mapping:** `embedding` is mapped as a dense vector

This is how schema evolution works in a document store with immutable mappings: build the new version alongside the old one, check it, switch an alias, and keep the old version for rollback.
