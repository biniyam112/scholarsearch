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
    if dry_run:
        return " ".join(cmd)
    out = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    if out.returncode != 0:
        raise RuntimeError(f"{' '.join(cmd)} failed: {out.stderr.strip()[:500]}")
    return out.stdout


def kill(node: str, dry_run: bool = False) -> str:
    """Crash a node (SIGKILL)."""
    return _run(["docker", "kill", node], dry_run)


def stop(nodes: list[str], dry_run: bool = False) -> str:
    return _run(compose_cmd("stop", *nodes), dry_run)


def start(nodes: list[str], dry_run: bool = False) -> str:
    return _run(compose_cmd("up", "-d", *nodes), dry_run)


def running_nodes() -> list[str]:
    out = _run(["docker", "ps", "--format", "{{.Names}}"])
    return [n for n in ES_NODES if n in out.split()]


def resize(es, n: int, wait_s: float = 300, dry_run: bool = False) -> list[str]:
    """Leave exactly the first ``n`` ES nodes running (n in 1..3), keeping a master.

    Shrinking: add voting exclusions for the leaving nodes, then stop them.
    Growing: start the nodes, wait until they joined, then clear exclusions.
    Returns the commands/actions taken (for the run log).
    """
    if n not in (1, 2, 3):
        raise ValueError("n must be 1, 2 or 3")
    keep, leave = ES_NODES[:n], ES_NODES[n:]
    actions: list[str] = []
    if leave:
        names = ",".join(leave)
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
        if not dry_run:
            es.cluster.delete_voting_config_exclusions(wait_for_removal=False)
    return actions
