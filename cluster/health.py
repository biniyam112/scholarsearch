"""Print cluster health, nodes and shard allocation (T02).

Usage (from the repo root, with .env filled in):
    python cluster/health.py            # one snapshot
    python cluster/health.py --wait     # block until status is green (max 5 min)
"""

from __future__ import annotations

import argparse
import sys
import time

from scholarsearch.config import get_client


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--wait", action="store_true", help="wait for green status")
    ap.add_argument("--timeout", type=int, default=300, help="seconds to wait with --wait")
    args = ap.parse_args(argv)

    es = get_client()
    if args.wait:
        deadline = time.time() + args.timeout
        while True:
            try:
                status = es.cluster.health(wait_for_status="green", timeout="10s")["status"]
                if status == "green":
                    break
            except Exception as exc:  # node not up yet, auth not ready, ...
                status = f"unreachable ({type(exc).__name__})"
            if time.time() > deadline:
                print(f"gave up waiting; last status: {status}", file=sys.stderr)
                return 1
            print(f"waiting... status={status}")
            time.sleep(5)

    health = es.cluster.health()
    info = es.info()
    print(f"cluster {health['cluster_name']}  ES {info['version']['number']}  "
          f"status={health['status'].upper()}  nodes={health['number_of_nodes']}  "
          f"active_shards={health['active_shards']}  unassigned={health['unassigned_shards']}")
    print("\n# nodes")
    print(es.cat.nodes(v=True, h="name,node.role,master,heap.percent,heap.max,ram.percent,cpu,disk.used_percent"))
    print("# indices")
    # user indices only; system (dot) indices are noise here
    print(es.cat.indices(index="*,-.*", v=True, h="health,index,pri,rep,docs.count,store.size,pri.store.size", s="index"))
    print("# shards")
    print(es.cat.shards(index="*,-.*", v=True, h="index,shard,prirep,state,docs,store,node", s="index,shard"))
    return 0 if health["status"] == "green" else 2


if __name__ == "__main__":
    sys.exit(main())
