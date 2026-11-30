"""Tests for the Kibana data-view/export/import tooling (T18), with a fake HTTP opener."""

from __future__ import annotations

import io
import json
import urllib.error

import pytest

import re

from scholarsearch import kibana as kb
from scholarsearch.ingest import index_admin as ia
from scholarsearch.taxonomy import GROUP_NAMES


def test_data_view_body():
    body = kb.data_view_body("papers")
    dv = body["data_view"]
    assert body["override"] is True
    assert (dv["id"], dv["title"], dv["timeFieldName"]) == (kb.DATA_VIEW_ID, "papers", "published")
    assert set(dv["runtimeFieldMap"]) == {"group_name", "has_doi", "has_journal_ref"}
    assert all(f["type"] == "keyword" for f in dv["runtimeFieldMap"].values())


def test_group_name_script_covers_every_group():
    script = kb.group_name_script()
    for code, name in GROUP_NAMES.items():
        assert f"'{code}': '{name}'" in script
    assert "emit(" in script and "doc['groups']" in script


def _obj(t, i, title=None, refs=()):
    o = {"type": t, "id": i, "attributes": {"title": title or i},
         "references": [{"type": rt, "id": ri, "name": ri} for rt, ri in refs]}
    return json.dumps(o)


def test_filter_ndjson_keeps_scholarsearch_dashboards_and_references():
    lines = [
        _obj("dashboard", "d1", "ScholarSearch: trends", [("lens", "l1"), ("index-pattern", kb.DATA_VIEW_ID)]),
        _obj("lens", "l1", refs=[("index-pattern", kb.DATA_VIEW_ID)]),
        _obj("index-pattern", kb.DATA_VIEW_ID),
        _obj("dashboard", "other", "Someone else's", [("lens", "l9")]),
        _obj("lens", "l9"),
    ]
    out = kb.filter_ndjson("\n".join(lines) + "\n")
    kept = [json.loads(x) for x in out.splitlines()]
    assert [(o["type"], o["id"]) for o in kept] == [
        ("index-pattern", kb.DATA_VIEW_ID), ("dashboard", "d1"), ("lens", "l1")]


def test_multipart_contains_file():
    body, ctype = kb.multipart("d.ndjson", b'{"a":1}\n')
    boundary = ctype.split("boundary=")[1]
    assert body.startswith(f"--{boundary}".encode()) and body.endswith(f"--{boundary}--\r\n".encode())
    assert b'filename="d.ndjson"' in body and b'{"a":1}' in body


class _Resp(io.BytesIO):
    def __init__(self, status, payload):
        super().__init__(payload)
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeOpener:
    def __init__(self, routes):
        self.routes, self.calls = routes, []

    def __call__(self, req, timeout):
        self.calls.append(req)
        status, payload = self.routes[(req.get_method(), req.full_url.split("5601", 1)[1].split("?")[0])]
        if status >= 300:
            raise urllib.error.HTTPError(req.full_url, status, "err", {}, io.BytesIO(payload))
        return _Resp(status, payload)


def test_client_sends_auth_and_xsrf_and_parses_status():
    opener = FakeOpener({
        ("GET", "/api/status"): (200, json.dumps({"version": {"number": "9.5.7"},
                                                  "status": {"overall": {"level": "available"}}}).encode()),
        ("GET", "/api/saved_objects/_find"): (200, json.dumps({"saved_objects": [
            {"attributes": {"title": "ScholarSearch: trends"}}]}).encode()),
    })
    k = kb.Kibana(url="http://localhost:5601", user="elastic", password="pw", opener=opener)
    assert k.status() == {"version": "9.5.7", "overall": "available", "dashboards": ["ScholarSearch: trends"]}
    req = opener.calls[0]
    assert req.get_header("Kbn-xsrf") == "true" and req.get_header("Authorization").startswith("Basic ")


def test_import_raises_on_partial_failure():
    opener = FakeOpener({("POST", "/api/saved_objects/_import"): (
        200, json.dumps({"success": False, "errors": [{"id": "x"}]}).encode())})
    k = kb.Kibana(url="http://localhost:5601", password="pw", opener=opener)
    with pytest.raises(RuntimeError, match="import failed"):
        k.import_ndjson(b"{}\n")


