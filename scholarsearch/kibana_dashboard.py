"""The publication-trends dashboard as code (T18).

Builds the Kibana saved objects for the panel spec in kibana/README.md: one
Lens visualization per panel plus the dashboard that lays them out. They go to
Kibana through the saved-objects import API (``python -m scholarsearch.kibana
dashboard``), and the same NDJSON is written to kibana/dashboards.ndjson, so
the committed file is generated, reviewable and reproducible rather than a UI
export.

Pure functions only: no HTTP here, unit tested offline.
"""

from __future__ import annotations

import json
from typing import Any

from scholarsearch.kibana import DATA_VIEW_ID

DASHBOARD_ID = "scholarsearch-publication-trends"
DASHBOARD_TITLE = "ScholarSearch: publication trends"
LAYER = "layer1"


# ---------------------------------------------------------------- Lens columns

def col_date_year(label: str = "Year") -> dict[str, Any]:
    return {"label": label, "customLabel": True, "dataType": "date", "operationType": "date_histogram",
            "sourceField": "published", "isBucketed": True, "scale": "interval",
            "params": {"interval": "y", "includeEmptyRows": True, "dropPartials": False}}


def col_terms(field: str, label: str, size: int, order_by: str) -> dict[str, Any]:
    return {"label": label, "customLabel": True, "dataType": "string", "operationType": "terms",
            "sourceField": field, "isBucketed": True, "scale": "ordinal",
            "params": {"size": size, "orderBy": {"type": "column", "columnId": order_by},
                       "orderDirection": "desc", "otherBucket": False, "missingBucket": False,
                       "parentFormat": {"id": "terms"}}}


def col_filters(label: str, buckets: list[tuple[str, str]]) -> dict[str, Any]:
    """Buckets from KQL filters (e.g. ``journal_ref:*``): indexed exists queries, no scripts."""
    return {"label": label, "customLabel": True, "dataType": "string", "operationType": "filters",
            "isBucketed": True, "scale": "ordinal",
            "params": {"filters": [{"input": {"query": q, "language": "kuery"}, "label": lab}
                                   for lab, q in buckets]}}


def col_count(label: str = "Papers") -> dict[str, Any]:
    return {"label": label, "customLabel": True, "dataType": "number", "operationType": "count",
            "sourceField": "___records___", "isBucketed": False, "scale": "ratio", "params": {"emptyAsNull": False}}


def col_unique(field: str, label: str) -> dict[str, Any]:
    return {"label": label, "customLabel": True, "dataType": "number", "operationType": "unique_count",
            "sourceField": field, "isBucketed": False, "scale": "ratio", "params": {"emptyAsNull": False}}


# ---------------------------------------------------------------- Lens saved objects

def _lens(obj_id: str, title: str, vis_type: str, columns: dict[str, dict], visualization: dict) -> dict[str, Any]:
    return {
        "type": "lens",
        "id": obj_id,
        "attributes": {
            "title": title,
            "description": "",
            "visualizationType": vis_type,
            "state": {
                "datasourceStates": {"formBased": {"layers": {LAYER: {
                    "columns": columns, "columnOrder": list(columns), "incompleteColumns": {}}}}},
                "visualization": visualization,
                "query": {"query": "", "language": "kuery"},
                "filters": [],
                "adHocDataViews": {},
                "internalReferences": [],
            },
        },
        "references": [{"type": "index-pattern", "id": DATA_VIEW_ID,
                        "name": f"indexpattern-datasource-layer-{LAYER}"}],
    }


def _xy(obj_id: str, title: str, series: str, columns: dict, x: str, y: str, split: str | None) -> dict:
    layer = {"layerId": LAYER, "layerType": "data", "seriesType": series, "xAccessor": x, "accessors": [y]}
    if split:
        layer["splitAccessor"] = split
    vis = {"legend": {"isVisible": True, "position": "right"}, "valueLabels": "hide",
           "preferredSeriesType": series, "layers": [layer]}
    return _lens(obj_id, title, "lnsXY", columns, vis)


