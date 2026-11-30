"""Analyzer and synonym tests (T05).

These exercise the live analyzers via the ``_analyze`` API against the index
built by T04 (DESIGN.md §4.1). They need a running cluster with the `papers`
alias and the `cs-synonyms` set loaded; when none is reachable — or the
`scholarsearch` package (T06) is not installed — they skip, so the suite stays
green on a laptop without Docker up.

Run against a live cluster:  python -m pytest tests/test_analyzers.py
"""

from __future__ import annotations

import os

import pytest

ALIAS = os.environ.get("ES_INDEX_ALIAS", "papers")


@pytest.fixture(scope="module")
def es():
    # Prefer the shared client factory (T06); fall back to skipping if the
    # package or the cluster is not available.
    try:
        from scholarsearch.config import get_client, get_settings
    except Exception as exc:  # pragma: no cover - package not installed yet
        pytest.skip(f"scholarsearch package unavailable: {exc}")
    try:
        client = get_client(get_settings())
        if not client.ping():
            pytest.skip("no Elasticsearch cluster reachable")
        if not client.indices.exists_alias(name=ALIAS):
            pytest.skip(f"alias {ALIAS!r} not found (run es/setup.py, T04)")
    except Exception as exc:  # TLS, auth, connection, etc.
        pytest.skip(f"no Elasticsearch cluster: {exc}")
    return client


def analyze(es, analyzer: str, text: str) -> list[str]:
    resp = es.indices.analyze(index=ALIAS, analyzer=analyzer, text=text)
    return [t["token"] for t in resp["tokens"]]


# --- synonyms: a query acronym must reach a document written out in full ---


@pytest.mark.parametrize(
    "acronym, phrase",
    [
        ("LLM hallucination", "large language models"),
        ("CNN for images", "convolutional neural network"),
        ("RL agent", "reinforcement learning"),
    ],
)
def test_acronym_query_overlaps_full_phrase_document(es, acronym, phrase):
    # Document side uses the index analyzer (no synonyms); query side expands.
    doc_tokens = set(analyze(es, "en_index", phrase))
    query_tokens = set(analyze(es, "en_search", acronym))
    assert doc_tokens & query_tokens, (
        f"{acronym!r} (query) shares no token with {phrase!r} (doc): "
        f"{query_tokens} vs {doc_tokens}"
    )


def test_synonym_expansion_is_bidirectional(es):
    # The acronym itself survives on both sides of the comma-equivalent rule.
    assert "llm" in analyze(es, "en_search", "large language model")
    assert "llm" in analyze(es, "en_search", "LLM")


# --- English analyzer behaviour ---


def test_possessive_is_stripped(es):
    tokens = analyze(es, "en_index", "transformer's attention")
    assert not any(t.endswith("'s") for t in tokens)
    assert "transform" in tokens  # english stemmer


def test_plural_and_singular_stem_alike(es):
    assert analyze(es, "en_index", "networks") == analyze(es, "en_index", "network")


def test_stop_words_removed(es):
    tokens = analyze(es, "en_index", "the model of attention")
    assert "the" not in tokens and "of" not in tokens
    # content words survive (in stemmed form: the English stemmer turns "attention" into "attent")
    assert tokens == analyze(es, "en_index", "model attention")


# --- name analyzer: asciifolding, no stemming ---


def test_name_asciifolding(es):
    assert analyze(es, "name", "Schrödinger") == analyze(es, "name", "Schrodinger")
    assert analyze(es, "name", "Schrödinger") == ["schrodinger"]
