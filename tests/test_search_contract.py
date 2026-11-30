"""The search() dispatch contract (T06). No cluster required.

Keyword is implemented (T08); vector/hybrid are still stubs (T14/T15), so
dispatch for those is checked by the NotImplementedError each raises. An unknown
mode is a ValueError.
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


@pytest.mark.parametrize("mode, task", [("vector", "T14"), ("hybrid", "T15")])
def test_stub_modes_dispatch_to_their_stub(mode, task):
    with pytest.raises(NotImplementedError) as exc:
        search(es=None, q="llm hallucination", mode=mode, filters=Filters())
    assert task in str(exc.value)


def test_unknown_mode_raises_value_error():
    with pytest.raises(ValueError):
        search(es=None, q="x", mode="semantic", filters=Filters())
