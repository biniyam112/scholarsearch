"""Latency statistics used by every experiment summary (T16)."""

from __future__ import annotations

import math
from typing import Iterable


def percentile(sorted_values: list[float], p: float) -> float | None:
    """Nearest-rank percentile of an already sorted list (p in 0..100)."""
    if not sorted_values:
        return None
    if p <= 0:
        return sorted_values[0]
    rank = math.ceil(p / 100 * len(sorted_values))
    return sorted_values[min(rank, len(sorted_values)) - 1]


def latency_summary(latencies_ms: Iterable[float]) -> dict[str, float | int | None]:
    vals = sorted(latencies_ms)
    if not vals:
        return {"n": 0, "mean_ms": None, "p50_ms": None, "p95_ms": None, "p99_ms": None, "max_ms": None}
    return {
        "n": len(vals),
        "mean_ms": round(sum(vals) / len(vals), 2),
        "p50_ms": round(percentile(vals, 50), 2),
        "p95_ms": round(percentile(vals, 95), 2),
        "p99_ms": round(percentile(vals, 99), 2),
        "max_ms": round(vals[-1], 2),
    }
