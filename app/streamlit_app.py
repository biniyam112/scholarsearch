"""ScholarSearch — Streamlit web app (T17, DESIGN.md §9).

A thin UI over the *frozen search contract* only. Everything on screen comes
from ``scholarsearch.search``:

* ``search(es, q, mode, filters, size)``  — keyword / vector / hybrid results
  (``SearchResponse.facets`` drives the facet panel),
* ``suggest(es, prefix, size)``           — search-as-you-type titles,
* ``related(es, arxiv_id, size)``         — "related papers" for one result,
* ``trends(es, filters, by, top)``        — the publication-trend chart.

There are **no raw Elasticsearch queries in this file** — the UI never talks to
the cluster except through those functions, so the contract stays the single
source of truth (DESIGN.md §6.2).

Look and feel: a light, classic-academic theme. Primary colour deep navy,
secondary colour burgundy, warm paper background, serif headings. The theme
lives in ``.streamlit/config.toml`` (widgets) and in the CSS below (layout);
both use the palette defined here.

Run it (from the repo root, so the theme file is found)::

    pip install -e .
    streamlit run app/streamlit_app.py

It needs a reachable cluster with the ``papers`` alias (es/setup.py, T04) and,
for vector/hybrid modes, the embedding model (downloaded on first use).
"""

from __future__ import annotations

import html
import inspect
from urllib.parse import quote

import streamlit as st

from scholarsearch.config import get_client, get_settings
from scholarsearch.models import Filters
from scholarsearch.search import search
from scholarsearch.search.autocomplete import suggest
from scholarsearch.search.facets import TREND_FIELDS, trends
from scholarsearch.search.related import related
from scholarsearch.taxonomy import GROUP_NAMES

MODES = ["keyword", "vector", "hybrid"]
MODE_LABELS = {"keyword": "Keyword", "vector": "Vector", "hybrid": "Hybrid"}
PAGE_SIZE = 10
SEED_CATEGORIES = 40  # categories offered in the Category filter before the first search
SPINNER_TEXT = {
    "keyword": "Searching…",
    "vector": "Searching… the first vector search loads the language model and can take a minute",
    "hybrid": "Searching… the first hybrid search loads the language model and can take a minute",
}
TOTAL_HITS_CAP = 10_000  # Elasticsearch stops counting here, so the number is a lower bound
ARXIV_ABS = "https://arxiv.org/abs/"

EXAMPLES = [
    ("BERT", "exact term"),
    ("making neural networks small enough to run on phones", "plain-language description"),
    ("LLM hallucination detection", "mixed"),
]
TREND_LABELS = {"groups": "Group", "primary_category": "Category", "archives": "Archive"}
FACET_LABELS = {"groups": "Group", "primary_category": "Category", "categories": "Category",
                "authors": "Authors", "year": "Year"}

# --- palette ----------------------------------------------------------------
NAVY = "#1B365D"       # primary
BURGUNDY = "#8C2D3A"   # secondary
PAPER = "#FBFAF7"
PANEL = "#F1EEE6"
CARD = "#FFFFFF"
INK = "#1F2933"
MUTED = "#5F6B7A"
RULE = "#D9D4C7"
MARK = "#FCEFC7"       # highlighter for matched words
SERIES = [NAVY, BURGUNDY, "#2F7F86", "#B7791F", "#5F6B7A", "#6B4E8A", "#6B7F3A", "#8A5A44"]
SERIF = '"Source Serif Pro", Georgia, "Iowan Old Style", "Palatino Linotype", Palatino, "Times New Roman", serif'
SANS = '-apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif'

