# CS synonym set (`cs-synonyms`)

`cs-synonyms.txt` is the computer-science synonym set used at **search time** by
the `en_search` analyzer (DESIGN.md §4.1). It is loaded into Elasticsearch as a
Synonyms API set named `cs-synonyms` by `es/setup.py` (T04), *before* any index
that references it is created.

Because the set is applied at search time with `updateable: true`, **editing
synonyms never requires reindexing** the 3.2M documents — the search analyzers
reload automatically.

## Rules for writing synonyms

- One rule per line; comma-separated terms are mutually equivalent.
- **lowercase**, **unstemmed** — the English stemmer runs after this filter and
  reduces both sides the same way.
- **No stop words** in any term (`a, an, and, of, the, to, in, on, for, ...`).
  Stop words are removed before the synonym filter, so a rule containing one can
  never match. Write `area under curve`, not `area under the curve`.
- No hyphenated single tokens: write `q network`, not `q-network`.

## Add or change a synonym without reindexing

Edit `cs-synonyms.txt` and re-run the loader (re-PUTs the whole set):

```bash
python es/setup.py            # idempotent; re-PUTs cs-synonyms, then templates
```

Or update the set directly through the Synonyms API (replaces the whole set):

```bash
curl -k -u "$ES_USER:$ELASTIC_PASSWORD" \
  -X PUT "$ES_HOSTS/_synonyms/cs-synonyms" \
  -H 'Content-Type: application/json' \
  --data-binary @- <<'JSON'
{ "synonyms_set": [
    { "id": "llm",  "synonyms": "llm, large language model" },
    { "id": "rag",  "synonyms": "rag, retrieval augmented generation" }
] }
JSON
```

To change a single rule without resending everything, use the per-rule endpoint
`PUT _synonyms/cs-synonyms/<rule-id>`. Updating the set reloads the analyzers on
indices that use it; no reindex is needed.

## Verify

`tests/test_analyzers.py` asserts, against a live cluster, that acronym queries
reach spelled-out documents (e.g. `LLM` ↔ `large language model`), that
possessives and plurals are handled, and that the `name` analyzer folds accents
(`Schrödinger` == `schrodinger`).
