"""Index lifecycle helpers: synonyms, templates, versioned indices and aliases (T04).

Used by ``es/setup.py`` (bootstrap) and by ingestion (T07, T13) for bulk-load
settings and the atomic alias swap. Design: DESIGN.md §4.1 and §5.

Order matters: the ``cs-synonyms`` set must exist before any index whose
analyzer refers to it is created, so ``bootstrap()`` always runs
synonyms -> component templates -> index templates -> index + alias.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
TEMPLATES_DIR = REPO_ROOT / "es" / "templates"
SYNONYMS_FILE = REPO_ROOT / "es" / "synonyms" / "cs-synonyms.txt"

SYNONYM_SET = "cs-synonyms"
COMPONENT_TEMPLATES = ("scholar-settings", "scholar-mappings")
INDEX_TEMPLATES = ("papers", "bench")
DEFAULT_ALIAS = "papers"

# Settings applied during an initial bulk load and restored afterwards (DESIGN.md §5.4).
BULK_LOAD_SETTINGS = {"index": {"refresh_interval": "-1", "number_of_replicas": 0}}


# ---------------------------------------------------------------- files

def load_json(name: str) -> dict[str, Any]:
    return json.loads((TEMPLATES_DIR / name).read_text(encoding="utf-8"))


def parse_synonyms(text: str) -> list[dict[str, str]]:
    """Parse a Solr-format synonyms file into Synonyms API rules.

    Blank lines and lines starting with ``#`` are skipped (no inline comments,
    so rules such as ``c#`` survive). Each remaining line becomes one
    rule whose id is a slug of its first term (``"llm, large language model"``
    -> ``"llm"``), de-duplicated with a numeric suffix. Explicit mappings
    (``a, b => c``) are passed through unchanged.
    """
    rules: list[dict[str, str]] = []
    seen: dict[str, int] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        first = re.split(r",|=>", line, maxsplit=1)[0].strip()
        rid = re.sub(r"[^a-z0-9]+", "-", first.lower()).strip("-") or "rule"
        n = seen.get(rid, 0)
        seen[rid] = n + 1
        rules.append({"id": rid if n == 0 else f"{rid}-{n + 1}", "synonyms": line})
    return rules


# ---------------------------------------------------------------- cluster ops

def put_synonyms(es, path: Path = SYNONYMS_FILE) -> int:
    rules = parse_synonyms(path.read_text(encoding="utf-8"))
    if not rules:
        raise ValueError(f"no synonym rules found in {path}")
    es.synonyms.put_synonym(id=SYNONYM_SET, synonyms_set=rules)
    return len(rules)


def put_templates(es) -> None:
    for name in COMPONENT_TEMPLATES:
        body = load_json(f"{name}.json")
        es.cluster.put_component_template(name=name, template=body["template"], meta=body.get("_meta"))
    for name in INDEX_TEMPLATES:
        body = load_json(f"{name}.index-template.json")
        es.indices.put_index_template(
            name=name,
            index_patterns=body["index_patterns"],
            priority=body["priority"],
            composed_of=body["composed_of"],
            template=body.get("template"),
            meta=body.get("_meta"),
        )


def create_index(es, name: str, shards: int | None = None, replicas: int | None = None) -> None:
    """Create an index that picks up the matching template; optional shard overrides."""
    settings: dict[str, Any] = {}
    if shards is not None:
        settings["number_of_shards"] = shards
    if replicas is not None:
        settings["number_of_replicas"] = replicas
    es.indices.create(index=name, settings=settings or None)


def alias_targets(es, alias: str = DEFAULT_ALIAS) -> list[str]:
    if not es.indices.exists_alias(name=alias):
        return []
    return sorted(es.indices.get_alias(name=alias).keys())


def swap_alias(es, new_index: str, alias: str = DEFAULT_ALIAS) -> list[str]:
    """Atomically point ``alias`` at ``new_index`` only. Returns the old targets."""
    old = alias_targets(es, alias)
    actions: list[dict] = [{"remove": {"index": i, "alias": alias}} for i in old if i != new_index]
    actions.append({"add": {"index": new_index, "alias": alias}})
    es.indices.update_aliases(actions=actions)
    return old


def next_version(es, prefix: str = "papers-v") -> str:
    existing = es.indices.get(index=f"{prefix}*", expand_wildcards="all", ignore_unavailable=True)
    nums = [int(m.group(1)) for n in existing if (m := re.fullmatch(re.escape(prefix) + r"(\d+)", n))]
    return f"{prefix}{max(nums, default=0) + 1}"


def bulk_mode(es, index: str, on: bool, replicas: int = 1, refresh: str = "1s") -> None:
    """Switch an index into (on=True) or out of (on=False) bulk-load settings."""
    if on:
        es.indices.put_settings(index=index, settings=BULK_LOAD_SETTINGS)
    else:
        es.indices.put_settings(index=index, settings={"index": {"refresh_interval": refresh,
                                                                 "number_of_replicas": replicas}})


def bootstrap(es, alias: str = DEFAULT_ALIAS, synonyms_path: Path = SYNONYMS_FILE) -> dict[str, Any]:
    """Idempotent setup. Creates ``papers-v1`` + alias only if the alias is missing."""
    n_rules = put_synonyms(es, synonyms_path)
    put_templates(es)
    created = None
    if not alias_targets(es, alias):
        created = next_version(es)
        create_index(es, created)
        swap_alias(es, created, alias)
    return {"synonym_rules": n_rules, "created_index": created, "alias": alias,
            "alias_targets": alias_targets(es, alias)}


def reset(es) -> list[str]:
    """Delete every papers-* and bench-* index (local development only)."""
    names = sorted(es.indices.get(index="papers-*,bench-*", expand_wildcards="all",
                                  ignore_unavailable=True).keys())
    for n in names:
        es.indices.delete(index=n)
    return names
