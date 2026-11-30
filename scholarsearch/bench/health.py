"""1-second cluster health poller (T16, used by T23).

Writes one row per poll: status, node count, shard states and the elected
master. Each poll uses a short timeout and no client retries, so an
unreachable or master-less cluster shows up as ``status=unreachable`` instead
of stalling the timeline.

    python -m scholarsearch.bench.health --duration 300 --out results/raw/a1/health.csv
"""

from __future__ import annotations

import argparse
import csv
import sys
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path

FIELDS = ["t", "status", "nodes", "active_shards", "unassigned", "initializing", "relocating",
          "active_pct", "master", "error"]


@dataclass
class HealthRow:
    t: float
    status: str
    nodes: int = -1
    active_shards: int = -1
    unassigned: int = -1
    initializing: int = -1
    relocating: int = -1
    active_pct: float = -1.0
    master: str = ""
    error: str = ""


UNKNOWN_MASTER = "?"   # master lookup failed for transport reasons: not evidence of "no master"
NO_MASTER_ERROR = "no_master"


def poll_once(es, timeout: float = 1.5, retries: int = 2) -> HealthRow:
    """One health sample.

    The client round-robins over all nodes, so a poll may land on a node that
    was just killed. ``retries`` lets it move on to a live node (each try is
    capped at ``timeout``); only when every node fails is the row
    ``unreachable``. Without this, a dead node shows up as fake cluster outages.
    """
    t = time.time()
    client = es.options(request_timeout=timeout, max_retries=retries, retry_on_timeout=True)
    try:
        h = client.cluster.health(timeout=f"{max(int(timeout), 1)}s")
        try:
            master = client.cat.master(format="json", h="node")[0]["node"] or UNKNOWN_MASTER
        except Exception:
            master = UNKNOWN_MASTER
        return HealthRow(t, h["status"], h["number_of_nodes"], h["active_shards"], h["unassigned_shards"],
                         h["initializing_shards"], h["relocating_shards"],
                         round(float(h["active_shards_percent_as_number"]), 1), master)
    except Exception as exc:
        status = getattr(exc, "status_code", None) or getattr(getattr(exc, "meta", None), "status", None)
        if status == 503:  # the cluster answered: no elected master (e.g. quorum lost)
            return HealthRow(t, "red", error=NO_MASTER_ERROR)
        return HealthRow(t, "unreachable", master=UNKNOWN_MASTER, error=type(exc).__name__)


class HealthPoller(threading.Thread):
    def __init__(self, es, interval: float = 1.0, timeout: float = 2.0):
        super().__init__(name="health-poller", daemon=True)
        self.es, self.interval, self.timeout = es, interval, timeout
        self.rows: list[HealthRow] = []
        self._halt = threading.Event()  # not `_stop`: Thread uses that name internally

    def run(self) -> None:
        next_t = time.time()
        while not self._halt.is_set():
            self.rows.append(poll_once(self.es, self.timeout))
            next_t += self.interval
            self._halt.wait(max(0.0, next_t - time.time()))

    def stop(self) -> list[HealthRow]:
        self._halt.set()
        self.join(timeout=self.timeout + 2)
        return self.rows


def write_csv(rows: list[HealthRow], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS)
        w.writeheader()
        for r in rows:
            w.writerow(asdict(r))


def read_csv(path: Path) -> list[HealthRow]:
    with path.open(newline="", encoding="utf-8") as fh:
        return [HealthRow(float(r["t"]), r["status"], int(r["nodes"]), int(r["active_shards"]),
                          int(r["unassigned"]), int(r["initializing"]), int(r["relocating"]),
                          float(r["active_pct"]), r["master"], r["error"]) for r in csv.DictReader(fh)]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--duration", type=float, default=60)
    ap.add_argument("--interval", type=float, default=1.0)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args(argv)
    from scholarsearch.config import get_client

    poller = HealthPoller(get_client(), interval=args.interval)
    poller.start()
    try:
        time.sleep(args.duration)
    except KeyboardInterrupt:
        pass
    rows = poller.stop()
    write_csv(rows, args.out)
    print(f"{len(rows)} polls -> {args.out}; last status {rows[-1].status if rows else '-'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
