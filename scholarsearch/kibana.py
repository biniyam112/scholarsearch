"""Kibana setup, export and import for the publication-trend dashboards (T18).

    python -m scholarsearch.kibana status        # is Kibana up, which ScholarSearch dashboards exist
    python -m scholarsearch.kibana data-view     # create/overwrite the `papers` data view + runtime fields
    python -m scholarsearch.kibana export        # dashboards titled "ScholarSearch*" -> kibana/dashboards.ndjson
    python -m scholarsearch.kibana import        # kibana/dashboards.ndjson -> Kibana (overwrite)
    python -m scholarsearch.kibana dashboard     # data view + generated Lens panels/dashboard -> Kibana, then export

The dashboards themselves are built once in the Kibana UI from the panel spec
in kibana/README.md, exported with ``export`` and committed; a teammate (or a
fresh cluster) gets them back with ``data-view`` + ``import``.

Uses only the standard library (Kibana's HTTP API with basic auth), so it adds
no dependency.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import sys
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any

from scholarsearch.taxonomy import GROUP_NAMES

REPO_ROOT = Path(__file__).resolve().parents[1]
NDJSON = REPO_ROOT / "kibana" / "dashboards.ndjson"
DATA_VIEW_ID = "scholarsearch-papers"
TITLE_PREFIX = "ScholarSearch"


# ---------------------------------------------------------------- request bodies (pure)

def group_name_script() -> str:
    """Painless for the `group_name` runtime field: group code -> display name, one value per group."""
    pairs = ", ".join(f"'{k}': '{v}'" for k, v in GROUP_NAMES.items())
    return ("Map names = [" + pairs + "]; "
            "for (def g : doc['groups']) { emit(names.containsKey(g) ? names.get(g) : g); }")


def data_view_body(alias: str = "papers") -> dict[str, Any]:
    return {
        "override": True,
        "data_view": {
            "id": DATA_VIEW_ID,
            "title": alias,                   # index pattern: the serving alias
            "name": "ScholarSearch papers",
            "timeFieldName": "published",
            "runtimeFieldMap": {
                "group_name": {"type": "keyword", "script": {"source": group_name_script()}},
                "has_doi": {"type": "keyword", "script": {
                    "source": "emit(doc['doi'].size() > 0 ? 'with DOI' : 'no DOI');"}},
                # journal_ref is a `text` field (no doc values), so read it from _source
                "has_journal_ref": {"type": "keyword", "script": {
                    "source": "emit(params['_source'].containsKey('journal_ref') ? 'journal ref' : 'preprint only');"}},
            },
        },
    }


def export_body() -> dict[str, Any]:
    return {"type": ["dashboard"], "includeReferencesDeep": True, "excludeExportDetails": True}


def filter_ndjson(ndjson: str, prefix: str = TITLE_PREFIX) -> str:
    """Keep ScholarSearch dashboards and everything they reference; drop unrelated dashboards.

    ``includeReferencesDeep`` exports every dashboard in the space; we keep only
    dashboards whose title starts with ``prefix`` plus objects they reference.
    """
    objs = [json.loads(line) for line in ndjson.splitlines() if line.strip()]
    keep_ids: set[tuple[str, str]] = set()
    by_key = {(o["type"], o["id"]): o for o in objs}
    stack = [o for o in objs if o["type"] == "dashboard" and o.get("attributes", {}).get("title", "").startswith(prefix)]
    while stack:
        o = stack.pop()
        key = (o["type"], o["id"])
        if key in keep_ids:
            continue
        keep_ids.add(key)
        for ref in o.get("references", []):
            child = by_key.get((ref["type"], ref["id"]))
            if child is not None:
                stack.append(child)
    kept = [o for o in objs if (o["type"], o["id"]) in keep_ids]
    kept.sort(key=lambda o: (o["type"] != "index-pattern", o["type"], o["id"]))  # stable diffs
    return "".join(json.dumps(o, sort_keys=True) + "\n" for o in kept)


def multipart(filename: str, content: bytes) -> tuple[bytes, str]:
    boundary = uuid.uuid4().hex
    body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{filename}\"\r\n"
            f"Content-Type: application/ndjson\r\n\r\n").encode() + content + f"\r\n--{boundary}--\r\n".encode()
    return body, f"multipart/form-data; boundary={boundary}"


# ---------------------------------------------------------------- HTTP client

class Kibana:
    def __init__(self, url: str | None = None, user: str | None = None, password: str | None = None,
                 opener=urllib.request.urlopen):
        port = os.environ.get("KIBANA_PORT", "5601").rsplit(":", 1)[-1]
        self.url = (url or os.environ.get("KIBANA_URL") or f"http://localhost:{port}").rstrip("/")
        user = user or os.environ.get("ES_USER", "elastic")
        password = password if password is not None else os.environ.get("ELASTIC_PASSWORD", "")
        self.auth = "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()
        self.opener = opener

    def request(self, method: str, path: str, body: bytes | None = None,
                content_type: str = "application/json") -> tuple[int, bytes]:
        req = urllib.request.Request(self.url + path, data=body, method=method, headers={
            "Authorization": self.auth, "kbn-xsrf": "true", "Content-Type": content_type,
            "elastic-api-version": "2023-10-31"})
        try:
            with self.opener(req, timeout=60) as resp:
                return resp.status, resp.read()
        except urllib.error.HTTPError as err:
            return err.code, err.read()

    def json(self, method: str, path: str, payload: Any = None) -> Any:
        status, raw = self.request(method, path, None if payload is None else json.dumps(payload).encode())
        if status >= 300:
            raise RuntimeError(f"{method} {path} -> {status}: {raw[:300]!r}")
        return json.loads(raw) if raw else None

    def status(self) -> dict[str, Any]:
        st = self.json("GET", "/api/status")
        found = self.json("GET", f"/api/saved_objects/_find?type=dashboard&search_fields=title"
                                 f"&search={TITLE_PREFIX}*&per_page=100")
        return {"version": st["version"]["number"], "overall": st["status"]["overall"]["level"],
                "dashboards": sorted(o["attributes"]["title"] for o in found["saved_objects"])}

    def create_data_view(self, alias: str = "papers") -> dict[str, Any]:
        return self.json("POST", "/api/data_views/data_view", data_view_body(alias))

    def export(self) -> str:
        status, raw = self.request("POST", "/api/saved_objects/_export", json.dumps(export_body()).encode())
        if status >= 300:
            raise RuntimeError(f"export -> {status}: {raw[:300]!r}")
        return filter_ndjson(raw.decode("utf-8"))

    def bulk_create(self, objects: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Create/overwrite saved objects as *current-version* objects.

        Unlike ``_import``, objects without version stamps are not run through
        Kibana's legacy migrations (which break on hand-built Lens state).
        """
        body = [{"type": o["type"], "id": o["id"], "attributes": o["attributes"],
                 "references": o.get("references", [])} for o in objects]
        res = self.json("POST", "/api/saved_objects/_bulk_create?overwrite=true", body)
        errors = [o for o in res["saved_objects"] if "error" in o]
        if errors:
            raise RuntimeError(f"bulk create failed: {json.dumps(errors)[:500]}")
        return res["saved_objects"]

    def import_ndjson(self, content: bytes) -> dict[str, Any]:
        body, ctype = multipart("dashboards.ndjson", content)
        status, raw = self.request("POST", "/api/saved_objects/_import?overwrite=true", body, ctype)
        result = json.loads(raw)
        if status >= 300 or not result.get("success", False):
            raise RuntimeError(f"import failed ({status}): {json.dumps(result.get('errors', result))[:500]}")
        return result


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["status", "data-view", "export", "import", "dashboard"])
    ap.add_argument("--file", type=Path, default=NDJSON)
    ap.add_argument("--alias", default=os.environ.get("ES_INDEX_ALIAS", "papers"))
    args = ap.parse_args(argv)
    import scholarsearch.config  # noqa: F401  (loads .env)

    kb = Kibana()
    if args.cmd == "status":
        print(json.dumps(kb.status(), indent=2))
    elif args.cmd == "data-view":
        dv = kb.create_data_view(args.alias)["data_view"]
        print(f"data view {dv['id']} -> {dv['title']} (time field {dv.get('timeFieldName')}), "
              f"runtime fields: {sorted(dv.get('runtimeFieldMap', {}))}")
    elif args.cmd == "export":
        text = kb.export()
        args.file.parent.mkdir(parents=True, exist_ok=True)
        args.file.write_text(text, encoding="utf-8")
        print(f"{len(text.splitlines())} objects -> {args.file}")
    elif args.cmd == "dashboard":
        from scholarsearch import kibana_dashboard as kd

        kb.create_data_view(args.alias)
        created = kb.bulk_create(kd.build_objects())
        text = kb.export()  # what Kibana stored (version-stamped), incl. the data view and runtime fields
        args.file.parent.mkdir(parents=True, exist_ok=True)
        args.file.write_text(text, encoding="utf-8")
        print(f"created {len(created)} objects; {len(text.splitlines())} exported -> {args.file}")
        print(f"open {kb.url}/app/dashboards#/view/{kd.DASHBOARD_ID}")
    else:
        res = kb.import_ndjson(args.file.read_bytes())
        print(f"imported {res.get('successCount')} objects from {args.file}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
