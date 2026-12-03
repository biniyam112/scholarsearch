"""Create, read, update and delete one paper on a throwaway index, and record what Elasticsearch does.

Needs the cluster and .env. Creates ``bench-report-crud`` (it gets the production mapping from the bench template),
and deletes it at the end.

    python report/latex/scripts/crud_demo.py
"""
import json
import time
from pathlib import Path

from elasticsearch import BadRequestError, NotFoundError

from scholarsearch.config import get_client

INDEX = "bench-report-crud"
OUT = Path(__file__).resolve().parents[1] / "inputs" / "crud-demo.json"
ID = "demo.00001"
DOC = {"arxiv_id": ID, "title": "A zebrafinch benchmark for document stores", "abstract": "A made-up record.",
       "authors": ["Ada Example"], "categories": ["cs.DB"], "primary_category": "cs.DB", "archives": ["cs"],
       "groups": ["cs"], "year": 2026, "has_embedding": False}


def hits(es, word):
    return es.search(index=INDEX, query={"match": {"title": word}}, request_cache=False)["hits"]["total"]["value"]


def main():
    es = get_client()
    if es.indices.exists(index=INDEX):
        raise SystemExit(f"{INDEX} already exists, not touching it")
    log = {}
    es.indices.create(index=INDEX, settings={"refresh_interval": "1s"})
    try:
        es.cluster.health(index=INDEX, wait_for_status="green", timeout="60s")
        log["create"] = es.index(index=INDEX, id=ID, document=DOC)["result"]
        t0 = time.perf_counter()
        log["get_right_after_create"] = es.get(index=INDEX, id=ID)["found"]
        log["search_hits_right_after_create"] = hits(es, "zebrafinch")
        while hits(es, "zebrafinch") == 0:
            time.sleep(0.05)
        log["seconds_until_searchable"] = round(time.perf_counter() - t0, 2)
        up = es.update(index=INDEX, id=ID, doc={"title": "A pangolin benchmark for document stores"})
        log["update"] = {"result": up["result"], "version": up["_version"]}
        es.indices.refresh(index=INDEX)
        log["after_update_hits"] = {"zebrafinch": hits(es, "zebrafinch"), "pangolin": hits(es, "pangolin")}
        again = es.index(index=INDEX, id=ID, document=DOC)
        log["reindex_same_id"] = {"result": again["result"], "version": again["_version"]}
        es.indices.refresh(index=INDEX)
        log["reindex_same_id"]["documents"] = es.count(index=INDEX)["count"]
        try:
            es.index(index=INDEX, id="demo.00002", document={**DOC, "arxiv_id": "demo.00002", "colour": "red"})
            log["unknown_field"] = "accepted"
        except BadRequestError as exc:
            log["unknown_field"] = exc.body["error"]["type"]
        log["delete"] = es.delete(index=INDEX, id=ID)["result"]
        try:
            es.get(index=INDEX, id=ID)
            log["get_after_delete"] = "found"
        except NotFoundError:
            log["get_after_delete"] = "not found"
    finally:
        es.indices.delete(index=INDEX)
    log["index_removed"] = not es.indices.exists(index=INDEX)
    OUT.write_text(json.dumps(log, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(log, indent=2))


if __name__ == "__main__":
    main()