_CSS = """
<style>
.stApp { background: @PAPER@; color: @INK@; font-family: @SANS@; }
.block-container { max-width: 1180px; padding-top: 2.2rem; }
h1, h2, h3, h4, [data-testid="stSidebar"] h2 { font-family: @SERIF@; color: @NAVY@; letter-spacing: -0.005em; }
header[data-testid="stHeader"] { background: @PAPER@; }
.stDeployButton, [data-testid="stAppDeployButton"] { display: none; }
footer { visibility: hidden; }

.ss-brand { position: relative; border-bottom: 1px solid @RULE@; padding-bottom: .95rem; margin-bottom: 1.3rem; }
.ss-brand:after { content: ""; position: absolute; left: 0; bottom: -2px; width: 72px; height: 3px; background: @BURGUNDY@; }
.ss-name { font-family: @SERIF@; font-size: 2.45rem; font-weight: 700; color: @NAVY@; line-height: 1.1; letter-spacing: -0.01em; }
.ss-tag { display: block; color: @MUTED@; font-size: 1.03rem; margin-top: .3rem; }

[data-testid="stSidebar"] { background: @PANEL@; border-right: 1px solid @RULE@; }
.stTextInput input, .stNumberInput input { background: #FFFFFF; border: 1px solid @RULE@; border-radius: 6px; }
.stTextInput input { font-size: 1.1rem; padding: .75rem .9rem; }
.stTextInput input:focus, .stNumberInput input:focus { border-color: @NAVY@; box-shadow: 0 0 0 1px @NAVY@; }
.stButton > button { background: #FFFFFF; color: @NAVY@; border: 1px solid @RULE@; border-radius: 6px; font-weight: 500; }
.stButton > button:hover { border-color: @NAVY@; color: @NAVY@; background: @PAPER@; }
[data-testid="stAlert"]:has([data-testid="stAlertContentInfo"]) { background: @PANEL@; border: 1px solid @RULE@; border-left: 3px solid @NAVY@; border-radius: 6px; }
[data-testid="stAlertContainer"]:has([data-testid="stAlertContentInfo"]) { background: transparent; }
[data-testid="stAlertContentInfo"], [data-testid="stAlertContentInfo"] * { color: @INK@; }
[data-testid="stAlertContainer"]:has([data-testid="stAlertContentInfo"]) svg { fill: @NAVY@; color: @NAVY@; }
[data-testid="stCaptionContainer"] { color: @MUTED@; }
[data-testid="stVerticalBlockBorderWrapper"] { background: @CARD@; border-color: @RULE@; border-radius: 8px; }

.ss-hit { display: flex; gap: .95rem; }
.ss-rank { font-family: @SERIF@; font-weight: 700; font-size: 1.15rem; color: @BURGUNDY@; min-width: 1.5rem; padding-top: .05rem; }
.ss-title { font-family: @SERIF@; font-size: 1.2rem; font-weight: 700; line-height: 1.3; color: @NAVY@; text-decoration: none; }
.ss-title:hover { text-decoration: underline; }
.ss-authors { font-size: .96rem; margin: .3rem 0 .15rem; color: @INK@; }
.ss-meta { display: flex; flex-wrap: wrap; align-items: center; gap: .6rem; color: @MUTED@; font-size: .84rem; margin: .2rem 0 .55rem; }
.ss-chip { color: @BURGUNDY@; border: 1px solid @BURGUNDY@; border-radius: 999px; padding: .04rem .6rem; font-size: .78rem; font-weight: 600; }
.ss-snippet { font-size: .97rem; line-height: 1.55; color: @INK@; }
.ss-snippet em { font-style: normal; font-weight: 600; background: @MARK@; border-radius: 2px; padding: 0 .12em; }

.ss-fname { font-family: @SERIF@; font-weight: 700; color: @NAVY@; font-size: 1rem; border-bottom: 1px solid @RULE@; margin: 1rem 0 .4rem; padding-bottom: .2rem; }
.ss-frow { position: relative; display: flex; justify-content: space-between; font-size: .9rem; padding: .2rem 0 .28rem; }
.ss-fkey { color: @INK@; }
.ss-fcount { color: @MUTED@; font-variant-numeric: tabular-nums; }
.ss-fbar { position: absolute; left: 0; bottom: 0; height: 2px; background: @NAVY@; opacity: .35; }

.ss-related { font-size: .92rem; margin: .5rem 0 .7rem; line-height: 1.35; }
.ss-related a { color: @NAVY@; text-decoration: none; font-weight: 600; }
.ss-related a:hover { text-decoration: underline; }
.ss-foot { color: @MUTED@; font-size: .8rem; border-top: 1px solid @RULE@; margin-top: 2.2rem; padding-top: .8rem; }
</style>
"""


