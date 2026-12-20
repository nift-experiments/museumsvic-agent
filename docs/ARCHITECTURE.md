# Architecture — agent/compact migration

## Compact context format

The Go prep engine normalizes each record then, in `agent` mode, emits a compact context:
- `x`: ordered `[label, value]` fact rows containing all public metadata: core fields, curatorial narratives, arrays joined as strings, associations/dimensions/taxonomy/event/site/storage/author rows flattened to readable values, and domain-specific details.
- `media`: fixed-arity row arrays `[type,id,caption,alt,rights,licenceName,creators,width,height,link]` (media binaries not stored; URIs omitted for image media).
- `rel`: related record `[label, url]` rows.
- `bh`: sanitized article HTML where applicable.
- Shared header keys: `f`, `fl`, `id`, `num`, `rid`, `url`, `t`, `th`, `m`, `licence`, `mod`.

This avoids emitting dozens of empty default fields per record (Nift requires referenced members to exist) while preserving all record facts. Compare with the faithful repo's typed contexts: sample 32k-item measurements showed smaller contexts, smaller pages and faster builds.

## Templates and filesystem topology

- All four record templates are thin wrappers around `templates/partials/record_agent.html`; shared head/header/footer partials are minimal markup.
- One CSS file (`public/assets/agent.css`, no images/fonts/remote URLs). Search page JS is shared.
- Same flat-family output/context topology as the faithful migration: all pages for a family in `public/{family}/`, contexts in `generated/data/routes/{family}/`; no per-record wrapper directories; `optional-content: true`; one `@content` per template.
- `build-threads: 4` matches the 4-vCPU migration host.

## Preview

`scripts/preview_change.py` invokes the Go engine with `--preview-event` to produce one compact context, builds a temporary Nift project from copied templates/assets and a one-entry tracked registry, and writes the preview HTML under `.build/previews/`. Live tracked registry, outputs, contexts and search DB are untouched. The same tool works in the faithful repo.

## Search architecture

SQLite FTS5 + facet table behind `scripts/search_server.py`, same `/api/search` contract as faithful; static pages and search lifecycle remain independent. See faithful architecture doc for the comparison with static sharded browser indexes.

## Incremental updates

`prepare.py --changed` updates compact contexts/registry/routes/search source and emits old/new search change rows. `update_search.py` applies row/FTS/facet deltas. `verify_incremental.py` checks update/add/delete batches and exact rollback state.

## Base entry pages

`/` (home), `/collections` (collection pathway and scope note), `/developers` (source API and experimental interface), `/search`, `/about`, `/licences`, `/aquarium` (upstream fixed alias to `articles/15019`) and `/closewindow` (utility page). Aggregate upstream `/collections/{id}` records are not in the acquired public API families and are explicitly out of scope rather than invented.
