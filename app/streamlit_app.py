"""ScholarSearch — Streamlit web app (T17, DESIGN.md §9).

A thin UI over the *frozen search contract* only. Everything on screen comes
from ``scholarsearch.search``:

* ``search(es, q, mode, filters, size)``  — keyword / vector / hybrid results
  (``SearchResponse.facets`` drives the sidebar counts),
* ``suggest(es, prefix, size)``           — search-as-you-type titles,
* ``related(es, arxiv_id, size)``         — "related papers" for one result,
* ``trends(es, filters, by, top)``        — the publication-trend chart.

There are **no raw Elasticsearch queries in this file** — the UI never talks to
the cluster except through those functions, so the contract stays the single
source of truth (DESIGN.md §6.2).

Run it::

    pip install -e .
    streamlit run app/streamlit_app.py

It needs a reachable cluster with the ``papers`` alias (es/setup.py, T04) and,
for vector/hybrid modes, the embedding model (downloaded on first use).
"""

from __future__ import annotations

import streamlit as st

from scholarsearch.config import get_client, get_settings
from scholarsearch.models import Filters
from scholarsearch.search import search
from scholarsearch.search.autocomplete import suggest
from scholarsearch.search.facets import trends
from scholarsearch.search.related import related

MODES = ["keyword", "vector", "hybrid"]
PAGE_SIZE = 10

st.set_page_config(page_title="ScholarSearch", page_icon="🔎", layout="wide")


# --- cluster client (one per session) --------------------------------------


@st.cache_resource(show_spinner=False)
def _client():
    """Shared ES client. Cached so Streamlit reruns reuse one connection."""
    return get_client(get_settings())


def _ping(es) -> bool:
    try:
        return bool(es.ping())
    except Exception:
        return False


# --- small session helpers --------------------------------------------------


def _ss(key, default):
    if key not in st.session_state:
        st.session_state[key] = default
    return st.session_state[key]


def _remember_facets(resp) -> None:
    """Accumulate facet keys across searches so the sidebar can offer them even
    before a facet has been selected (Streamlit renders the sidebar first)."""
    seen = _ss("facet_opts", {})
    for name, pairs in (resp.facets or {}).items():
        bucket = seen.setdefault(name, [])
        for key, _count in pairs:
            if key not in bucket:
                bucket.append(key)
    st.session_state["facet_opts"] = seen


def _facet_options(name: str) -> list[str]:
    return list(st.session_state.get("facet_opts", {}).get(name, []))


# --- sidebar: filters -------------------------------------------------------


def _sidebar_filters() -> Filters:
    st.sidebar.header("Filters")

    groups = st.sidebar.multiselect(
        "Group", options=_facet_options("groups"),
        help="arXiv top-level group (cs, math, physics, …). Options grow as you search.",
    )
    categories = st.sidebar.multiselect(
        "Category", options=_facet_options("categories") or _facet_options("primary_category"),
        help="Fine-grained arXiv category (cs.LG, math.CO, …).",
    )

    c1, c2 = st.sidebar.columns(2)
    year_from = c1.number_input("Year from", min_value=1990, max_value=2026,
                                value=None, step=1, placeholder="any")
    year_to = c2.number_input("Year to", min_value=1990, max_value=2026,
                              value=None, step=1, placeholder="any")

    authors_raw = st.sidebar.text_input(
        "Authors", placeholder="comma-separated",
        help="Match papers by these authors (any of them).",
    )
    authors = [a.strip() for a in authors_raw.split(",") if a.strip()]

    only_embedded = st.sidebar.checkbox(
        "Only embedded papers", value=False,
        help="Restrict to the ~300k-paper vector subset. Required for meaningful "
             "vector/hybrid results until every paper is embedded.",
    )

    return Filters(
        groups=groups,
        categories=categories,
        year_from=int(year_from) if year_from else None,
        year_to=int(year_to) if year_to else None,
        authors=authors,
        only_embedded=only_embedded,
    )


# --- autocomplete -----------------------------------------------------------


def _autocomplete(es, prefix: str) -> None:
    """Show search-as-you-type titles as buttons that become the next query."""
    prefix = prefix.strip()
    if len(prefix) < 2:
        return
    try:
        hits = suggest(es, prefix, size=5)
    except Exception:
        return
    if not hits:
        return
    st.caption("Suggestions")
    for s in hits:
        label = s.title if s.year is None else f"{s.title}  ·  {s.year}"
        if st.button(label, key=f"sg_{s.arxiv_id}", use_container_width=True):
            st.session_state["query"] = s.title
            st.rerun()


