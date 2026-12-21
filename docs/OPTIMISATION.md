# Optimisation campaign report — agent

## Scope and constraints

This campaign optimised the existing agent Museums Victoria migration on the same full 1,438,209-record public API snapshot, using official **Nift v4.18.0** and **no Nift core changes**. The raw snapshot was re-acquired because the previous temporary host was deleted before retaining it; the new acquisition completed 14,384 API pages (221 MB gzip; ~4.97 GB uncompressed JSON) and passed `--validate-only` in 92.99 s (1,438,209 unique records; 115,478 items, 1,318,776 specimens, 1,541 species, 2,414 articles). No media binaries were fetched, stored or hotlinked.

All numbers below are wall-clock measurements from one fresh Sydney Linode `g6-dedicated-4` (4 vCPU, 8 GiB RAM, 157 GB disk, AMD EPYC 7713, Ubuntu 24.04.5, kernel 6.8.0-155-generic). Baseline runs used 4 preparation workers and the original source; optimised runs used 8 workers and the optimised source. Nift used `build-threads: 4` in both. Peak RSS is GNU `/usr/bin/time -v` waited-child high-water RSS.

## What changed

- **Go preparation:** fast simple-string cleaning, cached sorted raw field keys, family-specific defaults, skipped agent defaults, pre-created family context directories, optional CPU/memory profiles, GOGC default 400 for the short-lived preparation process, and parallel preparation with 8 workers on the 4-vCPU host.
- **Faithful context/template:** narrative/core fields plus a readable preformatted `facts` string and preformatted media rows (`mr`), with no per-record default object; all record templates are self-contained (partials inlined) and use precomputed flags.
- **Agent context/template:** one readable preformatted facts string `x`, flattened `[display, link]` media rows, related rows, precomputed flags, and one self-contained `templates/record.html` shared by all four families.
- **Tracked registry and incremental path:** line-oriented tracked registry with blank per-record titles, streaming tracked membership/rewrite, update-only skip of tracked/base-page rewrites, base-page regeneration only on count changes, and explicit update/add/delete validation.
- **Search:** contentless FTS5 (`content='', contentless_delete=1`) with metadata-only rows, explicit delete/insert updates (no triggers), SQLite threads/cache tuning, HTTP/1.1 response cache keyed by query + DB mtime/size (`X-Search-Cache`), `CROSS JOIN` FTS plan, and Nagle disabled in the demo server.
- **Verification/docs:** incremental verifier understands both media schema variants; stale ghost-context cleanup; docs updated for the new context/template/search formats.

## Full-corpus results (same host, baseline → optimised)

| Stage / metric | Faithful baseline | Faithful optimised | Agent baseline | Agent optimised |
|---|---:|---:|---:|---:|
| Go preparation | 258.92 s | **200.10 s** (-22.7%) | 234.92 s | **180.12 s** (-23.3%) |
| Nift full build (`build --all`) | 977.78 s | **532.35 s** (-45.6%) | 859.60 s | **496.72 s** (-42.2%) |
| Search index build | 88.61 s | **87.32 s** (-1.5%) | 90.17 s | **94.98 s** (+5.3%) |
| Complete pipeline (sum of three stages) | 1,325.31 s | **819.77 s** (-38.1%) | 1,184.69 s | **771.82 s** (-34.9%) |
| Verification (independent) | 209.36 s | 152.45 s | 220.14 s | 162.14 s |
| Steady warm no-op median | 9.82 s | **7.89 s** (-19.7%) | 8.74 s | **7.82 s** (-10.5%) |
| Incremental verification (combined batches) | 78.19 s | 56.91 s | 79.39 s | 59.95 s |
| Preparation context bytes | 3.648 GB | **2.796 GB** (-23.3%) | 2.745 GB | **2.564 GB** (-6.6%) |
| Published static output (`du -sb`) | 8.470 GB | **6.951 GB** (-17.9%) | 5.835 GB | **5.157 GB** (-11.6%) |
| Generated tree | 7.742 GB | **5.968 GB** (-22.9%) | 6.838 GB | **5.997 GB** (-12.3%) |
| `.nift` state | 2.237 GB | **1.465 GB** (-34.5%) | 2.134 GB | **1.428 GB** (-33.1%) |
| Search database | 2.379 GB | **1.457 GB** (-38.8%) | 2.379 GB | **1.615 GB** (-32.1%) |
| Nift full-build peak RSS | 2,062 MiB | **1,436 MiB** (-30.4%) | 1,992 MiB | **1,406 MiB** (-29.4%) |
| Preparation peak RSS | 74.7 MiB | 275.6 MiB | 70.7 MiB | 282.1 MiB |

The preparation RSS increase is the deliberate GOGC=400 / 8-worker trade-off; full-build and no-op memory both fell substantially. Full-build RSS met the `<1500 MiB` faithful target and missed the `<1000 MiB` agent target.

## Aggressive target status

