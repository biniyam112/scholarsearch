"""Control the Docker Compose cluster from the experiment runners (T22, T23).

Node failures in the availability runs use ``docker kill`` (crash: no graceful
shutdown) or ``docker stop`` (graceful). Shrinking the cluster for the
node-count runs (S3) first excludes the leaving nodes from the voting
configuration: with three master-eligible nodes, stopping two would otherwise
leave no quorum and no master (DESIGN.md §5.3).
"""

from __future__ import annotations

import subprocess
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
COMPOSE = ["docker", "compose", "--env-file", str(REPO_ROOT / ".env"),
           "-f", str(REPO_ROOT / "cluster" / "docker-compose.yml")]
ES_NODES = ["es01", "es02", "es03"]


def compose_cmd(*args: str) -> list[str]:
    return [*COMPOSE, *args]


def _run(cmd: list[str], dry_run: bool = False) -> str:
    """Run (or with dry_run just describe) a command; returns the command line for the run log."""
    line = " ".join(cmd)
    if dry_run:
        return line
    out = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    if out.returncode != 0:
        raise RuntimeError(f"{line} failed: {out.stderr.strip()[:500]}")
    return line


def kill(node: str, dry_run: bool = False) -> str:
    """Crash a node (SIGKILL)."""
    return _run(["docker", "kill", node], dry_run)


def stop(nodes: list[str], dry_run: bool = False) -> str:
    return _run(compose_cmd("stop", *nodes), dry_run)


def start(nodes: list[str], dry_run: bool = False) -> str:
    """Start existing node containers.

    Plain ``docker start``, not ``compose up``: compose would re-evaluate
    es01's dependency on the one-shot ``setup`` container. The containers
    exist once the cluster has been created with ``compose up``.
    """
    return _run(["docker", "start", *nodes], dry_run)


def running_nodes() -> list[str]:
    out = subprocess.run(["docker", "ps", "--format", "{{.Names}}"], capture_output=True, text=True,
                         timeout=60).stdout
    return [n for n in ES_NODES if n in out.split()]


def wait_drained(es, nodes: list[str], wait_s: float = 900) -> None:
    """Block until no shard copy (started or relocating) remains on ``nodes``."""
    deadline = time.time() + wait_s
    while time.time() < deadline:
        rows = es.cat.shards(format="json", h="index,shard,prirep,state,node")
        left = [r for r in rows if r.get("node") and any(r["node"].split(" ")[0] == n for n in nodes)]
        if not left:
            return
        time.sleep(3)
    raise TimeoutError(f"shards still on {nodes} after {wait_s}s")


def resize(es, n: int, wait_s: float = 300, dry_run: bool = False) -> list[str]:
    """Leave exactly the first ``n`` ES nodes running (n in 1..3), keeping a master and all data.

    Shrinking (the documented decommission procedure):
      1. allocation filter ``cluster.routing.allocation.exclude._name`` moves every shard,
         including system indices such as ``.security``, off the leaving nodes;
         without it, stopping two nodes could take the only copy of the users index with them
      2. voting-config exclusions, so the remaining node(s) keep a master quorum
      3. stop the leaving nodes
    Growing: start the nodes, wait until they joined, then clear both exclusions.
    Returns the commands/actions taken (for the run log).
    """
    if n not in (1, 2, 3):
        raise ValueError("n must be 1, 2 or 3")
    keep, leave = ES_NODES[:n], ES_NODES[n:]
    actions: list[str] = []
    if leave:
        names = ",".join(leave)
        actions.append(f"PUT _cluster/settings cluster.routing.allocation.exclude._name={names}")
        if not dry_run:
            es.cluster.put_settings(persistent={"cluster.routing.allocation.exclude._name": names})
            running = set(running_nodes())
            wait_drained(es, [x for x in leave if x in running])
        actions.append(f"POST _cluster/voting_config_exclusions?node_names={names}")
        if not dry_run:
            es.cluster.post_voting_config_exclusions(node_names=names)
        actions.append(stop(leave, dry_run))
    actions.append(start(keep, dry_run))
    if not dry_run:
        deadline = time.time() + wait_s
        while time.time() < deadline:
            try:
                if es.cluster.health()["number_of_nodes"] == n:
                    break
            except Exception:
                pass
            time.sleep(2)
        else:
            raise TimeoutError(f"cluster did not reach {n} nodes in {wait_s}s")
    if not leave:
        actions.append("DELETE _cluster/voting_config_exclusions")
        actions.append("PUT _cluster/settings cluster.routing.allocation.exclude._name=null")
        if not dry_run:
            es.cluster.delete_voting_config_exclusions(wait_for_removal=False)
            es.cluster.put_settings(persistent={"cluster.routing.allocation.exclude._name": None})
    elif not dry_run:
        # growing from 1 to 2 nodes: allow shards onto the node that came back
        es.cluster.put_settings(persistent={"cluster.routing.allocation.exclude._name": ",".join(leave)})
    return actions
