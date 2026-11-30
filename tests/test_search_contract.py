"""The search() dispatch contract (T06). No cluster required.

The three modes are stubs until T08/T14/T15, so dispatch is checked by the
error each raises; an unknown mode is a ValueError.
"""

import pytest

from scholarsearch.models import Filters
from scholarsearch.search import search


@pytest.mark.parametrize(
    "mode, task",
    [("keyword", "T08"), ("vector", "T14"), ("hybrid", "T15")],
)
def test_known_modes_dispatch_to_their_stub(mode, task):
    with pytest.raises(NotImplementedError) as exc:
        search(es=None, q="llm hallucination", mode=mode, filters=Filters())
    assert task in str(exc.value)


def test_unknown_mode_raises_value_error():
    with pytest.raises(ValueError):
        search(es=None, q="x", mode="semantic", filters=Filters())