def _css() -> str:
    out = _CSS
    for token, value in {"PAPER": PAPER, "PANEL": PANEL, "CARD": CARD, "INK": INK, "MUTED": MUTED, "RULE": RULE,
                         "NAVY": NAVY, "BURGUNDY": BURGUNDY, "MARK": MARK, "SERIF": SERIF, "SANS": SANS}.items():
        out = out.replace(f"@{token}@", value)
    return out


st.set_page_config(page_title="ScholarSearch", page_icon="📖", layout="wide")


# --- text safety ------------------------------------------------------------
# Titles, authors and highlighted abstracts come from the index and are rendered
# as HTML below, so everything is escaped. `$` is escaped too, otherwise
# Markdown would try to typeset LaTeX fragments found in abstracts.


def _esc(value) -> str:
    return html.escape("" if value is None else str(value), quote=True).replace("$", "&#36;")


def _safe_snippet(snippet: str) -> str:
    """Escape a highlighted snippet but keep the <em>…</em> marks the search adds."""
    return _esc(snippet).replace("&lt;em&gt;", "<em>").replace("&lt;/em&gt;", "</em>")


def _abs_link(arxiv_id: str) -> str:
    return html.escape(ARXIV_ABS + quote(str(arxiv_id), safe="/."), quote=True)


def _count_label(total: int) -> str:
    """The index counts hits only up to TOTAL_HITS_CAP, so show a lower bound there."""
    return f"{TOTAL_HITS_CAP:,}+ hits" if total >= TOTAL_HITS_CAP else f"{total:,} hits"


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


def _merged(seed: list[str], extra: list[str]) -> list[str]:
    """Seeded options first, then anything the searches have turned up since."""
    return list(seed) + [v for v in extra if v not in seed]


@st.cache_data(ttl=3600, show_spinner=False)
def _top_categories(_es, n: int) -> list[str]:
    """Corpus-wide top categories (the contract's `trends`, no query). Cached for every session, so only the
    first visit pays for it; an exception is not cached."""
    data = trends(_es, filters=Filters(), by="primary_category", top=n)
    return list(data.get("series", {}))


def _seed_categories(es) -> list[str]:
    """Options for the Category filter before the first search. A failure leaves the list empty, and is not
    retried in this session, so a slow cluster does not slow down every click."""
    if st.session_state.get("seed_failed"):
        return []
    try:
        return _top_categories(es, SEED_CATEGORIES)
    except Exception:
        st.session_state["seed_failed"] = True
        return []


def _set_query(text: str) -> None:
    """Button callback: runs before the text input is created on the next rerun."""
    st.session_state["query"] = text


def _open_related(arxiv_id: str, title: str) -> None:
    """Button callback. Setting this inside the page run would be too late: the Related panel is drawn
    before the results, so it would only appear after the next interaction."""
    st.session_state["related_to"] = arxiv_id
    st.session_state["related_title"] = title


def _stretch(widget) -> dict:
    """Full-width option under its current name (`width="stretch"`), or the old one on older Streamlit."""
    if "width" in inspect.signature(widget).parameters:
        return {"width": "stretch"}
    return {"use_container_width": True}


# --- sidebar: filters -------------------------------------------------------


