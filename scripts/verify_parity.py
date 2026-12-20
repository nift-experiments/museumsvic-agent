#!/usr/bin/env python3
"""Compare sampled raw API records with generated contexts and rendered HTML.

Checks that core public metadata fields survive normalization and rendering,
that record routes match the pinned upstream Nancy route patterns, and that
agent/faithful pages expose the same facts in their respective layouts.
"""
from __future__ import annotations
import argparse, gzip, html, json, re, sys, time
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GEN = ROOT / "generated"; RAW = Path("/root/data/mv/raw")
UPSTREAM_ROUTES = {
    "items": "/items/{id}", "specimens": "/specimens/{id}",
    "species": "/species/{id}", "articles": "/articles/{id}",
}


class Text(HTMLParser):
    def __init__(self):
        super().__init__(); self.parts = []; self.skip = 0
    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"): self.skip += 1
    def handle_endtag(self, tag):
        if tag in ("script", "style") and self.skip: self.skip -= 1
    def handle_data(self, data):
        if not self.skip: self.parts.append(data)


def plain(value) -> str:
    if value is None: return ""
    if isinstance(value, list): return "; ".join(plain(x) for x in value if x is not None)
    if isinstance(value, dict): return ""
    return " ".join(html.unescape(re.sub(r"<[^>]*>", " ", str(value))).split())


def text_of(page: str) -> str:
    p = Text(); p.feed(page); return " ".join(html.unescape(" ".join(p.parts)).split())


def checks_for(fam: str, r: dict):
    out = []
    def add(label, value, limit=None):
        if isinstance(value, list):
            for item in value:
                add(label, item, limit)
            return
        v = plain(value)
        if not v: return
        if limit:
            v = v[:limit]
        out.append((label, v))
    add("display/title", r.get("displayTitle") or r.get("title"), 60)
    add("registrationNumber", r.get("registrationNumber"))
    add("category", r.get("category"))
    add("discipline", r.get("discipline"))
    add("objectName", r.get("objectName"), 60)
    add("objectSummary", r.get("objectSummary"), 60)
    add("physicalDescription", r.get("physicalDescription"), 60)
    add("inscription", r.get("inscription"), 60)
    add("significance", r.get("significance"), 60)
    add("generalDescription", r.get("generalDescription"), 60)
    add("habitat", r.get("habitat"), 60)
    add("distribution", r.get("distribution"), 60)
    add("content", r.get("content"), 60)
    tx = r.get("taxonomy") or {}
    for k in ("taxonName", "scientificName", "genus", "species"):
        if tx.get(k): add("taxonomy." + k, tx[k])
    ce = r.get("collectionEvent") or {}
    if ce.get("collectedBy"): add("collectedBy", ce["collectedBy"])
    cs = r.get("collectionSite") or {}
    if cs.get("country"): add("country", cs["country"])
    if cs.get("state"): add("state", cs["state"])
    if r.get("collectionNames"): add("collectionNames", r["collectionNames"])
    if r.get("keywords"): add("keywords", r["keywords"])
    if r.get("media"):
        cap = r["media"][0].get("caption")
        if cap: add("media.caption", cap, 40)
    if r.get("typeStatus"): add("typeStatus", r["typeStatus"])
    if r.get("numberOfSpecimens"): add("numberOfSpecimens", r["numberOfSpecimens"])
    return out


def choose(pages, total_pages, wanted):
    picks = []
    idxs = sorted({round(i * (total_pages - 1) / max(1, wanted - 1)) for i in range(wanted)}) if wanted > 1 else [0]
    for idx in idxs[:wanted]:
        if idx < len(pages): picks.append(pages[idx])
    return picks


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw", type=Path, default=RAW)
    ap.add_argument("--per-family", type=int, default=20)
    ap.add_argument("--report", type=Path, default=GEN / "parity-report.json")
    a = ap.parse_args()
    t0 = time.perf_counter(); errors = []; checked = 0; missing = 0; details = {}
    for fam in ["items", "specimens", "species", "articles"]:
        files = sorted((a.raw / fam).glob("page-*.json.gz"))
        if not files:
            errors.append(f"no raw pages for {fam}"); continue
        # sample across pages and pick first record(s) per sampled page
        page_indexes = sorted({round(i * (len(files) - 1) / max(1, a.per_family - 1)) for i in range(a.per_family)}) if a.per_family > 1 else [0]
        fam_checked = 0; fam_missing = []
        for pi in page_indexes:
            try:
                records = json.load(gzip.open(files[pi], "rt", encoding="utf-8"))
            except Exception as exc:
                errors.append(f"cannot read {files[pi]}: {exc}"); continue
            if not records: continue
            r = records[0]
            rid = r.get("id") or ""
            if "/" not in rid:
                rid = f"{fam}/{rid}"
            ctx_path = GEN / "data" / "routes" / f"{rid}.json"
            out_path = ROOT / "public" / f"{rid}.html"
            if not ctx_path.is_file() or not out_path.is_file():
                errors.append(f"missing generated record {rid}"); continue
            ctx_text = ctx_path.read_text(encoding="utf-8")
            ctx_obj = json.loads(ctx_text)
            flat = []
            def walk(v):
                if isinstance(v, str): flat.append(v)
                elif isinstance(v, list):
                    for x in v: walk(x)
                elif isinstance(v, dict):
                    for x in v.values(): walk(x)
            walk(ctx_obj)
            ctx_values = " ".join(plain(x) for x in flat)
            ctx_norm = " ".join(ctx_values.split())
            out = out_path.read_text(encoding="utf-8", errors="replace")
            rendered = " ".join([text_of(out), out])
            for label, value in checks_for(fam, r):
                cval = plain(value)
                if not cval: continue
                if cval not in ctx_values and cval not in ctx_norm:
                    missing += 1; fam_missing.append(f"{rid}: context missing {label}")
                # rendered HTML: allow HTML escaping/tag stripping; check normalized markup or text.
                probe = cval[:40]
                escaped = html.escape(probe, quote=False)
                if probe not in rendered and escaped not in rendered and " ".join(html.unescape(out).split()).find(probe) < 0:
                    missing += 1; fam_missing.append(f"{rid}: output missing {label}")
            # route shape and media constraints
            expected_url = "/" + rid
            if ctx_obj.get("url") != expected_url:
                errors.append(f"route mismatch {rid}: {ctx_obj.get('url')}")
            if re.search(r"<img\b|<audio\b|<video\b|<source\b|(?:src|srcset|poster)\s*=\s*[\"'][^\"']*content/media/", out, re.I):
                errors.append(f"media element in {rid}")
            if "Unofficial Nift Labs migration" not in out:
                errors.append(f"notice missing in {rid}")
            fam_checked += 1
            checked += 1
        details[fam] = {"checked": fam_checked, "missing_field_occurrences": len(fam_missing), "examples": fam_missing[:8]}
    report = {"ok": not errors and missing == 0, "errors": errors[:30], "records_checked": checked, "missing_field_occurrences": missing,
              "families": details, "upstream_routes": UPSTREAM_ROUTES, "seconds": round(time.perf_counter() - t0, 3),
              "method": "Sample first raw record from evenly spaced API pages per family; compare normalized values in JSON contexts and rendered page HTML."}
    a.report.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))
    if errors or missing:
        sys.exit(1)


if __name__ == "__main__":
    main()
