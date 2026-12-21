#!/usr/bin/env python3
"""End-to-end incremental update verification using real records and events.

Checks update of an existing record (summary, media metadata, related record),
addition and deletion of temporary records, multi-event batches, Nift incremental
rebuilds, search/FTS/facet updates and clean rollback to the original state.
"""
from __future__ import annotations
import argparse, copy, gzip, json, os, sqlite3, subprocess, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GEN = ROOT / "generated"
PUBLIC = ROOT / "public"
NIFT = os.environ.get("NIFT_BIN", "nift")


def find_record(raw: Path, family: str, extra=None):
    for p in sorted((raw / family).glob("page-*.json.gz")):
        data = json.load(gzip.open(p, "rt", encoding="utf-8"))
        for r in data:
            if extra is None or extra(r):
                return r
    raise SystemExit(f"no raw record found in {raw / family}")


def api_events(events_path: Path, events) -> None:
    events_path.write_text(json.dumps(events, ensure_ascii=False))


def run_incremental(event_files: list[Path]) -> dict:
    cmd = [sys.executable, str(ROOT / "scripts" / "incremental.py")]
    for e in event_files:
        cmd += ["--event", str(e)]
    env = os.environ.copy()
    env["NIFT_BIN"] = NIFT
    t = time.perf_counter()
    p = subprocess.run(cmd, cwd=ROOT, env=env, text=True, capture_output=True)
    dur = round(time.perf_counter() - t, 3)
    if p.returncode:
        sys.stderr.write(p.stdout[-4000:] + "\n" + p.stderr[-4000:] + "\n")
        raise SystemExit(f"incremental failed: {p.returncode}")
    return {"seconds": dur, "stdout": p.stdout[-2500:], "stderr": p.stderr[-1500:]}


def db_info(db: Path) -> dict:
    if not db.exists():
        return {}
    c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    counts = {r[0]: r[1] for r in c.execute("SELECT family, count(*) FROM records GROUP BY family")}
    total = c.execute("SELECT count(*) FROM records").fetchone()[0]
    facets = c.execute("SELECT family, kind, value, count FROM facets ORDER BY family, kind, value").fetchall()
    c.close()
    return {"total": total, "counts": counts, "facets_hash": hash(tuple(facets)), "facets_rows": len(facets)}


def db_has(db: Path, q: str, rid: str) -> bool:
    c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    row = c.execute("SELECT count(*) FROM records_fts f JOIN records r ON r.rid=f.rowid WHERE f.records_fts MATCH ? AND r.id=?", (f'"{q}"*', rid)).fetchone()[0]
    c.close()
    return row > 0


