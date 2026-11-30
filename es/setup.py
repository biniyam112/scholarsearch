"""Bootstrap the ScholarSearch index layout (T04, DESIGN.md §4-§5).

Run from the repo root with the cluster up and .env filled in:

    python es/setup.py                 # synonyms -> templates -> papers-v1 + alias (idempotent)
    python es/setup.py --synonyms-only # re-PUT cs-synonyms (search analyzers reload, no reindex)
    python es/setup.py --reset         # DELETE all papers-* / bench-* indices first, then bootstrap
    python es/setup.py --show          # print templates, alias and index mapping summary
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from scholarsearch.config import get_client
from scholarsearch.ingest import index_admin as ia


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--synonyms", type=Path, default=ia.SYNONYMS_FILE, help="Solr-format synonyms file")
    ap.add_argument("--alias", default=ia.DEFAULT_ALIAS)
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--reset", action="store_true", help="delete papers-*/bench-* indices before setup")
    g.add_argument("--synonyms-only", action="store_true")
    g.add_argument("--show", action="store_true")
    args = ap.parse_args(argv)

    es = get_client()

    if args.show:
        print("alias", args.alias, "->", ia.alias_targets(es, args.alias))
        for name in ia.INDEX_TEMPLATES:
            t = es.indices.get_index_template(name=name)["index_templates"][0]["index_template"]
            print(f"index template {name}: patterns={t['index_patterns']} composed_of={t['composed_of']}")
        if ia.alias_targets(es, args.alias):
            m = es.indices.get_mapping(index=args.alias)
            for idx, body in m.items():
                print(idx, json.dumps(sorted(body["mappings"]["properties"])))
        return 0

    if args.synonyms_only:
        n = ia.put_synonyms(es, args.synonyms)
        print(f"cs-synonyms updated: {n} rules (search analyzers reload automatically)")
        return 0

    if args.reset:
        deleted = ia.reset(es)
        print("deleted:", ", ".join(deleted) or "(none)")

    result = ia.bootstrap(es, alias=args.alias, synonyms_path=args.synonyms)
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
