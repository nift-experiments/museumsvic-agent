#!/usr/bin/env python3
"""Apply prepared change lines to the incrementally-updated search database.

Uses the FTS5 triggers created by build_search.py to update only affected rows.
Run after scripts/prepare.py --changed ... (which writes generated/changes.jsonl).
"""
from __future__ import annotations
import argparse, json, sqlite3, time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "generated" / "search.sqlite"
CHANGES = ROOT / "generated" / "changes.jsonl"
FIELDS = ["id", "family", "url", "title", "title_html", "meta", "registration_number", "category", "discipline", "scientific_group", "collection_names", "taxonomy", "keywords", "summary", "body"]
FAM_KEYS = ["category", "discipline", "collection"]


def facet_values(row: dict, kind: str) -> set[str]:
    if kind == "collection":
        return {x.strip() for x in str(row.get("collection_names") or "").split("; ") if x.strip()}
    value = str(row.get(kind) or "").strip()
    return {value} if value else set()


def facet_delta(conn: sqlite3.Connection, row: dict, delta: int) -> None:
    fam = row.get("family") or ""
    if not fam:
        return
    for kind in FAM_KEYS:
        for value in facet_values(row, kind):
            cur = conn.execute("SELECT count FROM facets WHERE family=? AND kind=? AND value=?", (fam, kind, value)).fetchone()
            new = (cur[0] if cur else 0) + delta
            if new > 0:
                conn.execute("INSERT INTO facets(family, kind, value, count) VALUES (?,?,?,?) ON CONFLICT(family,kind,value) DO UPDATE SET count=excluded.count", (fam, kind, value, new))
            else:
                conn.execute("DELETE FROM facets WHERE family=? AND kind=? AND value=?", (fam, kind, value))


def norm(row: dict) -> tuple:
    return tuple(str(row.get(k) or "") for k in FIELDS)


def apply(changes_path: Path, db_path: Path) -> dict:
    t0 = time.perf_counter()
    if not changes_path.exists():
        print(json.dumps({"ok": False, "error": "changes file missing"}))
        raise SystemExit(1)
    conn = sqlite3.connect(db_path, timeout=30)
    conn.execute("PRAGMA synchronous=NORMAL")
    applied = Counter()
    with conn:
        for line in changes_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            ch = json.loads(line)
            op = ch.get("op")
            fam = ch.get("family")
            old = ch.get("old")
            new = ch.get("new")
            if old:
                old_id = old.get("id")
                facet_delta(conn, old, -1)
                row = conn.execute("SELECT rid FROM records WHERE id=?", (old_id,)).fetchone()
                if row:
                    conn.execute("DELETE FROM records WHERE rid=?", (row[0],))
            if new:
                facet_delta(conn, new, +1)
                vals = norm(new)
                existing = conn.execute("SELECT rid FROM records WHERE id=?", (new.get("id"),)).fetchone()
                if existing:
                    conn.execute("UPDATE records SET " + ",".join(f"{k}=?" for k in FIELDS[1:]) + " WHERE rid=?", (*vals[1:], existing[0]))
                else:
                    conn.execute("INSERT INTO records(" + ",".join(FIELDS) + ") VALUES (" + ",".join("?" * len(FIELDS)) + ")", vals)
            applied[op or "unknown"] += 1
    conn.close()
    result = {"ok": True, "changes": dict(applied), "seconds": round(time.perf_counter() - t0, 3), "database": str(db_path), "applied_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    (ROOT / "generated" / "search-incremental-report.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--changes", type=Path, default=CHANGES)
    ap.add_argument("--db", type=Path, default=DB)
    a = ap.parse_args()
    print(json.dumps(apply(a.changes, a.db), indent=2))


if __name__ == "__main__":
    main()