def facet_value(db: Path, family: str, kind: str, value: str) -> int:
    c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    row = c.execute("SELECT count FROM facets WHERE family=? AND kind=? AND value=?", (family, kind, value)).fetchone()
    c.close()
    return row[0] if row else 0


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw", type=Path, default=Path(os.environ.get("MV_RAW", "/root/data/mv/raw")))
    ap.add_argument("--keep-events", action="store_true")
    a = ap.parse_args()
    events_dir = ROOT / ".build" / "incremental-events"
    events_dir.mkdir(parents=True, exist_ok=True)
    db = GEN / "search.sqlite"
    errors: list[str] = []
    checks: dict = {}
    meta_before = json.loads((GEN / "prepare-meta.json").read_text())
    db_before = db_info(db)
    # Pick an existing item with media if possible.
    original = find_record(a.raw, "items", lambda r: bool(r.get("media")))
    rid = original["id"]
    other = find_record(a.raw, "items", lambda r: r.get("id") != rid)
    other_id = other["id"]
    updated = copy.deepcopy(original)
    marker = "INCREMENTALVERIFYSENTINEL"
    updated["objectSummary"] = (updated.get("objectSummary") or "") + f" {marker}_UPDATE"
    rel = list(updated.get("relatedItemIds") or [])
    if other_id not in rel:
        rel.append(other_id)
    updated["relatedItemIds"] = rel
    media_marker = None
    if updated.get("media"):
        m = updated["media"][0]
        media_marker = marker + "_MEDIA"
        m["caption"] = (m.get("caption") or "") + f" {media_marker}"
    # synthetic record derived from a real record, new ID and temporary collection facet
    synthetic = copy.deepcopy(other)
    synth_id = "items/9900000001"
    temporary_collection = "Incremental Verification Temporary Collection"
    synthetic["id"] = synth_id
    synthetic["displayTitle"] = "Incremental verification temporary object"
    synthetic["objectName"] = synthetic["displayTitle"]
    synthetic["registrationNumber"] = "TEMP-VERIFY-0001"
    synthetic["objectSummary"] = f"Temporary record created for incremental verification {marker}_ADD."
    synthetic["collectionNames"] = [temporary_collection]
    synthetic["media"] = []
    synthetic["relatedItemIds"] = []
    synthetic["dateModified"] = "2026-12-20T00:00:00Z"

    f1 = events_dir / "batch-1-update-and-add.json"
    f2 = events_dir / "batch-2-revert-and-delete.json"
    api_events(f1, [
        {"op": "update", "record": updated},
        {"op": "add", "record": synthetic},
    ])
    api_events(f2, [
        {"op": "update", "record": original},
        {"op": "delete", "family": "items", "id": synth_id},
    ])

    def check(cond: bool, msg: str) -> None:
        if not cond:
            errors.append(msg)

    def read_ctx(r: str) -> dict:
        return json.loads((GEN / "data" / "routes" / f"{r}.json").read_text())

    def out_text(r: str) -> str:
        p = PUBLIC / f"{r}.html"
        return p.read_text(encoding="utf-8") if p.is_file() else ""

    # ---- Batch 1 ----
    r1 = run_incremental([f1])
    checks["batch_1"] = {"seconds": r1["seconds"]}
    ctx_u = read_ctx(rid)
    check(f"{marker}_UPDATE" in json.dumps(ctx_u), "updated summary missing in context")
    check(marker in out_text(rid), "update marker missing in rebuilt record output")
    check(f'href="/items/{other_id.split("/")[1]}"' in out_text(rid) and other_id in out_text(rid), "related record link missing after relationship update")
    media_ctx = ctx_u.get("media", ctx_u.get("mr", []))
    check(marker in " ".join(json.dumps(m) for m in media_ctx), "media metadata update missing in context")
    if media_marker:
        check(media_marker in out_text(rid), "media caption marker missing in output")
    check((PUBLIC / f"{synth_id}.html").is_file(), "added record output missing")
    check((GEN / "data" / "routes" / f"{synth_id}.json").is_file(), "added record context missing")
    check(marker in out_text(synth_id), "added record content missing")
    meta1 = json.loads((GEN / "prepare-meta.json").read_text())
    check(meta1["records"] == meta_before["records"] + 1, "record count did not increase by one after add")
    check(meta1["families"]["items"] == meta_before["families"]["items"] + 1, "family count did not increase by one")
    tracked_names = {x["name"] for x in json.loads((ROOT / ".nift" / "tracked.json").read_text())["tracked"]}
    check(synth_id in tracked_names, "added record missing from tracked registry")
    db1 = db_info(db)
    if db_before:
        check(db1["total"] == db_before["total"] + 1, "search DB count did not increase by one")
        check(db_has(db, marker + "_UPDATE", rid), "updated summary not searchable with FTS")
        check(db_has(db, marker + "_ADD", synth_id), "added summary not searchable with FTS")
        check(facet_value(db, "items", "collection", temporary_collection) == 1, "added collection facet missing")
        checks["search_batch_1"] = {"total": db1["total"]}

    # ---- Batch 2 ----
    r2 = run_incremental([f2])
    checks["batch_2"] = {"seconds": r2["seconds"]}
    ctx_orig = read_ctx(rid)
    check(marker not in json.dumps(ctx_orig), "revert marker still present in original context")
    check(marker not in out_text(rid), "revert marker still present in original output")
    check(not (PUBLIC / f"{synth_id}.html").exists(), "deleted record output still present")
    check(not (GEN / "data" / "routes" / f"{synth_id}.json").exists(), "deleted context still present")
    tracked_names = {x["name"] for x in json.loads((ROOT / ".nift" / "tracked.json").read_text())["tracked"]}
    check(synth_id not in tracked_names, "deleted record still tracked")
    routes = [json.loads(l) for l in (GEN / "routes.jsonl").read_text().splitlines() if l.strip()]
    check(all(r["id"] != synth_id for r in routes), "deleted record still in routes")
    meta2 = json.loads((GEN / "prepare-meta.json").read_text())
    check(meta2["records"] == meta_before["records"], "record count did not return after delete")
    check(meta2["families"] == meta_before["families"], "family counts did not return after delete")
    db2 = db_info(db)
    if db_before:
        check(db2["total"] == db_before["total"], "search DB total did not return after delete")
        check(not db_has(db, marker + "_UPDATE", rid), "reverted old summary still searchable")
        check(not db_has(db, marker + "_ADD", synth_id), "deleted record still searchable")
        check(facet_value(db, "items", "collection", temporary_collection) == 0, "temporary collection facet not removed")
        check(db2["counts"] == db_before["counts"], "search family counts did not return")
        check(db2["facets_hash"] == db_before["facets_hash"], "search facets did not return exactly to initial state")
        checks["search_batch_2"] = {"total": db2["total"]}

    # ---- Invalid event must fail without silently succeeding ----
    bad = events_dir / "invalid-missing-update.json"
    ghost = GEN / "data" / "routes" / "items" / "9876543210.json"
    if ghost.exists():
        ghost.unlink()
    api_events(bad, [{"op": "update", "record": {"id": "items/9876543210", "recordType": "item", "displayTitle": "ghost"}}])
    cmd = [sys.executable, str(ROOT / "scripts" / "incremental.py"), "--event", str(bad), "--skip-build", "--skip-search"]
    env = os.environ.copy()
    env["NIFT_BIN"] = NIFT
    p = subprocess.run(cmd, cwd=ROOT, env=env, text=True, capture_output=True)
    check(p.returncode != 0, "invalid update unexpectedly succeeded")
    checks["invalid_event"] = {"failed_as_expected": p.returncode != 0}
    meta3 = json.loads((GEN / "prepare-meta.json").read_text())
    check(meta3["records"] == meta_before["records"], "invalid event changed record counts")
    tracked3 = {x["name"] for x in json.loads((ROOT / ".nift" / "tracked.json").read_text())["tracked"]}
    check(tracked3 == tracked_names, "invalid event changed tracked registry")
    routes3 = [json.loads(l)["id"] for l in (GEN / "routes.jsonl").read_text().splitlines() if l.strip()]
    check(len(routes3) == len(routes), "invalid event changed routes registry")
    check(not (GEN / "data" / "routes" / "items" / "9876543210.json").exists(), "invalid event wrote a context file")
    if db_before:
        check(db_info(db)["total"] == db_before["total"], "invalid event changed search DB")

    report = {"ok": not errors, "errors": errors, "checks": checks, "record": rid, "seconds": round(sum(x["seconds"] for x in (r1, r2)), 3)}
    (GEN / "incremental-verification.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))
    if errors:
        sys.exit(1)


if __name__ == "__main__":
    main()
