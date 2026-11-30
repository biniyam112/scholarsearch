"""Related-papers tests (T11). Query building + a fake ES client; no cluster."""

from scholarsearch.models import SearchResponse
from scholarsearch.search.related import build_related_query, related


class FakeES:
    def __init__(self, response):
        self.response = response
        self.last_call = None

    def search(self, index=None, **kwargs):
        self.last_call = {"index": index, **kwargs}
        return self.response


def test_mlt_query_shape_matches_design_7_6():
    body = build_related_query("2310.06825", size=10, index="papers")
    mlt = body["query"]["more_like_this"]
    assert mlt["fields"] == ["title", "abstract"]
    assert mlt["like"] == [{"_index": "papers", "_id": "2310.06825"}]
    assert mlt["min_term_freq"] == 1
    assert mlt["max_query_terms"] == 25
    assert mlt["min_doc_freq"] == 5
    assert body["size"] == 10


RESP = {
    "took": 4,
    "hits": {
        "total": {"value": 10},
        "hits": [
            {
                "_id": "2305.00001",
                "_score": 9.1,
                "_source": {
                    "arxiv_id": "2305.00001",
                    "title": "A related paper",
                    "authors": ["Some Author"],
                    "year": 2023,
                    "primary_category": "cs.LG",
                },
            }
        ],
    },
}


def test_related_runs_and_parses():
    es = FakeES(RESP)
    r = related(es, "2310.06825", size=10)
    assert isinstance(r, SearchResponse)
    assert es.last_call["query"]["more_like_this"]["like"][0]["_id"] == "2310.06825"
    assert r.hits[0].arxiv_id == "2305.00001"
    assert r.hits[0].primary_category == "cs.LG"
