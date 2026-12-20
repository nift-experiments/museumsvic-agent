#!/usr/bin/env python3
"""Validate a prepared full build, its route surface, outputs, and search DB."""
from __future__ import annotations
import argparse, json, os, random, re, sqlite3, subprocess, sys, time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GEN = ROOT / "generated"
PUBLIC = ROOT / "public"
BASE = {"index", "search", "about", "licences", "collections", "developers", "aquarium", "closewindow"}
FAMILIES = ["items", "specimens", "species", "articles"]
NOTICE = "Unofficial Nift Labs migration"


def sample_evenly(items: list, n: int) -> list:
    if len(items) <= n:
        return list(items)
    step = len(items) / n
    return [items[int(i * step)] for i in range(n)]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sample", type=int, default=50, help="records per family to inspect deeply (0 = every record)")
    ap.add_argument("--quick", action="store_true", help="skip per-record filesystem stat checks")
    ap.add_argument("--skip-search", action="store_true")
    ap.add_argument("--raw", type=Path, default=Path(os.environ.get("MV_RAW", "/root/data/mv/raw")))
    ap.add_argument("--report", type=Path, default=GEN / "verification-report.json")
    a = ap.parse_args()
    t0 = time.perf_counter()
    errors: list = []
    checks: dict = {}
    meta = json.loads((GEN / "prepare-meta.json").read_text())
    expected_counts = meta["families"]
    total_expected = meta["records"]

    # 1. Raw counts, if raw snapshot is present locally.
    raw_info = None
    if (a.raw.parent / "snapshot.json").exists():
        snap = json.loads((a.raw.parent / "snapshot.json").read_text())
        raw_counts = {}
        raw_pages = {}
        for fam in FAMILIES:
            files = sorted((a.raw / fam).glob("page-*.json.gz"))
            raw_pages[fam] = len(files)
            # Counting every record requires decompression; validation-only in fetch_data does the authoritative pass.
            raw_counts[fam] = snap["families"][fam]["total_results"] if len(files) == snap["families"][fam]["total_pages"] else None
        raw_info = {"snapshot_total": snap.get("total_results"), "pages": raw_pages, "complete_pages": all((a.raw / fam).glob("page-*.json.gz") and len(list((a.raw / fam).glob("page-*.json.gz"))) == snap["families"][fam]["total_pages"] for fam in FAMILIES)}
    checks["raw"] = raw_info

    # 2. Tracked registry, routes, contexts and outputs.
    tracked = json.loads((ROOT / ".nift" / "tracked.json").read_text())["tracked"]
    tracked_names = {x["name"] for x in tracked}
    checks["tracked_pages"] = len(tracked)
    if len(tracked_names) != len(tracked):
        errors.append("duplicate tracked names")
    routes = []
    routes_by_fam = Counter()
    route_ids = set()
    with (GEN / "routes.jsonl").open(encoding="utf-8") as f:
        for line in f:
            if line.strip():
                r = json.loads(line)
                routes.append(r)
                route_ids.add(r["id"])
                routes_by_fam[r["family"]] += 1
    if len(route_ids) != len(routes):
        errors.append("duplicate route ids")
    checks["routes"] = {"total": len(routes), "families": dict(routes_by_fam)}
    if len(routes) != len(tracked_names):
        errors.append(f"route/tracked count mismatch: {len(routes)} != {len(tracked_names)}")
    if set(routes_by_fam) - {"items", "specimens", "species", "articles", "pages"}:
        errors.append("unexpected route family")
    for fam in FAMILIES:
        if routes_by_fam.get(fam, 0) != expected_counts.get(fam, 0):
            errors.append(f"route count mismatch {fam}: {routes_by_fam.get(fam)} != {expected_counts.get(fam)}")
    for b in BASE:
        if b not in tracked_names:
            errors.append(f"missing base tracked page {b}")
        if not (PUBLIC / f"{b}.html").is_file():
            errors.append(f"missing base output {b}.html")
    missing_contexts = 0
    missing_outputs = 0
    empty_outputs = 0
    sample_records = []
    by_fam: dict[str, list] = {f: [] for f in FAMILIES}
    for r in routes:
        if r["family"] in by_fam:
            by_fam[r["family"]].append(r)
    for fam in FAMILIES:
        limit = a.sample if a.sample > 0 else len(by_fam[fam])
        chosen = by_fam[fam] if len(by_fam[fam]) <= limit else sample_evenly(by_fam[fam], max(limit, 1))
        sample_records.extend((fam, r, True) for r in chosen)
    sampled_ids = {r["id"] for _, r, _ in sample_records}
    if not a.quick:
        for r in routes:
            if r["family"] not in FAMILIES:
                continue
            rid = r["id"]
            if rid not in sampled_ids:
                if not (GEN / "data" / "routes" / f"{rid}.json").is_file():
                    missing_contexts += 1
            out = PUBLIC / f"{rid}.html"
            if not out.is_file():
                missing_outputs += 1
            elif out.stat().st_size == 0:
                empty_outputs += 1
        if missing_contexts:
            errors.append(f"missing contexts: {missing_contexts}")
        if missing_outputs:
            errors.append(f"missing outputs: {missing_outputs}")
        if empty_outputs:
            errors.append(f"empty outputs: {empty_outputs}")
        checks["filesystem"] = {"missing_contexts": missing_contexts, "missing_outputs": missing_outputs, "empty_outputs": empty_outputs}
    # Context counts per family from generated dir (scandir, no glob recursion blowup)
    for fam in FAMILIES:
        p = GEN / "data" / "routes" / fam
        if p.exists():
            n = sum(1 for e in os.scandir(p) if e.name.endswith(".json") and e.is_file())
            if n != expected_counts.get(fam, 0):
                errors.append(f"context file count mismatch {fam}: {n} != {expected_counts.get(fam)}")

    # 3. Deep sample content checks.
    deep = {"checked": 0, "title_mismatches": [], "notice_missing": [], "remote_media": []}
    import html as htmlmod
    for fam, r, _ in sample_records:
        rid = r["id"]
        ctx_path = GEN / "data" / "routes" / f"{rid}.json"
        out_path = PUBLIC / f"{rid}.html"
        if not ctx_path.is_file() or not out_path.is_file():
            continue
        deep["checked"] += 1
        ctx = json.loads(ctx_path.read_text(encoding="utf-8"))
        out = out_path.read_text(encoding="utf-8", errors="replace")
        if rid != r["id"] or ctx.get("url") != "/" + rid:
            errors.append(f"route/context mismatch {rid}")
        title = ctx.get("t", "")
        # HTML-escaped title check on a short distinctive prefix
        marker = htmlmod.escape(title[:48], quote=False).replace("&#x27;", "&#39;")
        if title and marker not in out and htmlmod.escape(title[:48], quote=True).replace("&#x27;", "&#39;") not in out:
            deep["title_mismatches"].append(rid)
        if NOTICE not in out:
            deep["notice_missing"].append(rid)
        if re.search(r"<img\b|<audio\b|<video\b|<source\b|(?:src|srcset|poster)\s*=\s*[\"'][^\"']*content/media/", out, re.I):
            deep["remote_media"].append(rid)
        if "<h1" not in out or "@@" in out:
            errors.append(f"template marker issue {rid}")
    if deep["title_mismatches"]:
        errors.append(f"title marker missing in {len(deep['title_mismatches'])} sampled pages")
    if deep["notice_missing"]:
        errors.append(f"independence notice missing in {len(deep['notice_missing'])} sampled pages")
    if deep["remote_media"]:
        errors.append(f"remote/media element found in {len(deep['remote_media'])} sampled pages")
    checks["deep_sample"] = deep
    # Whole-output unsafe/remote media scan using ripgrep when available (fast, bounded memory)
    if not a.quick and subprocess.run(["bash", "-lc", "command -v rg >/dev/null"], check=False).returncode == 0:
        p = subprocess.run(["rg", "-l", "-i", r"<img\b|<audio\b|<video\b|<source\b|(?:src|srcset|poster)\s*=\s*[\"'][^\"']*content/media/", str(PUBLIC)], capture_output=True, text=True)
        if p.stdout.strip():
            errors.append(f"remote/media markup found in output: {p.stdout.strip().splitlines()[:5]}")
        checks["whole_tree_media_scan"] = "clean" if not p.stdout.strip() else "failed"
        # every HTML output includes the footer notice
        p2 = subprocess.run(["rg", "--files-without-match", "Unofficial Nift Labs migration", "--glob", "*.html", str(PUBLIC)], capture_output=True, text=True)
        bad = [x for x in p2.stdout.splitlines() if x.strip()]
        if bad:
            errors.append(f"notice missing in {len(bad)} output pages: {bad[:5]}")
        checks["whole_tree_notice_scan"] = {"missing": len(bad)}

    # 4. Search database checks.
    db_path = GEN / "search.sqlite"
    if not a.skip_search and db_path.exists():
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        ic = conn.execute("PRAGMA integrity_check").fetchone()[0]
        if ic != "ok":
            errors.append(f"sqlite integrity: {ic}")
        counts = {r[0]: r[1] for r in conn.execute("SELECT family, count(*) FROM records GROUP BY family")}
        total = conn.execute("SELECT count(*) FROM records").fetchone()[0]
        if total != total_expected:
            errors.append(f"search record count {total} != {total_expected}")
        for fam in FAMILIES:
            if counts.get(fam, 0) != expected_counts.get(fam, 0):
                errors.append(f"search family count mismatch {fam}: {counts.get(fam)} != {expected_counts.get(fam)}")
        fts_count = conn.execute("SELECT count(*) FROM records_fts").fetchone()[0]
        if fts_count != total:
            errors.append(f"FTS row count {fts_count} != {total}")
        sample_q = None
        if by_fam["articles"]:
            sample_q = (by_fam["articles"][0]["title"].split()[0] if by_fam["articles"][0]["title"] else "collection")
            got = conn.execute("SELECT count(*) FROM records_fts WHERE records_fts MATCH ?", (f'"{sample_q}"*',)).fetchone()[0]
            if not got:
                errors.append(f"FTS sample query returned no rows: {sample_q}")
        checks["search_db"] = {"bytes": db_path.stat().st_size, "records": total, "families": counts, "fts_rows": fts_count, "integrity": ic, "sample_query": sample_q}
        conn.close()
    elif not a.skip_search:
        errors.append("search database missing")

    report = {"ok": not errors, "errors": errors[:50], "error_count": len(errors), "seconds": round(time.perf_counter() - t0, 3), "meta": {"routes": total_expected, "families": expected_counts, "mode": meta.get("mode")}, "checks": checks, "sampled_records": deep["checked"]}
    a.report.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({"ok": report["ok"], "errors": errors[:10], "seconds": report["seconds"], "checks": {k: (v if k != "deep_sample" else {kk: (vv if not isinstance(vv, list) else len(vv)) for kk, vv in v.items()}) for k, v in checks.items()}}, indent=2))
    if errors:
        sys.exit(1)


if __name__ == "__main__":
    main()
