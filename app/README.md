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

## Look and feel

A light, classic-academic theme: serif headings and result titles, warm paper background, and a restrained palette.

| Role | Colour | Used for |
|---|---|---|
| Primary | `#1B365D` deep navy | titles, links, buttons, selected controls, chart series 1 |
| Secondary | `#8C2D3A` burgundy | result numbers, category chips, the rule under the masthead, chart series 2 |
| Background | `#FBFAF7` warm paper | page; panels and the sidebar use `#F1EEE6` |
| Ink / muted | `#1F2933` / `#5F6B7A` | body text / metadata |
| Highlight | `#FCEFC7` | the words that matched the query |

The widget colours come from `.streamlit/config.toml`, which Streamlit reads only when started **from the repo root**. The layout CSS and the chart colours live in `streamlit_app.py` and use the same palette. The CSS targets Streamlit's own element names, checked on Streamlit 1.68, so a much newer release may need small adjustments.

Titles, authors and highlighted snippets come from the index and are rendered as HTML, so they are escaped. Only the `<em>` marks the search adds are kept. The hit count shows `10,000+` when Elasticsearch has stopped counting, and an empty "Related papers" result says so.

**Filters and progress.** The Group filter lists the eight arXiv groups from the start. The Category filter is filled with the corpus-wide top categories (one cached trend request, shared by all sessions); other categories appear once a search finds them. While a search runs, a message says so, and warns that the first vector or hybrid search loads the language model. "Break down by" offers Group, Category and Archive, the three values the search contract accepts.

## Smoke test (no cluster)

`tests/test_app_smoke.py` runs the app headless with
`streamlit.testing.v1.AppTest`, stubbing the contract functions, and drives the
five-query demo end to end:

```bash
python -m pytest tests/test_app_smoke.py
```
