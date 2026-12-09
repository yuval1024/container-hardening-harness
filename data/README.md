# data/

## `dockerhub-pulls-2026-01.csv`

A snapshot of Docker Hub pull counts, kept only to show where the images in
[`catalog.yaml`](../catalog.yaml) sit in popularity.

| | |
|---|---|
| Collected | 2026-01-29 and 2026-01-30 |
| Source | Docker Hub's public catalog search and repository API |
| Metric | `pull_count`: lifetime pulls of the repository, as reported by Docker Hub |
| Repositories collected | 18,945 |
| Rows in this file | the 1,000 with the highest pull count |
| Columns | `rank`, `repository` (`library/nginx`, `coredns/coredns`), `pull_count` |

`rank` is the position inside this collection. The pull count at rank 1,000 is 5,074,849;
at rank 10,000 of the full collection it is 16,676.

### This is not a complete ranking

The catalog search returns a bounded number of results per category, so some popular
repositories were never collected. Concrete example: `prom/prometheus` is not in the
collection at all, although Docker Hub reported more than 2 billion pulls for it on
2026-12-08, which is more than all but 35 rows of this file.

Do not read a missing repository as "unpopular", and do not quote a rank from this file
as a Docker Hub rank.

### Using it

```bash
# Offline: rank and pull count from the snapshot, or "not in snapshot"
python3 tools/dockerhub_pulls.py --snapshot data/dockerhub-pulls-2026-01.csv nginx prom/prometheus

# Every upstream image of the catalog, offline
python3 tools/dockerhub_pulls.py --snapshot data/dockerhub-pulls-2026-01.csv --catalog

# Current counts from the Docker Hub API (one request per repository, one per second)
python3 tools/dockerhub_pulls.py nginx prom/prometheus
```

## `cve-compare-2026-12-09/`

The recorded output of `tools/cve_compare.py --all-branches` behind the tables in the root
README and in `wiki/results.md`: `results.json` (one summary per version directory, with the
scanner version and database date) and `table.md`. Trivy 0.77.0, vulnerability database
updated 2026-12-08, images built and scanned 2026-12-09 on `linux/amd64`.

```bash
python3 tools/results_summary.py --out data/cve-compare-2026-12-09                  # README table
python3 tools/results_summary.py --out data/cve-compare-2026-12-09 --all-versions   # wiki table
```

The raw Trivy reports are not committed; re-create them with
`python3 tools/cve_compare.py --out <dir> --all-branches`.
