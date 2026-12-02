"""Smoke test for the Streamlit app (T17). No cluster, no Streamlit server.

Uses ``streamlit.testing.v1.AppTest`` to run ``app/streamlit_app.py`` headless.
The app reaches the cluster only through the ``scholarsearch.search`` contract,
so we monkeypatch those functions (and the client factory) at their source
modules *before* the script runs — the app's ``from ... import name`` then binds
to our fakes. This proves the five-query demo renders end to end without a live
Elasticsearch.
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("streamlit")
pytest.importorskip("pandas")

from streamlit.testing.v1 import AppTest  # noqa: E402

from scholarsearch.models import Filters, Hit, SearchResponse  # noqa: E402

# absolute: newer Streamlit resolves a relative path against this file, older ones against the cwd
APP = str(Path(__file__).resolve().parents[1] / "app" / "streamlit_app.py")

QUERIES = ["llm hallucination", "graph neural network", "diffusion models",
           "reinforcement learning", "transformer attention"]


class _FakeES:
    def ping(self):
        return True


def _fake_response(q: str) -> SearchResponse:
    hits = [
        Hit(arxiv_id=f"2401.{i:05d}", score=1.0 - i * 0.1, title=f"{q} paper {i}",
            authors=["Ada Lovelace", "Alan Turing"], year=2020 + i,
            primary_category="cs.LG", snippet=f"…about <em>{q}</em>…")
        for i in range(3)
    ]
    facets = {
        "groups": [("cs", 1200), ("math", 300)],
        "categories": [("cs.LG", 800), ("cs.CL", 400)],
        "year": [("2023", 500), ("2024", 700)],
    }
    return SearchResponse(hits=hits, total=42, took_ms=12.0, facets=facets)


@pytest.fixture
def patched(monkeypatch):
    """Patch the contract at its source modules so the app binds the fakes."""
    import streamlit as st

    st.cache_data.clear()  # the app caches the category list across sessions; tests must not share it
    monkeypatch.setattr("scholarsearch.config.get_client", lambda *a, **k: _FakeES())
    monkeypatch.setattr("scholarsearch.config.get_settings", lambda *a, **k: object())
    monkeypatch.setattr("scholarsearch.search.search",
                        lambda es, q, mode, filters, size=10: _fake_response(q))
    monkeypatch.setattr("scholarsearch.search.autocomplete.suggest",
                        lambda es, prefix, size=5, **k: [])
    monkeypatch.setattr("scholarsearch.search.related.related",
                        lambda es, arxiv_id, size=10, **k: _fake_response(arxiv_id))
    from scholarsearch.search.facets import TREND_FIELDS

    def _trends(es, filters=None, by="groups", top=8, **k):
        if by not in TREND_FIELDS:  # the real function raises ValueError, so the fake must too
            raise ValueError(f"by must be one of {sorted(TREND_FIELDS)}")
        return {
            "years": [2022, 2023, 2024],
            "total": [100, 200, 300],
            "series": {"cs": [60, 120, 180], "math": [40, 80, 120]},
        }

    monkeypatch.setattr("scholarsearch.search.facets.trends", _trends)


def test_app_loads_without_cluster(patched):
    at = AppTest.from_file(APP).run(timeout=30)
    assert not at.exception
    # Empty query: the app invites a search rather than erroring.
    assert any("Type a query" in m.value for m in at.info)


def test_five_query_demo_runs_end_to_end(patched):
    at = AppTest.from_file(APP).run(timeout=30)
    assert not at.exception

    for q in QUERIES:
        at.text_input(key="query").set_value(q).run(timeout=30)
        assert not at.exception, f"query {q!r} raised: {at.exception}"
        # the hits block renders the result titles as markdown
        rendered = " ".join(m.value for m in at.markdown)
        assert f"{q} paper 0" in rendered, f"missing results for {q!r}"
        # facets and the hit count both made it onto the page
        assert any("42 hits" in c.value for c in at.caption)


def _use_response(monkeypatch, resp):
    monkeypatch.setattr("scholarsearch.search.search", lambda es, q, mode, filters, size=10: resp)


def test_untrusted_text_is_escaped_but_highlights_survive(patched, monkeypatch):
    """Titles, authors and snippets come from the index and are rendered as HTML, so they must be escaped."""
    evil = Hit(arxiv_id="2401.00009", score=1.0, title="<img src=x onerror=alert(1)> Attention $x^2$",
               authors=["<b>Eve</b>"], year=2024, primary_category="cs.LG",
               snippet="match <em>word</em> <script>alert(1)</script> $y$")
    _use_response(monkeypatch, SearchResponse(hits=[evil], total=1, took_ms=1.0, facets={}))
    at = AppTest.from_file(APP).run(timeout=30)
    at.text_input(key="query").set_value("attention").run(timeout=30)
    assert not at.exception
    rendered = " ".join(m.value for m in at.markdown)
    assert "<img" not in rendered and "<script" not in rendered and "<b>" not in rendered
    assert "&lt;img" in rendered and "<em>word</em>" in rendered      # the search highlight is kept
    assert "$" not in rendered.replace("&#36;", "")                    # no stray LaTeX delimiters


def test_hit_count_is_a_lower_bound_at_the_cap(patched, monkeypatch):
    base = _fake_response("q")
    _use_response(monkeypatch, SearchResponse(hits=base.hits, total=10_000, took_ms=5.0, facets=base.facets))
    at = AppTest.from_file(APP).run(timeout=30)
    at.text_input(key="query").set_value("bert").run(timeout=30)
    assert any("10,000+ hits" in c.value for c in at.caption)


def test_related_with_no_results_says_so(patched, monkeypatch):
    monkeypatch.setattr("scholarsearch.search.related.related",
                        lambda es, arxiv_id, size=10, **k: SearchResponse(hits=[], total=0, took_ms=1.0, facets={}))
    at = AppTest.from_file(APP).run(timeout=30)
    at.text_input(key="query").set_value("bert").run(timeout=30)
    at.button(key="rel_2401.00000_1").click().run(timeout=30)
    assert not at.exception
    assert any("No related papers" in c.value for c in at.sidebar.caption)


def test_empty_page_offers_examples(patched):
    at = AppTest.from_file(APP).run(timeout=30)
    labels = [b.label for b in at.button]
    assert "BERT" in labels and "LLM hallucination detection" in labels


def test_filters_have_options_before_the_first_search(patched):
    """Group and Category used to say 'No options to select' until a search had run."""
    at = AppTest.from_file(APP).run(timeout=30)
    assert not at.exception
    group_labels = list(at.sidebar.multiselect[0].options)
    assert "Computer Science (cs)" in group_labels and "Physics (physics)" in group_labels and len(group_labels) == 8
    category_labels = list(at.sidebar.multiselect[1].options)
    assert {"cs", "math"} <= set(category_labels)          # from the corpus-wide trends call, no query needed


def test_an_unreachable_trends_call_leaves_categories_empty_but_the_page_works(patched, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("cluster busy")

    monkeypatch.setattr("scholarsearch.search.facets.trends", boom)
    at = AppTest.from_file(APP).run(timeout=30)
    assert not at.exception                                # the seed is optional
    assert list(at.sidebar.multiselect[1].options) == []
    assert len(at.sidebar.multiselect[0].options) == 8     # groups come from the taxonomy, not the cluster


def test_every_trend_breakdown_in_the_menu_works(patched):
    """The menu once offered 'categories', which the contract rejects ('Trends unavailable')."""
    from scholarsearch.search.facets import TREND_FIELDS

    at = AppTest.from_file(APP).run(timeout=30)
    at.text_input(key="query").set_value("bert").run(timeout=30)
    box = at.selectbox(key="trend_by")
    assert set(box.options) == {"Group", "Category", "Archive"}      # labels, one per contract field
    for label in box.options:
        at.selectbox(key="trend_by").select(label).run(timeout=30)
        assert not at.exception
        assert not any("Trends unavailable" in i.value for i in at.info), f"{label} is not supported"
    assert len(TREND_FIELDS) == 3