def _sidebar_filters(es) -> Filters:
    st.sidebar.header("Filters")

    groups = st.sidebar.multiselect(
        "Group", options=_merged(list(GROUP_NAMES), _facet_options("groups")),
        format_func=lambda g: f"{GROUP_NAMES[g]} ({g})" if g in GROUP_NAMES else g,
        help="arXiv top-level group: Computer Science, Mathematics, Physics, and so on.",
    )
    categories = st.sidebar.multiselect(
        "Category",
        options=_merged(_seed_categories(es), _facet_options("categories") or _facet_options("primary_category")),
        help="Fine-grained arXiv category (cs.LG, math.CO, …). The most common ones are listed; "
             "others appear once a search finds them.",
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


# --- search box, mode, autocomplete ----------------------------------------


def _mode_picker() -> str:
    if hasattr(st, "segmented_control"):
        choice = st.segmented_control(
            "Mode", MODES, default=MODES[0], selection_mode="single", key="mode",
            format_func=MODE_LABELS.get, label_visibility="collapsed",
        )
        mode = choice or MODES[0]  # clicking the selected segment clears it: fall back to keyword
    else:  # older Streamlit
        mode = st.radio("Mode", MODES, horizontal=True, format_func=MODE_LABELS.get,
                        label_visibility="collapsed")
    st.caption("**Keyword**: BM25 over title and abstract · **Vector**: nearest neighbours of the query's meaning · "
               "**Hybrid**: both, fused with reciprocal rank fusion")
    return mode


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
    # Streamlit reruns on Enter, not per keystroke, so these always sit next to the results: keep them folded
    # instead of letting five full-width buttons push the results below the fold.
    with st.expander(f"Suggested titles ({len(hits)})", expanded=False):
        for s in hits:
            label = s.title if s.year is None else f"{s.title}  ·  {s.year}"
            st.button(label, key=f"sg_{s.arxiv_id}", on_click=_set_query, args=(s.title,), **_stretch(st.button))


def _examples() -> None:
    st.caption("Try an example")
    cols = st.columns(len(EXAMPLES))
    for col, (text, kind) in zip(cols, EXAMPLES):
        with col:
            st.button(text, key=f"ex_{kind}", on_click=_set_query, args=(text,), **_stretch(st.button))
            st.caption(kind)


# --- result rendering -------------------------------------------------------


def _hit_html(hit, rank: int) -> str:
    names = list(hit.authors)
    shown = ", ".join(names[:6]) + (f" and {len(names) - 6} more" if len(names) > 6 else "")
    parts = [
        '<div class="ss-hit"><div class="ss-rank">', str(rank), '</div><div class="ss-body">',
        f'<a class="ss-title" href="{_abs_link(hit.arxiv_id)}" target="_blank" rel="noopener noreferrer">{_esc(hit.title)}</a>',
    ]
    if shown:
        parts.append(f'<div class="ss-authors">{_esc(shown)}</div>')
    parts.append(
        f'<div class="ss-meta"><span class="ss-chip">{_esc(hit.primary_category)}</span>'
        f"<span>{_esc(hit.year)}</span><span>arXiv:{_esc(hit.arxiv_id)}</span>"
        f"<span>score {hit.score:.3f}</span></div>"
    )
    if hit.snippet:
        parts.append(f'<div class="ss-snippet">{_safe_snippet(hit.snippet)}</div>')
    parts.append("</div></div>")
    return "".join(parts)


def _render_hit(es, hit, rank: int) -> None:
    with st.container(border=True):
        st.markdown(_hit_html(hit, rank), unsafe_allow_html=True)
        st.button("Related papers", key=f"rel_{hit.arxiv_id}_{rank}", on_click=_open_related,
                  args=(hit.arxiv_id, hit.title))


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
        if resp is not None and not resp.hits:
            st.caption("No related papers found for this paper.")
        elif resp is not None:
            for h in resp.hits:
                st.markdown(
                    f'<div class="ss-related"><a href="{_abs_link(h.arxiv_id)}" target="_blank" '
                    f'rel="noopener noreferrer">{_esc(h.title)}</a><br>'
                    f'<span class="ss-chip">{_esc(h.primary_category)}</span> {_esc(h.year)}</div>',
                    unsafe_allow_html=True,
                )
        if st.button("Clear related"):
            st.session_state.pop("related_to", None)
            st.rerun()


# --- facets + trend chart ---------------------------------------------------


def _render_facets(resp) -> None:
    facets = resp.facets or {}
    if not facets:
        return
    st.subheader("Facets")
    for name, pairs in facets.items():
        if name == "year":  # most recent years first; the oldest eight are not what a reader wants
            rows = sorted(pairs, key=lambda p: str(p[0]), reverse=True)[:8]
        else:
            rows = list(pairs)[:8]
        top = max((count for _key, count in rows), default=1) or 1
        body = "".join(
            f'<div class="ss-frow"><span class="ss-fkey">{_esc(key)}</span>'
            f'<span class="ss-fcount">{count:,}</span>'
            f'<div class="ss-fbar" style="width:{max(2, round(100 * count / top))}%"></div></div>'
            for key, count in rows
        )
        st.markdown(f'<div class="ss-fname">{_esc(FACET_LABELS.get(name, name))}</div>{body}',
                    unsafe_allow_html=True)


def _trend_chart(years, series):
    import altair as alt  # installed with streamlit
    import pandas as pd

    df = pd.DataFrame(series, index=years)
    df.index.name = "year"
    long = df.reset_index().melt("year", var_name="series", value_name="papers")
    names = list(series)
    chart = (
        alt.Chart(long)
        .mark_line(strokeWidth=2.2)
        .encode(
            x=alt.X("year:Q", scale=alt.Scale(zero=False, nice=False),
                    axis=alt.Axis(format="d", title=None, tickMinStep=1)),  # "1990", not "1,990"
            y=alt.Y("papers:Q", axis=alt.Axis(format="~s", title="Papers per year")),
            color=alt.Color("series:N", legend=alt.Legend(orient="bottom", title=None, columns=4),
                            scale=alt.Scale(domain=names, range=SERIES[: len(names)])),
            tooltip=[alt.Tooltip("year:Q", format="d"), "series:N", alt.Tooltip("papers:Q", format=",")],
        )
        .properties(height=260)
        .configure_view(strokeWidth=0)
        .configure_axis(gridColor=RULE, domainColor=RULE, tickColor=RULE, labelColor=MUTED, titleColor=MUTED)
        .configure_legend(labelColor=INK)
    )
    return chart


def _render_trends(es, filters: Filters) -> None:
    st.subheader("Publication trends")
    by = st.selectbox("Break down by", list(TREND_FIELDS), index=0, key="trend_by",
                      format_func=lambda b: TREND_LABELS.get(b, b))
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
    st.altair_chart(_trend_chart(years, series), theme=None, **_stretch(st.altair_chart))


# --- main -------------------------------------------------------------------


def main() -> None:
    st.markdown(_css(), unsafe_allow_html=True)
    st.markdown(
        '<div class="ss-brand"><span class="ss-name">ScholarSearch</span>'
        '<span class="ss-tag">Search the arXiv literature by keyword, by meaning, or both</span></div>',
        unsafe_allow_html=True,
    )

    es = _client()
    if not _ping(es):
        st.error(
            "No Elasticsearch cluster reachable. Start the cluster and build the "
            "`papers` alias (es/setup.py, T04), then reload."
        )
        st.stop()

    filters = _sidebar_filters(es)

    mode = _mode_picker()
    query = st.text_input("Search", key="query", label_visibility="collapsed",
                          placeholder="Search papers, e.g. llm hallucination")

    _autocomplete(es, query)
    _render_related(es)

    if not query.strip():
        st.info("Type a query above to search. The sidebar filters narrow every mode.")
        _examples()
        return

    try:
        with st.spinner(SPINNER_TEXT[mode]):
            resp = search(es, query, mode=mode, filters=filters, size=PAGE_SIZE)
    except Exception as exc:
        st.error(f"Search failed: {exc}")
        return

    _remember_facets(resp)
    st.caption(f"{_count_label(resp.total)} · {resp.took_ms:.0f} ms · mode **{MODE_LABELS[mode]}**")

    left, right = st.columns([3, 2], gap="large")
    with left:
        if not resp.hits:
            st.info("No results. Loosen the filters or try another query.")
        for i, hit in enumerate(resp.hits, start=1):
            _render_hit(es, hit, i)
    with right:
        _render_facets(resp)
        _render_trends(es, filters)

    st.markdown('<div class="ss-foot">ScholarSearch · arXiv metadata · search runs on a three-node '
                'Elasticsearch cluster</div>', unsafe_allow_html=True)


if __name__ == "__main__":
    main()
