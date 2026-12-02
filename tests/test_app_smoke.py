"""Smoke test for the Streamlit app (T17). No cluster, no Streamlit server.

Uses ``streamlit.testing.v1.AppTest`` to run ``app/streamlit_app.py`` headless.
The app reaches the cluster only through the ``scholarsearch.search`` contract,
so we monkeypatch those functions (and the client factory) at their source
modules *before* the script runs — the app's ``from ... import name`` then binds
to our fakes. This proves the five-query demo renders end to end without a live
Elasticsearch.
"""

from __future__ import annotations

import pytest

pytest.importorskip("streamlit")
pytest.importorskip("pandas")

from streamlit.testing.v1 import AppTest  # noqa: E402

from scholarsearch.models import Filters, Hit, SearchResponse  # noqa: E402

APP = "app/streamlit_app.py"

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
    monkeypatch.setattr("scholarsearch.config.get_client", lambda *a, **k: _FakeES())
    monkeypatch.setattr("scholarsearch.config.get_settings", lambda *a, **k: object())
    monkeypatch.setattr("scholarsearch.search.search",
                        lambda es, q, mode, filters, size=10: _fake_response(q))
    monkeypatch.setattr("scholarsearch.search.autocomplete.suggest",
                        lambda es, prefix, size=5, **k: [])
    monkeypatch.setattr("scholarsearch.search.related.related",
                        lambda es, arxiv_id, size=10, **k: _fake_response(arxiv_id))
    monkeypatch.setattr(
        "scholarsearch.search.facets.trends",
        lambda es, filters=None, by="groups", top=8, **k: {
            "years": [2022, 2023, 2024],
            "total": [100, 200, 300],
            "series": {"cs": [60, 120, 180], "math": [40, 80, 120]},
        },
    )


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
