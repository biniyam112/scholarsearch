# Final report (LaTeX)

| File | What |
|---|---|
| `main.tex` | The report. The diagrams are drawn with TikZ inside it |
| `ScholarSearch-Report.pdf` | The latest build |
| `figures/` | Charts and screenshots included by `main.tex` |
| `inputs/` | Small result files that are not under `results/` on `main` |
| `scripts/` | How the charts, screenshots and the create/read/update/delete test were made |

## Build the PDF

With any recent TeX Live or MiKTeX, from this folder:

```
latexmk -pdf -jobname=ScholarSearch-Report main.tex
```

On Overleaf, upload `main.tex` and the `figures/` folder. Commit the rebuilt PDF together with your edits.

## Remake the figures

From the repository root:

| Figure | Command | Needs |
|---|---|---|
| `scalability.pdf`, `quality.pdf`, `postgres.pdf`, `availability-a*.png` | `python report/latex/scripts/make_figures.py` | `pip install -e ".[bench]"` |
| `ui-search.png`, `ui-trends.png` | `powershell -File report/latex/scripts/screenshots.ps1` | Windows, Chrome and the web app running |

Other inputs:

- `inputs/crud-demo.json`: `python report/latex/scripts/crud_demo.py` (needs the cluster and `.env`; it creates and
  removes a temporary `bench-report-crud` index).
- `inputs/knn_tuning.csv`: the second pass of `scholarsearch.search.knn_tuning.tune()` on the 300k development index
  with 512 MB heaps. Only the recall column is used; the latencies on that laptop were too uneven.
- `inputs/quality.csv`: a copy of `results/quality.csv` from the branch `bereket/t20-judging` (commit 96d9cc5).

## Editing notes

- **Tables are typed into `main.tex`.** The script only redraws the charts. If a result changes, update both.
- If the relevance grades change, replace `inputs/quality.csv`, rerun the figure script, and update the table and text
  in the search quality subsection, the abstract and the limitations.

## Still to check before submitting

- [ ] The relevance grades are AI-assisted. Either review them, or keep the disclosure in the report.
- [ ] The full-index autocomplete figure has no committed result file. `python -m
      scholarsearch.bench.autocomplete_latency --name full-run` writes it.
- [ ] Bereket: check the data, search quality, vector settings and PostgreSQL parts.
- [ ] Both: check the team contributions table.
- [ ] The development laptop's autocomplete runs (`results/autocomplete/`) are not committed.
