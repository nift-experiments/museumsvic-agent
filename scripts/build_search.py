#!/usr/bin/env python3
"""Build the isolated SQLite FTS5 search database from prepared JSONL sources.

The search index is built in one streaming pass: lightweight metadata rows are
kept in `records`; searchable text lives in a contentless FTS5 index keyed by the
same rowid. This avoids duplicating multi-gigabyte record bodies.
"""
from __future__ import annotations
import argparse, json, os, sqlite3, time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "generated" / "search"
DEFAULT_DB = ROOT / "generated" / "search.sqlite"
FAMILIES = ["items", "specimens", "species", "articles"]
RECORD_FIELDS = ["id", "family", "url", "title", "title_html", "meta", "registration_number", "category", "discipline", "scientific_group", "collection_names", "taxonomy", "keywords", "summary"]
FTS_FIELDS = ["title", "meta", "registration_number", "taxonomy", "keywords", "summary", "body"]


def create_schema(conn: sqlite3.Connection) -> None:
    conn.executescript("""
    PRAGMA journal_mode=OFF;
    PRAGMA synchronous=OFF;
    PRAGMA temp_store=MEMORY;
    PRAGMA cache_size=-200000;
    PRAGMA page_size=4096;
    PRAGMA threads=4;
    CREATE TABLE records(
      rid INTEGER PRIMARY KEY,
      id TEXT NOT NULL UNIQUE,
      family TEXT NOT NULL,
      url TEXT NOT NULL,
      title TEXT NOT NULL,
      title_html TEXT NOT NULL,
      meta TEXT NOT NULL,
      registration_number TEXT NOT NULL,
      category TEXT NOT NULL,
      discipline TEXT NOT NULL,
      scientific_group TEXT NOT NULL,
      collection_names TEXT NOT NULL,
      taxonomy TEXT NOT NULL,
      keywords TEXT NOT NULL,
      summary TEXT NOT NULL
    );
    CREATE VIRTUAL TABLE records_fts USING fts5(
      title, meta, registration_number, taxonomy, keywords, summary, body,
      content='', contentless_delete=1, tokenize='unicode61 remove_diacritics 2'
    );
    CREATE TABLE facets(
      family TEXT NOT NULL,
      kind TEXT NOT NULL,
      value TEXT NOT NULL,
      count INTEGER NOT NULL,
      PRIMARY KEY(family, kind, value)
    ) WITHOUT ROWID;
    CREATE INDEX idx_records_family_category ON records(family, category);
    CREATE INDEX idx_records_family_discipline ON records(family, discipline);
    CREATE INDEX idx_records_family_scientific_group ON records(family, scientific_group);
    CREATE INDEX idx_records_family_title ON records(family, title);
    """)


def add_facets(counters: dict[tuple[str, str], Counter], row: dict) -> None:
    fam = row.get("family") or ""
    if not fam:
        return
    for kind, raw in [("category", row.get("category")), ("discipline", row.get("discipline")), ("collection", row.get("collection_names"))]:
        if kind == "collection":
            values = [x.strip() for x in str(raw or "").split("; ") if x.strip()]
        else:
            values = [str(raw).strip()] if str(raw or "").strip() else []
        for val in set(values):
            counters.setdefault((fam, kind), Counter())[val] += 1


def build(src: Path, out: Path, families: list[str] | None = None) -> dict:
    t0 = time.perf_counter()
    tmp = out.with_suffix(".sqlite.tmp")
    if tmp.exists():
        tmp.unlink()
    conn = sqlite3.connect(tmp)
    create_schema(conn)
    counters: dict[tuple[str, str], Counter] = {}
    counts: dict[str, int] = {}
    rid = 0
    for fam in (families or FAMILIES):
        path = src / f"{fam}.jsonl"
        if not path.exists():
            continue
        n = 0
        rb = []; fb = []
        with path.open(encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                row = json.loads(line)
                rid += 1
                vals = [str(row.get(k) or "") for k in RECORD_FIELDS]
                rb.append((rid, *vals))
                fb.append((rid, *[str(row.get(k) or "") for k in FTS_FIELDS]))
                add_facets(counters, row)
                n += 1
                if len(rb) >= 5000:
                    conn.executemany("INSERT INTO records(rid," + ",".join(RECORD_FIELDS) + ") VALUES (" + ",".join("?" * (len(RECORD_FIELDS) + 1)) + ")", rb)
                    conn.executemany("INSERT INTO records_fts(rowid," + ",".join(FTS_FIELDS) + ") VALUES (" + ",".join("?" * (len(FTS_FIELDS) + 1)) + ")", fb)
                    rb.clear(); fb.clear()
        if rb:
            conn.executemany("INSERT INTO records(rid," + ",".join(RECORD_FIELDS) + ") VALUES (" + ",".join("?" * (len(RECORD_FIELDS) + 1)) + ")", rb)
            conn.executemany("INSERT INTO records_fts(rowid," + ",".join(FTS_FIELDS) + ") VALUES (" + ",".join("?" * (len(FTS_FIELDS) + 1)) + ")", fb)
        counts[fam] = n
    conn.executemany("INSERT INTO facets(family, kind, value, count) VALUES (?,?,?,?)", [(fam, kind, val, cnt) for (fam, kind), c in counters.items() for val, cnt in c.items()])
    conn.commit()
    conn.execute("INSERT INTO records_fts(records_fts) VALUES('optimize')")
    conn.commit()
    conn.close()
    os.replace(tmp, out)
    result = {
        "database": str(out), "bytes": out.stat().st_size, "records": rid,
        "families": counts, "seconds": round(time.perf_counter() - t0, 3),
        "schema": "records + contentless FTS5 (contentless_delete=1) + facet table",
    }
    report = ROOT / "generated" / "search-build-report.json"
    report.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))
    return result


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", type=Path, default=SRC)
    ap.add_argument("--output", type=Path, default=DEFAULT_DB)
    ap.add_argument("--families", nargs="*")
    a = ap.parse_args()
    build(a.source, a.output, a.families)


if __name__ == "__main__":
    main()
