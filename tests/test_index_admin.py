"""Tests for the index templates and bootstrap order (T04).

Offline tests use a fake client that records calls. The ``live`` tests run
against a real cluster and skip when none is reachable.
"""

from __future__ import annotations

import pytest

from scholarsearch.ingest import index_admin as ia

# DESIGN.md §3.2 field list: the schema contract.
DESIGN_FIELDS = {
    "arxiv_id", "title", "title_suggest", "abstract", "authors", "categories",
    "primary_category", "archives", "groups", "published", "updated", "year",
    "version_count", "doi", "journal_ref", "comments", "license", "has_embedding",
    "embedding",
}


# ---------------------------------------------------------------- templates

def test_mapping_matches_design_contract():
    props = ia.load_json("scholar-mappings.json")["template"]["mappings"]["properties"]
    assert set(props) == DESIGN_FIELDS


def test_mapping_is_strict():
    assert ia.load_json("scholar-mappings.json")["template"]["mappings"]["dynamic"] == "strict"


def test_vector_field_pinned_to_int8_hnsw_dot_product():
    emb = ia.load_json("scholar-mappings.json")["template"]["mappings"]["properties"]["embedding"]
    assert emb["dims"] == 384
    assert emb["similarity"] == "dot_product"
    assert emb["index_options"]["type"] == "int8_hnsw"  # explicit: default changed across 9.x


def test_synonyms_only_in_search_analyzer():
    analysis = ia.load_json("scholar-settings.json")["template"]["settings"]["analysis"]
    assert "cs_synonyms" in analysis["analyzer"]["en_search"]["filter"]
    assert "cs_synonyms" not in analysis["analyzer"]["en_index"]["filter"]
    f = analysis["filter"]["cs_synonyms"]
    assert f["type"] == "synonym_graph" and f["updateable"] is True and f["synonyms_set"] == ia.SYNONYM_SET
    # synonyms run after stop words and before the stemmer (DESIGN.md §4.1)
    chain = analysis["analyzer"]["en_search"]["filter"]
    assert chain.index("english_stop") < chain.index("cs_synonyms") < chain.index("english_stemmer")


def test_text_fields_use_index_and_search_analyzers():
    props = ia.load_json("scholar-mappings.json")["template"]["mappings"]["properties"]
    for f in ("title", "abstract"):
        assert props[f]["analyzer"] == "en_index" and props[f]["search_analyzer"] == "en_search"


@pytest.mark.parametrize("name,pattern", [("papers", "papers-*"), ("bench", "bench-*")])
def test_index_templates_compose_both_components(name, pattern):
    t = ia.load_json(f"{name}.index-template.json")
    assert t["index_patterns"] == [pattern]
    assert t["composed_of"] == list(ia.COMPONENT_TEMPLATES)


def test_papers_template_three_primaries_one_replica():
    s = ia.load_json("papers.index-template.json")["template"]["settings"]
    assert (s["number_of_shards"], s["number_of_replicas"]) == (3, 1)


# ---------------------------------------------------------------- synonyms parsing

def test_parse_synonyms_skips_comments_and_blanks():
    rules = ia.parse_synonyms("# header\n\nllm, large language model\n  rag, retrieval augmented generation  \n")
    assert rules == [
        {"id": "llm", "synonyms": "llm, large language model"},
        {"id": "rag", "synonyms": "rag, retrieval augmented generation"},
    ]


def test_parse_synonyms_dedupes_ids_and_keeps_explicit_mappings():
    rules = ia.parse_synonyms("gan, generative adversarial network\ngan => gan\nc#, csharp\n")
    assert [r["id"] for r in rules] == ["gan", "gan-2", "c"]
    assert rules[1]["synonyms"] == "gan => gan"


