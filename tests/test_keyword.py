"""Keyword search tests (T08). Pure query-building + response parsing; a fake
ES client stands in for the cluster, so no Docker is needed."""

from scholarsearch.models import Filters, SearchResponse
from scholarsearch.search._common import parse_response
from scholarsearch.search.keyword import build_keyword_query, keyword_search


class FakeES:
    """Records the search call and returns a canned response."""

    def __init__(self, response):
        self.response = response
        self.last_call = None

    def search(self, index=None, **kwargs):
        self.last_call = {"index": index, **kwargs}
        return self.response


# --- query building (DESIGN §7.1) ---


def test_multi_match_fields_and_boosts():
    body = build_keyword_query("attention", Filters(), size=10)
    mm = body["query"]["bool"]["must"][0]["multi_match"]
    assert mm["fields"] == ["title^3", "abstract", "authors^2"]
    assert mm["fuzziness"] == "AUTO" and mm["prefix_length"] == 1
    assert mm["query"] == "attention"


def test_should_has_phrase_and_exact_title_boosts():
    body = build_keyword_query("bert", Filters())
    should = body["query"]["bool"]["should"]
    assert should[0]["match_phrase"]["title"]["slop"] == 2
    assert should[0]["match_phrase"]["title"]["boost"] == 2
    assert should[1]["match"]["title.exact"]["boost"] == 1


def test_filters_go_into_filter_context():
    f = Filters(groups=["cs"], year_from=2020, only_embedded=True)
    body = build_keyword_query("llm", f)
    assert body["query"]["bool"]["filter"] == [
        {"terms": {"groups": ["cs"]}},
        {"range": {"year": {"gte": 2020}}},
        {"term": {"has_embedding": True}},
    ]


def test_highlight_and_size():
    body = build_keyword_query("rl", Filters(), size=25)
    assert body["size"] == 25
    assert body["highlight"]["fields"]["abstract"]["number_of_fragments"] == 2
    assert "title" in body["highlight"]["fields"]


# --- response parsing ---


SAMPLE_RESP = {
    "took": 7,
    "hits": {
        "total": {"value": 42, "relation": "eq"},
        "hits": [
            {
                "_id": "2310.06825",
                "_score": 12.3,
                "_source": {
                    "arxiv_id": "2310.06825",
                    "title": "Mistral 7B",
                    "authors": ["Albert Q. Jiang", "Alexandre Sablayrolles"],
                    "year": 2023,
                    "primary_category": "cs.CL",
                },
                "highlight": {"abstract": ["a 7-billion parameter <em>language</em> model"]},
            }
        ],
    },
}


def test_parse_response_maps_fields_and_snippet():
    r = parse_response(SAMPLE_RESP)
    assert isinstance(r, SearchResponse)
    assert r.total == 42 and r.took_ms == 7.0
    hit = r.hits[0]
    assert hit.arxiv_id == "2310.06825"
    assert hit.score == 12.3
    assert hit.title == "Mistral 7B"
    assert hit.year == 2023 and hit.primary_category == "cs.CL"
    assert "language" in hit.snippet


def test_keyword_search_wires_query_to_client():
    es = FakeES(SAMPLE_RESP)
    r = keyword_search(es, "mistral", Filters(groups=["cs"]), size=5)
    # it searched the alias with our built body
    assert es.last_call["size"] == 5
    assert es.last_call["query"]["bool"]["filter"] == [{"terms": {"groups": ["cs"]}}]
    assert r.hits[0].arxiv_id == "2310.06825"
