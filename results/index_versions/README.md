# results/index_versions/ (T13)

Run on the 3-node lean dev cluster (512 MB heaps), 300,000 CS papers; `papers-v2` has the vectors joined from
`cs300k-minilm.parquet`. Sizes do not depend on the heap size. Latencies do, so they are dev-profile numbers.

| File | What | Use it for |
|---|---|---|
| `papers-v2.sizes-settled.json` | Store sizes of v1 and v2 after background merges settled; vector cost 601 MB (2,005 B/paper), +4.6% vs the DESIGN §3.4 estimate of 575 MB | **the cost of vectors** |
| `papers-v2.swap-test.json` | 4 alias swaps under continuous load: 252 requests, 0 failed, 28-69 requests per window, each swap verified | **zero-downtime evidence** |
| `papers-v2.json` | The build run's own record: verification, per-field `_disk_usage` (embedding field 594 MB) | field-level breakdown only |

`papers-v2.json` is kept as the record of the build, but two of its sections are superseded:
- its store-based `vector_cost_pri_bytes` (854 MB) was measured right after the bulk load, before merges finished, so it is too high;
- its `swap` section saw only 2 requests around the swap, which proves nothing. Use the swap-test file.
