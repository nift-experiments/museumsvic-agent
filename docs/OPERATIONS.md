# Operations and verification

## Server (Ubuntu 24.04, 4 vCPU, 8 GiB, 157 GB disk)

Install: Go, Python 3, SQLite 3, Nginx, rsync; official Nift v4.18.0 binary at `/root/bin/nift`.
Raw snapshot at `/root/data/mv/raw` with `/root/data/mv/snapshot.json`.

Nginx clean-URL configuration:

```nginx
server {
  listen 80;
  root /root/repos/museumsvic/public;
  index index.html;
  location /api/ { proxy_pass http://127.0.0.1:8090; proxy_set_header Host $host; }
  location / { try_files $uri $uri.html $uri/ =404; }
  location /assets/ { try_files $uri =404; }
  location ~* \.sqlite$ { return 404; }
}
```

Search service: `python3 scripts/search_server.py --bind 127.0.0.1 --port 8090` under a process supervisor. The demo service uses read-only SQLite connections with a per-thread cache; production should isolate search on a dedicated service/engine.

## Pipeline commands

- Full: `NIFT_BIN=/root/bin/nift python3 scripts/build.py --cold --skip-prepare` (add `--raw`/prepare args for fresh import).
- Incremental: `NIFT_BIN=/root/bin/nift python3 scripts/incremental.py --event event.json`.
- Preview: `NIFT_BIN=/root/bin/nift python3 scripts/preview_change.py --event event.json`.
- Verify: `python3 scripts/verify.py --raw /root/data/mv/raw`.
- Incremental verification: `NIFT_BIN=/root/bin/nift python3 scripts/verify_incremental.py --raw /root/data/mv/raw`.

## Verification coverage

`scripts/verify.py` checks:
- raw page/record completeness when snapshot is present (authoritative full check via `fetch_data.py --validate-only`);
- tracked page count, unique tracked names, route registry uniqueness and family counts against preparation metadata;
- context file counts per family, existence of every rendered output page for every route, non-empty outputs;
- deep sample of pages: URL/context consistency, title markers, independence notice, no remote media elements;
- whole-tree ripgrep scan for `<img>`, `<audio>`, `<video>`, `<source>`, `content/media/` and for pages missing the notice;
- search database integrity, record/FTS counts per family, sample FTS query.

`scripts/verify_incremental.py` checks:
- multi-event batch: update existing record (summary + media caption + relationship), add temporary record;
- rebuilt output/context, related link appearance, media metadata update, search FTS visibility, facet increment, counts/tracked changes;
- second batch: revert original record and delete temporary record, verifying output/context/tracked/routes/search/facets return exactly to initial state;
- an invalid update fails without changing counts.
