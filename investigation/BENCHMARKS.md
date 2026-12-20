# Benchmarks — Compact agent-oriented migration

Measured on one fresh Linode **g6-dedicated-4** in **ap-southeast (Sydney, AU)** on 20 December 2026: 4 vCPU / 7.8 GiB RAM / 157 GB disk, Ubuntu 24.04.5 LTS, kernel `6.8.0-155-generic`, CPU AMD EPYC 7713 64-Core Processor. Nift v4.18.0 Linux binary SHA-256 `6e4b9421eda337f204544ba4cea11d361a80fed7645b82f4543cd6141855b9af`.

## Full corpus (1,438,209 genuine records)

| Operation | Measured |
| --- | ---: |
| Go preparation (4 workers) | 217.86 s wall; 72.8 MiB peak RSS |
| Nift `build --all` | 855.86 s wall; 1982.7 MiB peak RSS |
| SQLite FTS5 search index build | 92.98 s wall; 244.7 MiB peak RSS; database 2.38 GB |
| Complete pipeline (prepare + Nift + search) | 1166.70 s |
| Independent verification (excluded from pipeline) | 198.73 s |
| Steady warm no-op median (3 measured runs) | 8.08 s; 584.1 MiB peak RSS |
| Context bytes written by preparation | 2.74 GB |
| Published static output (`du -sb public`) | 5.83 GB (1438221 files) |
| Generated tree (`du -sb generated`) | 6.84 GB |
| Nift metadata tree (`du -sb .nift`) | — |

## Correctness and incremental workflow

- Route/output verification: **PASS** across 1438209 routes; whole-tree media and notice scans included.
- Raw-record parity sample: **PASS** (91 sampled records; 0 missing field occurrences).
- Incremental update/add/delete/revert batches: **PASS** (41.20 s combined measured batch time); search facets and counts return exactly to initial state.
- Isolated preview: **PASS** (live outputs and search untouched).
- Browser smoke: **PASS** over the tunneled Nginx site.

## Serving smoke

| Workload | Result |
| --- | ---: |
| Item detail (clean URL) | 8729.85 req/s; 2.291 ms mean |
| Stylesheet asset | 9252.61 req/s; 5.404 ms mean |
| Search API through Nginx | 34.52 req/s; 289.728 ms mean |

Evidence: `investigation/evidence/v4180/` (reports and measured-results.json). Raw API pages and generated pages stay outside git. No media binaries are fetched or embedded.
