# Architecture — agent/compact migration

## Compact context format

The Go prep engine normalizes each record then, in `agent` mode, emits a compact context:
- `x`: preformatted `Label: value` facts for the whole record;
- `media`: `[display text, external link]` rows (media binaries not stored; URIs omitted for image media);
- `rel`: related record `[label, url]` rows.
- `bh`: sanitized article HTML where applicable.
- Shared header keys: `f`, `fl`, `id`, `num`, `rid`, `url`, `t`, `th`, `m`, `ln`, `lu`, `mod`, plus precomputed flags `hm`, `mc`, `hr`, `hb`, `hln`, `hlu`, `ht` used by the template.

This avoids emitting dozens of empty default fields per record while preserving all record facts. The faithful repo uses the same preformatted facts approach with family-specific narrative fields and richer page layout. Preparation uses GOGC=400 by default, fast simple-string cleaning, cached sorted raw keys, family-specific defaults and pre-created family context directories; optional `--cpuprofile`/`--memprofile` flags support profiling.

## Templates and filesystem topology

- All four families use one self-contained `templates/record.html` (head, masthead, record markup and footer inlined) to avoid parsing partials per page; `templates/partials/*` remain for static pages.
- One CSS file (`public/assets/agent.css`, no images/fonts/remote URLs). Search page JS is shared.
- Same flat-family output/context topology as the faithful migration: all pages for a family in `public/{family}/`, contexts in `generated/data/routes/{family}/`; no per-record wrapper directories; `optional-content: true`; one `@content` per template.
- `build-threads: 4` matches the 4-vCPU migration host.

## Preview

`scripts/preview_change.py` invokes the Go engine with `--preview-event` to produce one compact context, builds a temporary Nift project from copied templates/assets and a one-entry tracked registry, and writes the preview HTML under `.build/previews/`. Live tracked registry, outputs, contexts and search DB are untouched. The same tool works in the faithful repo.

## Search architecture

Contentless SQLite FTS5 (`content='', contentless_delete=1`) + facet table behind `scripts/search_server.py`, same `/api/search` contract as faithful; static pages and search lifecycle remain independent. The demo server uses HTTP/1.1 and a bounded response LRU cache (`X-Search-Cache: hit|miss`). See faithful architecture doc for the comparison with static sharded browser indexes.

## Incremental updates

`prepare.py --changed` updates compact contexts/registry/routes/search source and emits old/new search change rows. Update-only events skip tracked/base-page rewrites; count changes regenerate base pages. `update_search.py` applies explicit contentless-FTS delete/insert and facet deltas (no triggers). `verify_incremental.py` checks update/add/delete batches and exact rollback state.

## Base entry pages

`/` (home), `/collections` (collection pathway and scope note), `/developers` (source API and experimental interface), `/search`, `/about`, `/licences`, `/aquarium` (upstream fixed alias to `articles/15019`) and `/closewindow` (utility page). Aggregate upstream `/collections/{id}` records are not in the acquired public API families and are explicitly out of scope rather than invented.
