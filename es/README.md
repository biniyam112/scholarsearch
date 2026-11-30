# es/

The index layout for ScholarSearch. Design: [DESIGN.md §3–§5](../docs/DESIGN.md).

| Path | Owner | What |
|---|---|---|
| `templates/scholar-schema.json` | Biniyam (T04) | Component template: the `en_index`, `en_search` (with search-time `cs_synonyms`) and `name` analyzers, **plus** the paper schema (strict; `int8_hnsw` 384-dim `embedding`). These are one component because Elasticsearch validates each component template on its own, so a mapping can't refer to analyzers defined in a different component. |
| `templates/papers.index-template.json` | Biniyam (T04) | `papers-*`: 3 primaries, 1 replica |
| `templates/bench.index-template.json` | Biniyam (T04) | `bench-*`: same mapping; shard and replica counts set per experiment run |
| `synonyms/` | Bereket (T05) | The `cs-synonyms` set in Solr format |
| `setup.py` | Biniyam (T04) | Bootstrap script (below) |

The logic lives in `scholarsearch/ingest/index_admin.py`, so ingestion (T07, T13) can reuse the alias swap and the bulk-load settings.

## Usage

Run from the repo root, with the cluster up and `.env` filled in:

```powershell
python es/setup.py                  # synonyms -> component templates -> index templates -> papers-v1 + alias `papers`
python es/setup.py --show           # alias target, templates, mapped fields
python es/setup.py --synonyms-only  # push an edited cs-synonyms.txt; search analyzers reload, no reindex needed
python es/setup.py --reset          # DELETE all papers-* and bench-* indices, then bootstrap again
```

The script is idempotent. It always re-PUTs the synonym set and the templates, and creates `papers-v1` only when the `papers` alias doesn't exist yet.

## Rules

- The synonym set must exist **before** any index that refers to it is created. `setup.py` enforces this order.
- Index templates apply only when an index is **created**. After you change a template, build a new version (`papers-v2`, …) and swap the alias. Don't edit a live index's mapping.
- Changes to `templates/` need approval from both owners (CODEOWNERS), because ingestion and every search mode depend on them.
