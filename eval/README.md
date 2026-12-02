# eval/

Owners: **Bereket** (harness, T21). The queries and judgments are joint (T20). See docs/DESIGN.md §8.1.

| File | What |
|---|---|
| `queries.yaml` | The 30 test queries (10 exact-term, 10 paraphrase, 10 mixed), each with a one-line information need |
| `pool.py` | Pooling → blind judging sheets → `qrels.txt` |
| `pool.json` | Which search mode returned which paper (written by `pool`) |
| `judging/biniyam.csv`, `judging/bereket.csv` | The judging sheets |
| `qrels.txt` | TREC qrels (`qid 0 arxiv_id grade`) |

## Steps

1. **Pool.** This needs `papers-v2` with the embeddings (T13), so keyword, vector and hybrid all run on the same CS papers:
   ```powershell
   python eval/pool.py pool
   ```
   For each query it takes the top 10 from each mode, merges them (30 papers at most), shuffles them with a fixed seed, and hides which mode found each paper.
2. **Judge.** Open your sheet in Excel or LibreOffice and fill the `grade` column, judging each paper against the query's `need`:
   - 2 = directly about the need
   - 1 = partly or closely related
   - 0 = not relevant

   The split is: Biniyam q01–q15, Bereket q16–q30, and both judge q01–q05.
3. **Build the qrels:**
   ```powershell
   python eval/pool.py qrels
   ```
   This writes `qrels.txt` from each query's assigned judge: Biniyam for q01–q15, Bereket for q16–q30. Bereket's grades for q01–q05 are used only for the agreement figure in T21. It lists any pooled paper that's still ungraded; the done-when is that none is left.

`pool` refuses to overwrite a sheet that already exists, so grades can't be lost by pooling again.
