"""ScholarSearch: hybrid keyword + semantic search for arXiv papers.

The shared contract (T06) lives in:
  - ``scholarsearch.config``  : settings from ``.env`` and ``get_client()``
  - ``scholarsearch.models``  : ``Filters``, ``Hit``, ``SearchResponse`` dataclasses
  - ``scholarsearch.search``  : the single ``search()`` entry point

Importing this package does not import the Elasticsearch client; that happens
lazily inside ``config.get_client()`` and the per-mode search modules, so the
pure dataclasses and filter builder can be used (and tested) without a cluster.
"""

__version__ = "0.1.0"

from scholarsearch.models import Filters, Hit, SearchResponse

__all__ = ["Filters", "Hit", "SearchResponse", "__version__"]
