# arXiv data profile (T03)

Profile of the arXiv metadata snapshot that feeds ingestion (T07) and the
embedding subset (T12). The archive → group taxonomy lives in
[`scholarsearch/taxonomy.py`](../scholarsearch/taxonomy.py); the subset lists are
built by [`scholarsearch/subsets.py`](../scholarsearch/subsets.py); the numbers
below are produced by [`scholarsearch/profile_data.py`](../scholarsearch/profile_data.py).

> **Status:** scripts landed; the measured numbers are filled in once the
> snapshot is downloaded (it is ~4 GB and gitignored — not committed). Run the
> three commands under "Reproduce" and paste the generated section in.

## Get the snapshot

The dataset is the arXiv metadata snapshot (Cornell University, CC0). Download
`arxiv-metadata-oai-snapshot.json` to `data/raw/` (e.g. from the Kaggle dataset
`Cornell-University/arxiv`), then record below:

| Field | Value |
|---|---|
| Snapshot date | _pending_ |
| Record count | _pending_ |
| File size | _pending_ |
| SHA-256 (optional) | _pending_ |

## What we profile and why

| Metric | Why it matters | Design link |
|---|---|---|
| Null rate of `doi`, `journal-ref`, `comments`, `license` | These are left out of the document when null (never stored as `null`/`""`), so `exists` filters are meaningful | §3.2 |
| Authors per paper (max, p99, mean) | Justifies the flat `authors` array over a `nested` mapping (~4/paper) | §3.1 |
| Categories per paper (max, mean) | Sizing the `categories`/`archives`/`groups` keyword arrays | §3.2 |
| Primary category by group | Confirms the taxonomy covers the corpus; flags unknown archives | §3.2 |
| Abstract length in MiniLM word pieces (% over 256) | MiniLM truncates at 256; tells us how many abstracts lose their tail | §6.3 |
| `categories[0]` spot-check | Verifies the "first category is primary" assumption against arxiv.org | §2 |

## Subsets

Deterministic, nested, hash-based (not file order — that would bias toward old
papers, §6.2). Selection orders candidates by `(sha1(id) mod 1000, id)` and takes
the first N, so `250k ⊂ 1M ⊂ full` exactly and both laptops get identical lists.

| Subset | Size | Selection |
|---|---|---|
| `ids-250k.txt` | 250,000 | first N of the full corpus |
| `ids-1m.txt` | 1,000,000 | first N of the full corpus (contains the 250k) |
| `ids-cs300k.txt` | ~300,000 | first N of papers whose primary category is `cs.*` |

`manifest.json` records each list's count and a sha256, so a teammate can diff
their run against this one.

## Reproduce

```bash
# 1. taxonomy / subset / profile scripts are in the scholarsearch package
pip install -e .

# 2. build the nested subset ID lists -> data/subsets/ (gitignored)
python -m scholarsearch.subsets --snapshot data/raw/arxiv-metadata-oai-snapshot.json

# 3. profile the snapshot and append the measured section to this file
python -m scholarsearch.profile_data \
    --snapshot data/raw/arxiv-metadata-oai-snapshot.json \
    --out docs/data-profile.md --word-pieces
```

<!-- The "## Measured profile" section is appended here by profile_data.py. -->