def test_http_error_surfaces_status():
    opener = FakeOpener({("POST", "/api/data_views/data_view"): (401, b'{"message":"unauthorized"}')})
    k = kb.Kibana(url="http://localhost:5601", password="bad", opener=opener)
    with pytest.raises(RuntimeError, match="401"):
        k.create_data_view()


def test_runtime_scripts_only_read_doc_values_of_non_text_fields():
    """Regression from the live run: doc['journal_ref'] failed because text fields have no doc values."""
    props = ia.load_json("scholar-schema.json")["template"]["mappings"]["properties"]
    for name, field in kb.data_view_body()["data_view"]["runtimeFieldMap"].items():
        for ref in re.findall(r"doc\['([^']+)'\]", field["script"]["source"]):
            assert props[ref]["type"] != "text", f"{name} reads doc['{ref}'] but {ref} is a text field"


# ---------------------------------------------------------------- dashboard as code

def test_dashboard_objects_reference_every_lens_panel():
    from scholarsearch import kibana_dashboard as kd

    objs = kd.build_objects()
    lens, dash = objs[:-1], objs[-1]
    assert len(lens) == 7 and all(o["type"] == "lens" for o in lens)
    assert dash["type"] == "dashboard" and dash["attributes"]["title"].startswith(kb.TITLE_PREFIX)
    panels = json.loads(dash["attributes"]["panelsJSON"])
    assert [r["id"] for r in dash["references"]] == [o["id"] for o in lens]
    for p, r in zip(panels, dash["references"]):
        assert r["name"] == f"{p['panelIndex']}:{p['panelRefName']}"
    # panels fit the 48-column grid without overlapping on the same rows
    cells = set()
    for p in panels:
        g = p["gridData"]
        assert g["x"] + g["w"] <= 48
        for x in range(g["x"], g["x"] + g["w"]):
            for y in range(g["y"], g["y"] + g["h"]):
                assert (x, y) not in cells
                cells.add((x, y))


def test_lens_panels_use_mapped_or_runtime_fields_and_valid_accessors():
    from scholarsearch import kibana_dashboard as kd

    mapped = ia.load_json("scholar-schema.json")["template"]["mappings"]["properties"]
    runtime = set(kb.data_view_body()["data_view"]["runtimeFieldMap"])
    for obj in kd.panels():
        layer = obj["attributes"]["state"]["datasourceStates"]["formBased"]["layers"][kd.LAYER]
        cols = layer["columns"]
        assert layer["columnOrder"] == list(cols)
        for c in cols.values():
            if c["operationType"] == "filters":   # KQL buckets, no source field
                assert all(flt["input"]["language"] == "kuery" for flt in c["params"]["filters"])
                continue
            f = c["sourceField"]
            assert f == "___records___" or f in runtime or f.split(".")[0] in mapped, f
            if c["operationType"] == "terms":
                assert c["params"]["orderBy"]["columnId"] in cols
        vis = obj["attributes"]["state"]["visualization"]
        used = [v for k, v in (vis.get("layers") or [vis])[0].items() if k.endswith("Accessor") and v]
        used += (vis.get("layers") or [{}])[0].get("accessors", []) + [c["columnId"] for c in vis.get("columns", [])]
        assert used and set(used) <= set(cols), (obj["id"], used)
        assert obj["references"][0]["id"] == kb.DATA_VIEW_ID


def test_bulk_create_raises_on_object_errors():
    opener = FakeOpener({("POST", "/api/saved_objects/_bulk_create"): (200, json.dumps({"saved_objects": [
        {"id": "a", "type": "lens"}, {"id": "b", "type": "lens", "error": {"statusCode": 400}}]}).encode())})
    k = kb.Kibana(url="http://localhost:5601", password="pw", opener=opener)
    with pytest.raises(RuntimeError, match="bulk create failed"):
        k.bulk_create([{"type": "lens", "id": "a", "attributes": {}}, {"type": "lens", "id": "b", "attributes": {}}])


def test_no_panel_uses_the_source_reading_runtime_field():
    """has_journal_ref reads _source per document (14 s on 250k papers); panels use KQL filters instead."""
    from scholarsearch import kibana_dashboard as kd

    used = {c.get("sourceField") for o in kd.panels()
            for c in o["attributes"]["state"]["datasourceStates"]["formBased"]["layers"][kd.LAYER]["columns"].values()}
    assert "has_journal_ref" not in used
