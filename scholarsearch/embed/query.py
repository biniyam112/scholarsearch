"""Query embedding (T12): one cached MiniLM model + ``embed_query``.

Vector and hybrid search (T14/T15) and the app all embed the user's query here,
so queries use exactly the same model and normalization as the documents
(DESIGN.md §3.4, §6.3). The model is loaded lazily and cached for the process.
"""

from __future__ import annotations

from functools import lru_cache

from scholarsearch.config import get_settings


@lru_cache(maxsize=1)
def get_model():
    """Load and cache the sentence-transformers model named in config."""
    from sentence_transformers import SentenceTransformer  # lazy, heavy

    return SentenceTransformer(get_settings().embedding_model)


def embed_query(text: str) -> list[float]:
    """Return the L2-normalized 384-d embedding of ``text`` as a plain list.

    A plain ``list[float]`` is what the kNN ``query_vector`` needs (DESIGN §7.2),
    and it is JSON-serializable for the search request.
    """
    vec = get_model().encode(text, normalize_embeddings=True)
    return [float(x) for x in vec]
