#!/usr/bin/env python3
"""Build the isolated SQLite FTS5 search database from prepared JSONL sources.

The static pages do not depend on this database. Search is built and served
separately so rendering and serving benchmarks remain independently measurable.
"""
from __future__ import annotations
import argparse, json, os, sqlite3, time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "generated" / "search"
DEFAULT_DB = ROOT / "generated" / "search.sqlite"
FAMILIES = ["items", "specimens", "species", "articles"]
FIELDS = ["id", "family", "url", "title", "title_html", "meta", "registration_number", "category", "discipline", "scientific_group", "collection_names", "taxonomy", "keywords", "summary", "body"]


def create_schema(conn: sqlite3.Connection) -> None:
    conn.executescript("""
    PRAGMA journal_mode=OFF;
    PRAGMA synchronous=OFF;
    PRAGMA temp_store=MEMORY;
    PRAGMA cache_size=-200000;
    PRAGMA page_size=4096;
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
      summary TEXT NOT NULL,
      body TEXT NOT NULL
    );
    CREATE VIRTUAL TABLE records_fts USING fts5(
      title, meta, registration_number, taxonomy, keywords, summary, body,
      content='records', content_rowid='rid', tokenize='unicode61 remove_diacritics 2'
    );
    CREATE TABLE facets(
      family TEXT NOT NULL,
      kind TEXT NOT NULL,
      value TEXT NOT NULL,
      count INTEGER NOT NULL,
      PRIMARY KEY(family, kind, value)
    ) WITHOUT ROWID;
    """)
    for cols in [
        "family, category", "family, discipline", "family, scientific_group", "family, title"
    ]:
        conn.execute(f"CREATE INDEX idx_records_{cols.replace(', ', '_')} ON records({cols})")


def create_triggers(conn: sqlite3.Connection) -> None:
    conn.executescript("""
    CREATE TRIGGER records_ai AFTER INSERT ON records BEGIN
      INSERT INTO records_fts(rowid, title, meta, registration_number, taxonomy, keywords, summary, body)
      VALUES (new.rid, new.title, new.meta, new.registration_number, new.taxonomy, new.keywords, new.summary, new.body);
    END;
    CREATE TRIGGER records_ad AFTER DELETE ON records BEGIN
      INSERT INTO records_fts(records_fts, rowid, title, meta, registration_number, taxonomy, keywords, summary, body)
      VALUES ('delete', old.rid, old.title, old.meta, old.registration_number, old.taxonomy, old.keywords, old.summary, old.body);
    END;
    CREATE TRIGGER records_au AFTER UPDATE ON records BEGIN
      INSERT INTO records_fts(records_fts, rowid, title, meta, registration_number, taxonomy, keywords, summary, body)
      VALUES ('delete', old.rid, old.title, old.meta, old.registration_number, old.taxonomy, old.keywords, old.summary, old.body);
      INSERT INTO records_fts(rowid, title, meta, registration_number, taxonomy, keywords, summary, body)
      VALUES (new.rid, new.title, new.meta, new.registration_number, new.taxonomy, new.keywords, new.summary, new.body);
    END;
    """)


def normalize(row: dict) -> tuple:
    return tuple(str(row.get(k) or "") for k in FIELDS)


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
    rows_total = 0
    for fam in (families or FAMILIES):
        path = src / f"{fam}.jsonl"
        if not path.exists():
            continue
        batch = []
        n = 0
        with path.open(encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                row = json.loads(line)
                batch.append(normalize(row))
                add_facets(counters, row)
                n += 1
                if len(batch) >= 5000:
                    conn.executemany("INSERT INTO records(" + ",".join(FIELDS) + ") VALUES (" + ",".join("?" * len(FIELDS)) + ")", batch)
                    batch.clear()
        if batch:
            conn.executemany("INSERT INTO records(" + ",".join(FIELDS) + ") VALUES (" + ",".join("?" * len(FIELDS)) + ")", batch)
        counts[fam] = n
        rows_total += n
    conn.execute("INSERT INTO records_fts(records_fts) VALUES('rebuild')")
    conn.executemany("INSERT INTO facets(family, kind, value, count) VALUES (?,?,?,?)", [(fam, kind, val, cnt) for (fam, kind), c in counters.items() for val, cnt in c.items()])
    create_triggers(conn)
    conn.commit()
    conn.execute("INSERT INTO records_fts(records_fts) VALUES('optimize')")
    conn.commit()
    conn.close()
    os.replace(tmp, out)
    result = {
        "database": str(out), "bytes": out.stat().st_size, "records": rows_total,
        "families": counts, "seconds": round(time.perf_counter() - t0, 3),
        "schema": "records + records_fts FTS5 (external content) + facet table",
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
