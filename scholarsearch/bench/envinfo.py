"""The environment block recorded with every experiment result (DESIGN.md §8.2)."""

from __future__ import annotations

import os
import platform
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]


def git_commit() -> str | None:
    try:
        out = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True,
                             text=True, cwd=REPO_ROOT, timeout=5)
        return out.stdout.strip() or None
    except Exception:
        return None


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def cluster_env(es) -> dict[str, Any]:
    """ES version, node names, heap per node, and the host the client ran on."""
    env: dict[str, Any] = {"host_os": platform.platform(), "python": platform.python_version(),
                           "es_heap_env": os.environ.get("ES_HEAP"), "git_commit": git_commit()}
    try:
        info = es.info()
        nodes = es.nodes.info(metric="jvm")["nodes"].values()
        env.update({
            "es_version": info["version"]["number"],
            "nodes": sorted(n["name"] for n in nodes),
            "heap_max_bytes": sorted({n["jvm"]["mem"]["heap_max_in_bytes"] for n in nodes}),
        })
    except Exception as exc:  # cluster partly down: still record what we know
        env["cluster_error"] = f"{type(exc).__name__}: {exc}"[:200]
    return env


def index_env(es, index: str) -> dict[str, Any]:
    try:
        s = es.indices.stats(index=index, metric="docs,store")["_all"]
        settings = next(iter(es.indices.get_settings(index=index).values()))["settings"]["index"]
        return {
            "index": index,
            "docs": s["primaries"]["docs"]["count"],
            "pri_store_bytes": s["primaries"]["store"]["size_in_bytes"],
            "store_bytes": s["total"]["store"]["size_in_bytes"],
            "shards": int(settings["number_of_shards"]),
            "replicas": int(settings["number_of_replicas"]),
        }
    except Exception as exc:
        return {"index": index, "error": f"{type(exc).__name__}: {exc}"[:200]}
