# Data, rights and attribution

## Source

- Public API: `https://collections.museumsvictoria.com.au/api` (`items`, `specimens`, `species`, `articles`, `perpage=100`).
- Snapshot totals observed at acquisition: 115,478 items; 1,318,776 specimens; 1,541 species; 2,414 articles — **1,438,209 records**.
- Acquisition client identifies itself with a User-Agent (`Nift-MV-Migration-Experiment/1.0`) and uses smooth fixed-interval pacing (default 0.65 s, about 15.4 requests per 10 s, below the documented 20 per 10 s; smooth pacing avoids burst-window 429s), honoring `Retry-After`. API access is geo-restricted; acquisition is performed from Australia. No geolocation restriction is bypassed.
- Only JSON metadata pages are acquired. Image, audio and video binaries are never requested. Raw compressed pages live outside version control.

## Licensing

- **Collection data**: CC0 (Public Domain Dedication) as published by Museums Victoria.
- **Curatorial text and articles**: generally CC BY 4.0, unless an individual record states otherwise. Attribution to Museums Victoria and a link to the source record are appropriate for reuse.
- **Media**: each item has its own rights statement and licence (for example CC BY, Public Domain, or All Rights Reserved). This experiment does not redistribute media binaries, thumbnails or derived media, does not load remote media URLs, and grants no additional rights. Media metadata is shown for attribution and rights review only.
- **Upstream source**: the reference checkout used to inspect route/application structure is pinned at commit `f5c0ae4aabef8fdfa44782070965355c268b0ee3` with its MIT `LICENSE.md`. No upstream code is bundled in this experiment; third-party and upstream terms continue to apply to upstream material.
- **Experiment code**: independently written migration scripts/templates/styles in this repository.

## Independence and attribution

This is an unofficial Nift Labs experiment. It is not affiliated with, authorised by or endorsed by Museums Victoria. Every generated page includes this notice and links to the official Collections website. Search canonical links are local experimental paths, not claims of ownership over the official site.

## Record-level rights

Each record page displays the licence metadata present on the API record and the source metadata modification timestamp. Where the source has no record-level licence statement, the page says so rather than inventing one.
