# Museums Victoria Collections — agent/compact migration experiment

Unofficial Nift Labs **agent-maintained, compact** migration of the public Museums Victoria Collections metadata into static pages built with **Nift v4.18.0**. Not affiliated with or endorsed by Museums Victoria.

## Scope

- **1,438,209 genuine public API records**: 115,478 items, 1,318,776 specimens, 1,541 species profiles, 2,414 articles.
- Same public record route surface as the faithful migration: `/items/{id}`, `/specimens/{id}`, `/species/{id}`, `/articles/{id}`, plus `/`, `/collections`, `/developers`, `/search`, `/about`, `/licences`, `/aquarium`, `/closewindow`.
- Every public metadata fact is preserved, but the architecture is deliberately compact:
  - record contexts are **compact strings** (`x`: preformatted `Label: value` facts; `media`: `[display text, external link]` rows; `rel`: link rows) rather than rich nested objects with many default keys;
  - one self-contained shared record template (`templates/record.html`, no per-page partial parses) and a small CSS payload;
  - fewer client/Search UI bytes while retaining FTS search isolation and all filters.
- Media binaries are never fetched, stored, rehosted or hotlinked; only metadata and rights statements are published. See [docs/DATA-AND-RIGHTS.md](docs/DATA-AND-RIGHTS.md).
- Incremental change sets support update/add/delete, relationships and media metadata, search facet updates, exact rollback, and **isolated preview** (`scripts/preview_change.py`) that renders a changed record in a temporary Nift project without modifying the live project.

## Architecture

```
public API JSON pages (gzip)          [data outside git]
        │
        ▼
Go preparation engine (scripts/prepare_go)
  full import / incremental change sets
  ├─ generated/data/routes/{family}/{id}.json   compact record facts x + media/related rows
  ├─ generated/search/{family}.jsonl            search source
  ├─ .nift/tracked.json                         Nift route registry
  ├─ generated/routes.jsonl                     route audit surface
  └─ generated/changes.jsonl                    incremental search change feed
        │
        ├─ Nift v4.18.0 → public/{family}/{id}.html + public/assets/agent.css (self-contained template)
        └─ build_search.py → generated/search.sqlite (contentless SQLite FTS5 + facets)
                               └─ search_server.py → /api/search
```

Design details and trade-offs: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). Operations and verification: [docs/OPERATIONS.md](docs/OPERATIONS.md).

## Reproduce

Requirements: Go ≥ 1.22, Python ≥ 3.11, Linux, Nift v4.18.0 (official binary). Raw API snapshot is outside version control at `/root/data/mv` (`MV_DATA_ROOT`/`--root` overrides).

```sh
python3 scripts/fetch_data.py --root /root/data/mv
python3 scripts/fetch_data.py --root /root/data/mv --validate-only

# Fresh full build (prepares, renders, builds search DB)
NIFT_BIN=/root/bin/nift python3 scripts/build.py --cold --raw /root/data/mv/raw
# Re-run without preparation on an existing generated tree
NIFT_BIN=/root/bin/nift python3 scripts/build.py --cold --skip-prepare

python3 scripts/verify.py --raw /root/data/mv/raw
python3 scripts/search_server.py --port 8090 &
NIFT_BIN=/root/bin/nift python3 scripts/serve.py --port 8080

NIFT_BIN=/root/bin/nift python3 scripts/incremental.py --event events/example.json
NIFT_BIN=/root/bin/nift python3 scripts/verify_incremental.py --raw /root/data/mv/raw
NIFT_BIN=/root/bin/nift python3 scripts/preview_change.py --event events/example.json
```

## Licensing

Collection data CC0; curatorial text CC BY 4.0 unless stated; media individually licensed and never redistributed. See [docs/DATA-AND-RIGHTS.md](docs/DATA-AND-RIGHTS.md). Always consult the [official Collections site](https://collections.museumsvictoria.com.au/); this experiment implies no endorsement.


## Measured results (optimised v4.18.0)

See [docs/OPTIMISATION.md](docs/OPTIMISATION.md) and `investigation/evidence/v4180/`. Summary on the same 1,438,209-record snapshot: Go preparation 180.12 s, Nift full render 496.72 s, search index 94.98 s, complete pipeline 771.82 s; steady warm no-op 7.82 s; published output 5.16 GB; Nift peak RSS 1,406 MiB; all verification checks passed. Baseline-to-optimised comparisons and remaining target gaps are in the report.
