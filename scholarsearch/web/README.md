# ScholarSearch web interface

```powershell
python -m scholarsearch.web                    # http://127.0.0.1:8600
python -m scholarsearch.web --preload-model    # load the embedding model at start, so the first vector search is quick
```

It needs the cluster with the `papers` alias, and the settings in `.env`. It listens on this machine only: the page has
no login and searches with the cluster credentials.

## Sharing it with someone else

The best way is for them to run it against their own cluster: check out the branch and run `python -m scholarsearch.web`.

To show your own running copy to someone, add a password first, then open a tunnel to it:

```powershell
python -m scholarsearch.web --protect
cloudflared tunnel --url http://127.0.0.1:8600
```

- `--protect` requires signing in as `scholar`. The password comes from `WEB_PASSWORD`, or from `data/web-password.txt`
  (created with a random value on first use; `data/` is never committed). Send it separately from the link.
- A Cloudflare "quick tunnel" gives a temporary public `trycloudflare.com` address. It works only while this computer,
  the cluster, the app and `cloudflared` are all running, and it comes with no uptime guarantee.
- **Never open a tunnel without `--protect`:** anyone with the address could search the cluster.
- Stop the tunnel (Ctrl+C) when you are done.

## Why not Streamlit

The first interface (`app/streamlit_app.py`, T17) still works and is kept. Testing it against the live index showed
limits that styling could not fix:

| Need | In Streamlit | Here |
|---|---|---|
| Filters and header stay put while results scroll | page-level layout; we were overriding Streamlit's internal element names | an application shell with independently scrolling regions |
| Opening related papers, changing the trend breakdown | the whole script reruns, repeating the search | only that panel loads |
| Suggestions as you type | the box submits on Enter | debounced, with keyboard control |
| Shareable searches, Back button | none | every search, filter, page and view is in the address |
| Loading feedback | a global spinner over faded old content | skeletons, a progress bar, and a note while the model loads |

The replacement is **Starlette + uvicorn** (already installed as Streamlit dependencies) serving a small JSON API, and
**plain HTML, CSS and JavaScript**: no Node toolchain, no build step, nothing loaded from other sites. A React or
similar front end would add a build chain for what is one screen.

## Design

**Users and tasks:** students and researchers who search, narrow down, compare the three search modes, scan results,
open a paper, find similar ones, and look at publication trends.

| Principle | What it means on screen |
|---|---|
| Keep controls in reach | header (search, mode), filter panel and pagination never scroll away; only the results do |
| Show the filtering | facet counts *are* the filters; active filters are removable chips |
| One thing open at a time | filter sections form an accordion, so the panel fits the window; only a long list scrolls inside its section |
| Do not lose the reader's place | related papers open in a side panel; a page change returns to the top of the list; Back works |
| Say what is happening | skeletons, progress bar, model-loading note, empty and error states with a way forward |
| Be honest about numbers | vector search has no match count; hybrid counts come from the keyword half; results stop at 100 |
| Works without a mouse | `/` focuses search, arrows move through suggestions and modes, Esc closes panels, focus returns |

**Visual language:** the classic academic palette (primary navy `#1B365D`, secondary burgundy `#8C2D3A`, warm paper
`#FBFAF7`), serif titles, system sans for the interface, soft elevation, 12 px corners. Below 960 px the filter panel
becomes a drawer.

## How it is built

- `server.py`: the API (`/api/search`, `suggest`, `related`, `trends`, `options`, `health`). It calls only the frozen
  search contract and never writes an Elasticsearch query.
- **Pagination without changing the contract:** `search()` takes a size and no offset, so page *p* asks for `10p + 1`
  results and returns the last ten. Results stop at 100 (hybrid fuses two lists of 50). Hybrid takes its whole fused
  list once, and answers are cached for two minutes, so flipping pages and going Back are instant.
- **Safety:** parameters are validated; errors are logged, not shown to the browser; a Content-Security-Policy forbids
  inline and third-party code; text from the index is only inserted as text nodes (the search's `<em>` marks are
  rebuilt as `<mark>`).

Tests: `tests/test_web.py` (API, paging, caching, validation, safety rules; no cluster needed).

## Known limits

- Vector mode has no facet counts, because the kNN request carries no aggregations.
- The category counts are by *primary* category, while the Category filter matches any of a paper's categories.
- LaTeX in titles and abstracts is shown as written.
- Checked in the desktop app's Chromium browser at desktop and phone widths; not yet in other browsers or with a screen
  reader.