def test_repo_synonym_file_parses():
    if not ia.SYNONYMS_FILE.exists():
        pytest.skip("es/synonyms/cs-synonyms.txt not present (T05)")
    rules = ia.parse_synonyms(ia.SYNONYMS_FILE.read_text(encoding="utf-8"))
    assert len(rules) >= 20
    assert len({r["id"] for r in rules}) == len(rules)


# ---------------------------------------------------------------- bootstrap order (fake client)

class _NS:
    def __init__(self, log, prefix, handlers=None):
        self._log, self._prefix, self._handlers = log, prefix, handlers or {}

    def __getattr__(self, name):
        def call(**kw):
            self._log.append((f"{self._prefix}.{name}", kw))
            h = self._handlers.get(name)
            return h(**kw) if h else {}
        return call


class FakeES:
    def __init__(self, existing_alias_targets=()):
        self.log: list = []
        self.aliases = list(existing_alias_targets)
        self.synonyms = _NS(self.log, "synonyms")
        self.cluster = _NS(self.log, "cluster")
        self.indices = _NS(self.log, "indices", {
            "exists_alias": lambda **kw: bool(self.aliases),
            "get_alias": lambda **kw: {i: {} for i in self.aliases},
            "get": lambda **kw: {i: {} for i in self.aliases},
            "update_aliases": self._update_aliases,
        })

    def _update_aliases(self, actions):
        for a in actions:
            if "remove" in a:
                self.aliases.remove(a["remove"]["index"])
            else:
                self.aliases.append(a["add"]["index"])
        return {}

    def calls(self):
        return [c for c, _ in self.log]


def test_bootstrap_order_on_empty_cluster(tmp_path):
    syn = tmp_path / "s.txt"
    syn.write_text("llm, large language model\n")
    es = FakeES()
    out = ia.bootstrap(es, synonyms_path=syn)
    calls = es.calls()
    assert calls.index("synonyms.put_synonym") < calls.index("cluster.put_component_template")
    assert calls.index("cluster.put_component_template") < calls.index("indices.put_index_template")
    assert calls.index("indices.put_index_template") < calls.index("indices.create")
    assert out["created_index"] == "papers-v1"
    assert es.aliases == ["papers-v1"]


def test_bootstrap_is_idempotent_when_alias_exists(tmp_path):
    syn = tmp_path / "s.txt"
    syn.write_text("llm, large language model\n")
    es = FakeES(existing_alias_targets=["papers-v2"])
    out = ia.bootstrap(es, synonyms_path=syn)
    assert out["created_index"] is None
    assert "indices.create" not in es.calls()


def test_swap_alias_is_one_atomic_call():
    es = FakeES(existing_alias_targets=["papers-v1"])
    old = ia.swap_alias(es, "papers-v2")
    assert old == ["papers-v1"] and es.aliases == ["papers-v2"]
    assert es.calls().count("indices.update_aliases") == 1


# ---------------------------------------------------------------- live cluster

@pytest.fixture(scope="module")
def live_es():
    try:
        from scholarsearch.config import get_client
        es = get_client()
        if not es.ping():
            pytest.skip("no Elasticsearch cluster reachable")
    except Exception as exc:
        pytest.skip(f"no Elasticsearch cluster: {exc}")
    return es


def test_live_bootstrap_creates_alias_with_contract_mapping(live_es):
    ia.bootstrap(live_es)
    targets = ia.alias_targets(live_es)
    assert targets
    mapping = live_es.indices.get_mapping(index=targets[0])[targets[0]]["mappings"]
    assert set(mapping["properties"]) == DESIGN_FIELDS
    settings = live_es.indices.get_settings(index=targets[0])[targets[0]]["settings"]["index"]
    assert settings["number_of_shards"] == "3"


def test_live_strict_mapping_rejects_unknown_field(live_es):
    from elasticsearch import BadRequestError
    ia.bootstrap(live_es)
    with pytest.raises(BadRequestError):
        live_es.index(index=ia.DEFAULT_ALIAS, id="test-strict", document={"not_a_field": 1}, refresh=True)