def panels() -> list[dict[str, Any]]:
    """The seven panels of kibana/README.md, in layout order."""
    out = []
    out.append(_lens("ss-papers-in-view", "Papers in view", "lnsMetric",
                     {"n": col_count("Papers"), "a": col_unique("authors.keyword", "Distinct authors (approx.)")},
                     {"layerId": LAYER, "layerType": "data", "metricAccessor": "n", "secondaryMetricAccessor": "a"}))
    out.append(_xy("ss-papers-per-year-by-field", "Papers per year by field", "bar_stacked",
                   {"x": col_date_year(), "s": col_terms("group_name", "Field", 8, "y"), "y": col_count()},
                   x="x", y="y", split="s"))
    out.append(_xy("ss-field-share-over-time", "Share of each field over time", "area_percentage_stacked",
                   {"x": col_date_year(), "s": col_terms("group_name", "Field", 8, "y"), "y": col_count()},
                   x="x", y="y", split="s"))
    out.append(_xy("ss-top-categories", "Top categories", "bar_horizontal",
                   {"x": col_terms("primary_category", "Primary category", 15, "y"), "y": col_count()},
                   x="x", y="y", split=None))
    out.append(_lens("ss-top-authors", "Top authors", "lnsDatatable",
                     {"a": col_terms("authors.keyword", "Author", 20, "n"), "n": col_count()},
                     {"layerId": LAYER, "layerType": "data", "columns": [{"columnId": "a"}, {"columnId": "n"}]}))
    out.append(_xy("ss-doi-coverage", "DOI coverage over time", "bar_percentage_stacked",
                   {"x": col_date_year(), "s": col_terms("has_doi", "DOI", 2, "y"), "y": col_count()},
                   x="x", y="y", split="s"))
    # journal_ref is a text field: the has_journal_ref runtime field must read _source for every paper
    # (14.3 s on 250k papers, lean cluster). An indexed exists query via KQL filters took 4.7 s (~3x).
    out.append(_xy("ss-journal-vs-preprint", "Journal-published vs preprint only", "bar_percentage_stacked",
                   {"x": col_date_year(),
                    "s": col_filters("Status", [("Journal ref", "journal_ref:*"),
                                                ("Preprint only", "not journal_ref:*")]),
                    "y": col_count()},
                   x="x", y="y", split="s"))
    return out


# grid: 48 columns wide; (x, y, w, h) per panel, same order as panels()
LAYOUT = [(0, 0, 12, 12), (12, 0, 36, 12), (0, 12, 24, 14), (24, 12, 24, 14),
          (0, 26, 16, 16), (16, 26, 16, 16), (32, 26, 16, 16)]


def dashboard(lens: list[dict[str, Any]]) -> dict[str, Any]:
    """Dashboard saved object referencing the Lens panels by id."""
    panels_json, refs = [], []
    for i, (obj, (x, y, w, h)) in enumerate(zip(lens, LAYOUT)):
        pid = f"p{i + 1}"
        panels_json.append({"type": "lens", "panelIndex": pid, "gridData": {"x": x, "y": y, "w": w, "h": h, "i": pid},
                            "embeddableConfig": {"enhancements": {}}, "panelRefName": f"panel_{pid}"})
        refs.append({"type": "lens", "id": obj["id"], "name": f"{pid}:panel_{pid}"})
    search_source = {"query": {"query": "", "language": "kuery"}, "filter": []}
    return {
        "type": "dashboard",
        "id": DASHBOARD_ID,
        "attributes": {
            "title": DASHBOARD_TITLE,
            "description": "arXiv publication trends by field, category and author (T18). Generated by "
                           "scholarsearch/kibana_dashboard.py; time range 1990 -> now.",
            "panelsJSON": json.dumps(panels_json),
            "optionsJSON": json.dumps({"useMargins": True, "syncColors": True, "syncCursor": True,
                                       "syncTooltips": False, "hidePanelTitles": False}),
            "timeRestore": True,
            "timeFrom": "1990-01-01T00:00:00.000Z",
            "timeTo": "now",
            "refreshInterval": {"pause": True, "value": 60000},
            "kibanaSavedObjectMeta": {"searchSourceJSON": json.dumps(search_source)},
        },
        "references": refs,
    }


def build_objects() -> list[dict[str, Any]]:
    lens = panels()
    return [*lens, dashboard(lens)]


def to_ndjson(objects: list[dict[str, Any]]) -> str:
    return "".join(json.dumps(o, sort_keys=True) + "\n" for o in objects)
