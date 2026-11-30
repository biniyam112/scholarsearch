"""Embeddings for the ~300k CS subset (T12).

- ``embed.py``: batch-encode ``title + ". " + abstract`` with MiniLM and write a
  resumable Parquet of unit-length 384-d vectors (DESIGN.md §6.3).
- ``query.py``: a cached model + ``embed_query(text)`` used by vector/hybrid
  search and the app, so queries are embedded with exactly the same model.
"""