| Target | Faithful | Agent | Status |
|---|---:|---:|---|
| Preparation `<100 s / <60 s` | 200.10 s | 180.12 s | missed |
| Nift full build `<300 s / <180 s` | 532.35 s | 496.72 s | missed |
| Complete pipeline `<450 s / <300 s` | 819.77 s | 771.82 s | missed |
| Warm no-op `<5 s / <3 s` | 7.89 s | 7.82 s | missed |
| Immediate post-full edit `<15 s / <8 s` | 11.05 s | 11.16 s | faithful passed, agent missed |
| Single Nift edit `<6 s / <4 s` | ~9.9 s | ~10.0 s | missed (Nift no-op scan dominates) |
| Complete edit `<10 s / <5 s` | 11.05 s | 11.16 s | missed |
| Add/delete `<12 s / <6 s` | 11.94 / 12.52 s | 12.07 / 12.86 s | mixed; agent missed |
| Incremental RSS `<400 / <300 MiB` | ~598–621 MiB | ~598 MiB | missed |
| Full-build RSS `<1500 / <1000 MiB` | 1,436 MiB | 1,406 MiB | faithful passed, agent missed |
| Search build `<60 s / <30 s` | 87.32 s | 94.98 s | missed |
| Search throughput `>200 / >500 req/s` | wrk 4,089 req/s (ab 290) | wrk 3,840 req/s (ab 288) | passed on keep-alive wrk; ab agent missed |

## Incremental scenarios (optimised full corpus)

| Scenario | Faithful wall | Faithful RSS | Agent wall | Agent RSS |
|---|---:|---:|---:|---:|
| Single update (complete pipeline) | 11.05 s | 598 MiB | 11.16 s | 598 MiB |
| Revert update | 10.42 s | 598 MiB | 10.25 s | 598 MiB |
| Add record | 11.94 s | 709 MiB | 12.07 s | 709 MiB |
| Delete record | 12.52 s | 709 MiB | 12.86 s | 718 MiB |
| Shared template edit (all record pages) | 520.46 s | 1,121 MiB | 486.88 s | 1,086 MiB |
| Fully dirty incremental (`rm .nift/public`) | 543.40 s | 1,556 MiB | 525.21 s | 1,555 MiB |

Single update is now ~11 s because Nift's warm scan of 1.44M tracked pages is ~8 s; preparation of the changed record is ~0.7–1.0 s and search update is <0.1 s. Incremental verification passes update/add/delete/revert with exact counts/facets restored.

## Serving and search

Nginx served static pages and proxied `/api/` to the Python SQLite service. `wrk` used keep-alive; `ab` used non-keep-alive connections. Search cache miss/hit headers were verified (`X-Search-Cache: miss` then `hit`). Search query throughput improved from 27.9/33.1 req/s (`wrk`, faithful/agent) to 4,089/3,840 req/s; `ab` improved from 20.1/27.4 to 289.6/288.1 req/s. Static record serving was ~40k req/s with `wrk` in both baseline and optimised runs; `ab` record smoke numbers varied with host writeback (~6.4k–8.5k req/s) and are not used as a capacity claim. HTTP browser checks passed (pages, notices, media rules, search API); headless Chromium was unavailable on this host and was recorded as skipped.

## Scaling and NHM readiness

Synthetic topology tests used unique contexts and one self-contained Nift template:

| Pages | Nift build | Peak RSS | Public output | `.nift` state | Host inodes used after build |
|---:|---:|---:|---:|---:|---:|
| 1,000,000 | 247.4 s | 866 MiB | 295 MB | 931 MB | 3.13M |
| 2,000,000 | 538.0 s | 1,719 MiB | 590 MB | 1.86 GB | 6.13M |
| 3,000,000 | 826.7 s | 2,581 MiB | 885 MB | 2.79 GB | 9.13M |

Build time scales linearly at ~0.27–0.28 ms/page wall; RSS scales at ~0.84 GiB per million pages. A 6.3M-page build would require roughly 19M inodes (contexts + public pages + Nift sidecar), exceeding this host's 10.37M total inode limit; it was therefore not attempted. Estimated requirements for 6.3M pages: ~1,750 s Nift build, ~5.5 GiB RSS, and a host with >20M inodes and >20 GB free disk for this topology. This is a topology/host-sizing result, not a full NHM content migration.

## Correctness evidence

- Full verification passed for both optimized migrations (routes/files/contexts/media/notice scans/search integrity/deep samples).
- Raw-record parity sample passed (`verify_parity.py`, 25 per family, zero missing field occurrences).
- Incremental verification passed update/add/delete/revert and invalid-event rejection with exact counts/facets restored.
- Search cache miss/hit and query correctness passed; HTTP browser smoke passed; headless Chromium unavailable.
- No Nift core files were modified; official v4.18.0 binary remained in use.

## Nift core / v4.19 decision

Profiling on the optimized full-template sample showed template expression parsing/evaluation around 10% of CPU, with the remainder spread across allocation/string handling, filesystem syscalls, JSON/tracked-registry work and output writes. There is no single low-risk, general-purpose core change that closes the remaining full-build, no-op, incremental-scan or preparation gaps without a dedicated core campaign. The targets missed here are dominated by Nift's per-page template evaluation + 1.44M-file scan/write path and by Go JSON/file-system costs; v4.19 core work should focus on prepared template expression execution/caching and faster tracked/sidecar validation, plus a faster raw-JSON preparation path if the preparation target remains required.

## Residual gaps and next steps

- Keep official Nift v4.18.0 for this publication; do not claim the aggressive full-build/no-op/preparation targets were met.
- If the remaining targets are mandatory, open a separate Nift v4.19 campaign with prepared template expression caching and faster tracked/sidecar validation, full certification/regression gates, and a larger synthetic host for 6.3M-page validation.
- Production still needs a dedicated/managed search tier, institutional media-rights review, and a real private-CMS connector; none is invented here.
- Raw snapshot retention: re-acquire/copy outside git before deleting the temporary host; do not commit raw pages or generated output.
