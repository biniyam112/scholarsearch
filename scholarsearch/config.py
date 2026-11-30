"""Configuration and Elasticsearch client factory (T06).

Settings come from the environment, loaded from a local ``.env`` if present
(see ``.env.example``). ``get_client()`` builds a client that knows **all three
node URLs** with TLS and retries, so that killing one node during the
availability experiment (DESIGN.md §8.3) shows up as a cluster event, not a
client failure.

The ``elasticsearch`` package is imported lazily inside ``get_client()`` so that
importing this module (for the dataclasses, filters, or settings) does not
require the client to be installed.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

try:  # optional: fall back to a tiny parser if python-dotenv is absent
    from dotenv import load_dotenv

    load_dotenv()
except Exception:  # pragma: no cover - convenience only
    _env = Path(".env")
    if _env.is_file():
        for _line in _env.read_text().splitlines():
            _line = _line.strip()
            if not _line or _line.startswith("#") or "=" not in _line:
                continue
            _k, _, _v = _line.partition("=")
            os.environ.setdefault(_k.strip(), _v.strip())


def _split_hosts(raw: str) -> list[str]:
    return [h.strip() for h in raw.split(",") if h.strip()]


@dataclass
class Settings:
    """Resolved settings. ``hosts`` is a list so the client can round-robin and
    fail over across the three nodes."""

    hosts: list[str] = field(
        default_factory=lambda: _split_hosts(
            os.environ.get("ES_HOSTS", "https://localhost:9200")
        )
    )
    ca_cert: str | None = field(
        default_factory=lambda: os.environ.get("ES_CA_CERT") or None
    )
    user: str = field(default_factory=lambda: os.environ.get("ES_USER", "elastic"))
    password: str = field(
        default_factory=lambda: os.environ.get("ELASTIC_PASSWORD", "")
    )
    index_alias: str = field(
        default_factory=lambda: os.environ.get("ES_INDEX_ALIAS", "papers")
    )
    embeddings_path: str = field(
        default_factory=lambda: os.environ.get(
            "EMBEDDINGS_PATH", "data/embeddings/cs300k-minilm.parquet"
        )
    )
    embedding_model: str = field(
        default_factory=lambda: os.environ.get(
            "EMBEDDING_MODEL", "sentence-transformers/all-MiniLM-L6-v2"
        )
    )
    request_timeout: float = field(
        default_factory=lambda: float(os.environ.get("ES_REQUEST_TIMEOUT", "30"))
    )
    max_retries: int = field(
        default_factory=lambda: int(os.environ.get("ES_MAX_RETRIES", "3"))
    )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


def get_client(settings: Settings | None = None):
    """Return an Elasticsearch client configured for the cluster.

    Verifies TLS against the CA cert when ``ES_CA_CERT`` is set, authenticates
    with ``ES_USER`` / ``ELASTIC_PASSWORD``, and retries on timeout across all
    configured nodes.
    """
    from elasticsearch import Elasticsearch  # lazy import

    settings = settings or get_settings()
    kwargs: dict = {
        "hosts": settings.hosts,
        "request_timeout": settings.request_timeout,
        "max_retries": settings.max_retries,
        "retry_on_timeout": True,
    }
    if settings.password:
        kwargs["basic_auth"] = (settings.user, settings.password)
    if settings.ca_cert:
        kwargs["ca_certs"] = settings.ca_cert
    return Elasticsearch(**kwargs)
