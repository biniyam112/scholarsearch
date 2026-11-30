"""The search() dispatch contract (T06). No cluster required.

All three modes are now implemented (keyword T08, vector T14, hybrid T15); each
mode's dispatch is covered in its own test module (test_keyword / test_vector /
test_hybrid), which monkeypatch the embedder where needed. Here we check that a
known mode routes to its implementation and that an unknown mode is a ValueError.
"""

import pytest

from scholarsearch.models import Filters, SearchResponse
from scholarsearch.search import search


class _FakeES:
    def search(self, index=None, **kwargs):
        return {"took": 1, "hits": {"total": {"value": 0}, "hits": []}}


def test_keyword_mode_dispatches_to_implementation():
    r = search(es=_FakeES(), q="llm", mode="keyword", filters=Filters())
    assert isinstance(r, SearchResponse) and r.total == 0


def test_unknown_mode_raises_value_error():
    with pytest.raises(ValueError):
        search(es=None, q="x", mode="semantic", filters=Filters())
