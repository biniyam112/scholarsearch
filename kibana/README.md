# kibana/

Owner: **Biniyam** (T18). Publication-trend dashboards over the `papers` alias. The trend aggregations behind them are described in DESIGN.md §7.4.

| File | What |
|---|---|
| `dashboards.ndjson` | Exported saved objects: the data view, the dashboard and its panels. Commit it after every dashboard change. |
| `../scholarsearch/kibana.py` | `status`, `data-view`, `export` and `import`, using Kibana's HTTP API with no extra dependencies |

## Recreate the dashboards on a fresh cluster

```powershell
python -m scholarsearch.kibana data-view   # data view `scholarsearch-papers` on alias `papers`, time field `published`
python -m scholarsearch.kibana import      # kibana/dashboards.ndjson -> Kibana (overwrites)
python -m scholarsearch.kibana status      # lists the "ScholarSearch*" dashboards
```

Then open http://localhost:5601, go to Dashboards, and pick **ScholarSearch: publication trends**. Set the time picker to **1990 → now**, because arXiv starts in 1991.

## Data view

| Field | Kind | Used for |
|---|---|---|
| `published` | time field | every time-based panel |
| `group_name` | runtime keyword: `groups` → "Computer Science", "Physics", … (from `scholarsearch/taxonomy.py`) | readable legends |
| `has_doi` | runtime keyword: "with DOI" / "no DOI" | DOI-coverage panel |
| `has_journal_ref` | runtime keyword: "journal ref" / "preprint only" | publication-status panel |

The runtime fields are computed at query time, so they cost no index space. The mapping stays as frozen in DESIGN.md §3.

## Panel spec (build once in the UI, then `export`)

Create one dashboard titled **`ScholarSearch: publication trends`**. The title must start with `ScholarSearch`, because `export` keeps only those dashboards. Every panel is a Lens visualization on the `ScholarSearch papers` data view.

| # | Panel title | Lens type | Horizontal axis | Vertical axis | Breakdown / notes |
|---|---|---|---|---|---|
| 1 | Papers in view | Metric | – | Count | add secondary metric: Unique count of `authors.keyword` ("distinct authors", approximate) |
| 2 | Papers per year by field | Bar, stacked | `published`, yearly interval | Count | `group_name`, top 8 |
| 3 | Share of each field over time | Area, percentage | `published`, yearly | Count | `group_name`, top 8 |
| 4 | Top categories | Bar, horizontal | Count | – | `primary_category`, top 15, sorted by count |
| 5 | Top authors | Table | – | – | rows: `authors.keyword`, top 20; metric: Count |
| 6 | DOI coverage over time | Bar, percentage | `published`, yearly | Count | `has_doi` |
| 7 | Journal-published vs preprint only | Bar, percentage | `published`, yearly | Count | `has_journal_ref` |

**Controls** (Add panel → Controls): options lists on `group_name` and `primary_category`. Selecting "Computer Science" then narrows panels 4–7, which is the "top authors in a field" view from T18.

Save the dashboard, then run:

```powershell
python -m scholarsearch.kibana export      # -> kibana/dashboards.ndjson (only ScholarSearch dashboards and what they reference)
git add kibana/dashboards.ndjson
```

## Notes

- Point the data view at the **alias** (`papers`), not at `papers-v1`. After T13 swaps the alias to `papers-v2`, the dashboards follow automatically.
- Panel 1's distinct-author count uses the `cardinality` aggregation (HyperLogLog++). It's approximate, so say so in the report.
- Kibana needs about 1 GB of RAM. Stop it during benchmark runs (see `bench/README.md`).