# --- result rendering -------------------------------------------------------


def _render_hit(es, hit, rank: int) -> None:
    authors = ", ".join(hit.authors[:6]) + ("…" if len(hit.authors) > 6 else "")
    st.markdown(f"**{rank}. {hit.title}**")
    meta = f"{hit.primary_category} · {hit.year} · score {hit.score:.3f} · `{hit.arxiv_id}`"
    st.caption(f"{authors}  \n{meta}" if authors else meta)
    if hit.snippet:
        # highlights arrive wrapped in <em>…</em>; Markdown renders them as emphasis.
        st.markdown(hit.snippet, unsafe_allow_html=True)
    if st.button("Related papers", key=f"rel_{hit.arxiv_id}_{rank}"):
        st.session_state["related_to"] = hit.arxiv_id
        st.session_state["related_title"] = hit.title
    st.divider()


def _render_related(es) -> None:
    arxiv_id = st.session_state.get("related_to")
    if not arxiv_id:
        return
    title = st.session_state.get("related_title", arxiv_id)
    with st.sidebar:
        st.header("Related")
        st.caption(f"Papers like *{title}*")
        try:
            resp = related(es, arxiv_id, size=8)
        except Exception as exc:
            st.warning(f"Related lookup failed: {exc}")
            resp = None
        if resp:
            for h in resp.hits:
                st.markdown(f"- {h.title}  \n  `{h.primary_category} · {h.year}`")
        if st.button("Clear related"):
            st.session_state.pop("related_to", None)
            st.rerun()


# --- facets + trend chart ---------------------------------------------------


def _render_facets(resp) -> None:
    facets = resp.facets or {}
    if not facets:
        return
    st.subheader("Facets")
    cols = st.columns(len(facets))
    for col, (name, pairs) in zip(cols, facets.items()):
        with col:
            st.markdown(f"**{name}**")
            for key, count in pairs[:8]:
                st.markdown(f"- {key} · {count:,}")


def _render_trends(es, filters: Filters) -> None:
    st.subheader("Publication trends")
    by = st.selectbox("Break down by", ["groups", "categories"], index=0,
                      key="trend_by")
    try:
        data = trends(es, filters=filters, by=by, top=8)
    except Exception as exc:
        st.info(f"Trends unavailable: {exc}")
        return
    years = data.get("years", [])
    series = data.get("series", {})
    if not years or not series:
        st.info("No trend data for the current filters.")
        return
    import pandas as pd  # streamlit dependency

    df = pd.DataFrame(series, index=years)
    df.index.name = "year"
    st.line_chart(df)


# --- main -------------------------------------------------------------------


def main() -> None:
    st.title("🔎 ScholarSearch")
    st.caption("arXiv search over a 3-node Elasticsearch cluster — keyword, vector, and hybrid.")

    es = _client()
    if not _ping(es):
        st.error(
            "No Elasticsearch cluster reachable. Start the cluster and build the "
            "`papers` alias (es/setup.py, T04), then reload."
        )
        st.stop()

    filters = _sidebar_filters()

    top = st.container()
    with top:
        mode = st.radio("Mode", MODES, horizontal=True,
                        help="keyword = BM25 · vector = kNN on embeddings · "
                             "hybrid = both fused with RRF")
        query = st.text_input("Search", key="query",
                              placeholder="e.g. llm hallucination, graph neural network")

    _autocomplete(es, query)
    _render_related(es)

    if not query.strip():
        st.info("Type a query above to search. The sidebar filters narrow every mode.")
        return

    try:
        resp = search(es, query, mode=mode, filters=filters, size=PAGE_SIZE)
    except Exception as exc:
        st.error(f"Search failed: {exc}")
        return

    _remember_facets(resp)
    st.caption(f"{resp.total:,} hits · {resp.took_ms:.0f} ms · mode **{mode}**")

    left, right = st.columns([3, 2])
    with left:
        if not resp.hits:
            st.info("No results. Loosen the filters or try another query.")
        for i, hit in enumerate(resp.hits, start=1):
            _render_hit(es, hit, i)
    with right:
        _render_facets(resp)
        _render_trends(es, filters)


if __name__ == "__main__":
    main()
