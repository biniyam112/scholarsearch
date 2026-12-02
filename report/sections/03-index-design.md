# 3. Document model and index design

<!-- Owner: Biniyam. Sources: DESIGN.md §3-§5, es/templates/*.json, results/index_versions/*.json. -->

## 3.1 One self-contained document per paper

Elasticsearch has no joins, so we modeled the data around the queries rather than the source file. Each arXiv paper becomes one JSON document that holds everything a search, a filter, a facet or a result row needs. We use the arXiv identifier as the document `_id`. Re-running ingestion therefore overwrites documents instead of duplicating them, and the relevance judgments in Section 7 can refer to papers by a stable key. The cost is that Elasticsearch must check whether each `_id` already exists. Auto-generated IDs skip that check and index faster, and Section 8 reports the indexing throughput we measured with our choice.

**Denormalized taxonomy.** Each paper carries the arXiv taxonomy in three forms:
- `categories` (for example `cs.CL`)
- `archives` (`cs`, `hep-th`)
- `groups` (`cs`, `physics`, …)

A facet by broad research field is then a plain `terms` aggregation, with no lookup. The mapping from category codes to display names never changes per paper, so it lives in the application instead.

**Authors as a flat array, not `nested`.** A `nested` mapping keeps each object's fields together (one author's first and last name) by indexing every object as a separate, hidden Lucene document. Our queries only ever filter or facet on a whole author name. They never combine two attributes of the same author. A flat keyword array therefore answers every query we need. The nested version would cost about 4.8 extra Lucene documents per paper, the mean number of authors (Section 5). For the 3.27M papers, that's roughly 16 million hidden documents, and every author query would need nested query syntax.

**Missing values are omitted.** Fields such as `doi`, `journal_ref` and `comments` are often empty in arXiv. We leave them out of the document instead of storing `null`, so an `exists` query reliably means "has a DOI". A flexible schema handles this sparsity naturally.

## 3.2 Mapping

The mapping is `dynamic: strict`. A document with a field outside the schema is rejected, not silently added, which caught cleaning bugs early and prevents mapping explosion. Table 3.1 lists the fields.

<!-- Table 3.1: copy DESIGN.md §3.2 (field, type, derivation, purpose) -->

Three multi-purpose patterns are worth pointing out:
1. **`title`** is indexed twice. Once with the English analyzer, which stems and drops stop words, for recall. Once as `title.exact` with the standard analyzer, which ranks exact matches of model names such as "Transformers" higher.
2. **`authors`** is full-text searchable through an accent-folding analyzer ("Schrodinger" finds "Schrödinger"). It also has a raw `keyword` sub-field for exact filtering and facets.
3. **`title_suggest`** is a `search_as_you_type` field. Elasticsearch automatically indexes 2- and 3-word shingles and edge n-gram prefixes for it, which powers autocomplete without a separate suggester index.

## 3.3 Vector field

The `embedding` field stores a 384-dimensional all-MiniLM-L6-v2 vector, for the roughly 300,000 computer-science papers that have one. Papers without a vector cost nothing in the HNSW graph.

**Similarity.** We normalize vectors to unit length and use `dot_product` similarity, which is identical to cosine similarity for unit vectors and is Elasticsearch's optimized path for it.

**Explicit `int8_hnsw` index type.** Elasticsearch's default vector index type has changed three times across 9.x releases:
- 9.0: `int8_hnsw`
- 9.1 onwards: `bbq_hnsw` for vectors with 384 or more dimensions
- 9.4 onwards: `bbq_disk`, when the license allows it

At exactly 384 dimensions, a default 9.5 index on the Basic license would quietly use binary quantization, which compresses each dimension to one bit. Our vector set is small enough that memory is not the constraint. So we chose int8 quantization (4× smaller than float32, with near-float recall) and wrote it into the mapping, so our results don't depend on the patch version. The measured cost of the vectors, for the 300,000 papers, is **601 MB** of primary storage (2,005 bytes per paper), taken after background merges had settled (`results/index_versions/papers-v2.sizes-settled.json`). Our estimate was 460 MB of raw float32 plus about 115 MB of int8 vectors and the graph, 575 MB in all, so the measurement is 4.6% above it. On the full corpus, the field-level breakdown (`_disk_usage`) puts the embedding field at 591 MB for the same 300,000 vectors (`results/index_versions/papers-v2.full-run.json`), which agrees. The difference between the two indices' store sizes read right after the load (1.45 GB) is not the cost of the vectors: it includes background merging that had not finished, and we do not use it.

## 3.4 Text analysis and synonyms

We rebuilt Elasticsearch's English analyzer as a custom chain, so we could add a synonym filter at a chosen point:

`standard tokenizer → possessive stemmer → lowercase → English stop words → [synonyms, search side only] → English stemmer`

Synonyms such as "llm ↔ large language model" are applied **at search time only**. They come from a set managed through the Synonyms API, with the filter marked `updateable`.
- **Editing synonyms needs no reindex:** changing the set reloads the search analyzers, so we never have to reindex 3.2 million documents to add one.
- **Graph-aware filter:** we use the graph-aware `synonym_graph` filter, so multi-word synonyms keep correct token positions for phrase queries.
- **Placement in the chain:** it runs after stop-word removal and before stemming, so rules are written in plain lower-case words and stemmed exactly like the indexed text.

## 3.5 Indices, aliases and shards

One component template, `scholar-schema`, holds both the analysis settings and the mapping. It is reused by an index template for the serving indices (`papers-*`) and one for benchmark indices (`bench-*`), so benchmarks always use the production mapping. The application reads only through the alias `papers`.

We first split analysis and mapping into two component templates, but the first run on a live cluster rejected that layout. Elasticsearch validates every component template on its own, so a mapping can't refer to an analyzer defined in a different component. The offline tests used a fake client and couldn't catch this, which is why we ran every piece against a real cluster before relying on it.

**Schema changes.** A new schema version is built as a new index (`papers-v2`) next to the live one. The alias is then switched in a single atomic call, under live search load. We swapped the alias four times, back and forth between `papers-v1` and `papers-v2`, while four clients ran the query mix without pause: 252 requests, **none failed** after the client's own retries, with at least 28 requests in every window between swaps, and each swap confirmed to be serving the new index (`results/index_versions/papers-v2.swap-test.json`). The same swap on the full 3.27M-paper index took 1.2 s and no request failed, but only 51 requests were in flight around it, so we rely on the longer test above. Rolling back means switching the alias back.

**Shard count.** Elastic recommends shards of 10–50 GB. On the full corpus, primary storage was 8.7 GB for `papers-v1` (2,669 bytes per paper), 9.4 GB for `papers-v2` (which also holds the vectors) and 9.8 GB for the scalability run's full index. Identical data gave sizes that differ by more than 10% between loads, depending on how far background merging had got when the size was read (Section 8). That is close to the lower end of Elastic's range, so a single shard would be reasonable on size alone. We still use **3 primary shards with 1 replica each**:
- Every node holds data and takes part in every search.
- Any single node can fail without data loss.

This is a deliberate over-sharding for a small index, and Section 8 measures its cost (1 vs 3 vs 6 primaries).
