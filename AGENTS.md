# Project guide

- Objective: agent/compact static migration of all public facts of Museums Victoria Collections public metadata with Nift v4.18.0; preserve licensing and media boundaries.
- Key commands: `python3 scripts/build.py --cold`, `python3 scripts/verify.py`, `python3 scripts/verify_incremental.py`, `NIFT_BIN=/root/bin/nift python3 scripts/incremental.py --event FILE`.
- Never commit raw API pages, generated outputs, `.nift/tracked.json`, `.build/` or generated SQLite databases.
- Never download or embed media binaries or remote image URLs. Preserve CC0/CC BY/record-level media rights and independence notices.
- Keep raw acquisition rate-limited and from Australia; honor Retry-After.
- Canonical Nift handover: see HANDOVER.md. This project uses `optional-content: true`, one `@content` per tracked template, exact-member JSON contexts (include defaults for every referenced key), and `inject("generated/data/routes/" + page.name + ".json")`.
