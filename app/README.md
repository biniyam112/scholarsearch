# app/
Owner: **Bereket**. Streamlit UI on top of the `scholarsearch.search` contract (T17).

The app talks to Elasticsearch **only** through the frozen contract — no raw ES
queries live here:

| UI piece | Contract call |
| --- | --- |
| Result list (keyword / vector / hybrid) | `search(es, q, mode, filters, size)` |
| Search-as-you-type suggestions | `suggest(es, prefix, size)` |
| "Related papers" (per result) | `related(es, arxiv_id, size)` |
| Sidebar facet counts | `SearchResponse.facets` |
| Publication-trend chart | `trends(es, filters, by, top)` |

## Run it

```bash
pip install -e .                 # installs streamlit + the search package
streamlit run app/streamlit_app.py
```

Then open the URL Streamlit prints (default <http://localhost:8501>).

**Needs a reachable cluster** with the `papers` alias built (`es/setup.py`, T04).
If none is up the app says so and stops instead of erroring.

- **keyword** works on the full corpus.
- **vector / hybrid** need the embeddings indexed (T12/T14) and, on first use,
  download the MiniLM model. Tick **Only embedded papers** in the sidebar to
  restrict to the ~300k-vector subset until every paper is embedded.

Filters (group, category, year range, authors, only-embedded) apply to every
mode. Facet options in the sidebar grow as you search.

## Smoke test (no cluster)

`tests/test_app_smoke.py` runs the app headless with
`streamlit.testing.v1.AppTest`, stubbing the contract functions, and drives the
five-query demo end to end:

```bash
python -m pytest tests/test_app_smoke.py
```
