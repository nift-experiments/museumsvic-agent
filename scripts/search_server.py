#!/usr/bin/env python3
"""Isolated HTTP JSON search service over the SQLite FTS5 database.

Production recommendation: keep search on a dedicated service or managed
search engine with its own resource limits. This tiny threaded service is
adequate for the migration experiment and local preview checks.
"""
from __future__ import annotations
import argparse, json, os, re, sqlite3, threading, time, urllib.parse
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "generated" / "search.sqlite"
FAMILIES = {"items", "specimens", "species", "articles"}
TOKEN_RE = re.compile(r"[\w\u00c0-\uffff]+", re.UNICODE)
FILTER_COLS = {"category": "category", "discipline": "discipline", "scientific_group": "scientific_group"}
_local = threading.local()
_db_path = str(DB)
_cache_lock = threading.Lock()
_cache = OrderedDict()
_cache_version = None
CACHE_MAX = 512


def get_conn() -> sqlite3.Connection:
    conn = getattr(_local, "conn", None)
    if conn is None:
        conn = sqlite3.connect(f"file:{_db_path}?mode=ro", uri=True, check_same_thread=False, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only=ON")
        conn.execute("PRAGMA cache_size=-16000")
        _local.conn = conn
    return conn


def fts_query(q: str) -> str | None:
    tokens = TOKEN_RE.findall(q)[:8]
    parts = []
    for t in tokens:
        t = t.replace('"', '""')
        if not t:
            continue
        parts.append(f'"{t}"*')
    return " AND ".join(parts) if parts else None


def facet_rows(conn: sqlite3.Connection, family: str, kinds: list[str]) -> dict:
    out = {}
    for kind in kinds:
        if family:
            rows = conn.execute("SELECT value, count FROM facets WHERE family=? AND kind=? ORDER BY count DESC, value LIMIT 12", (family, kind)).fetchall()
        else:
            rows = conn.execute("SELECT value, sum(count) AS c FROM facets WHERE kind=? GROUP BY value ORDER BY c DESC, value LIMIT 12", (kind,)).fetchall()
        out[kind] = [{"value": r[0], "count": r[1]} for r in rows]
    return out


def search(params: dict[str, str]) -> tuple[int, dict]:
    q = (params.get("q") or "").strip()[:200]
    family = (params.get("family") or "").strip()
    if family and family not in FAMILIES:
        return 400, {"error": "invalid family"}
    try:
        page = max(1, min(int(params.get("page") or "1"), 500))
        per_page = max(1, min(int(params.get("per_page") or "20"), 100))
    except ValueError:
        return 400, {"error": "invalid page or per_page"}
    filters = []
    args: list = []
    for name, col in FILTER_COLS.items():
        val = (params.get(name) or "").strip()[:200]
        if val:
            filters.append(f"r.{col} = ? COLLATE NOCASE")
            args.append(val)
    collection = (params.get("collection") or "").strip()[:200]
    if collection:
        filters.append("('; ' || r.collection_names || '; ') LIKE ? COLLATE NOCASE")
        args.append(f"%; {collection}; %")
    if family:
        filters.append("r.family = ?")
        args.append(family)
    fts = fts_query(q)
    join = "FROM records r"
    if fts:
        join = "FROM (SELECT rowid AS f_rid, bm25(records_fts) AS rank FROM records_fts WHERE records_fts MATCH ?) f CROSS JOIN records r ON r.rid = f.f_rid"
        args.insert(0, fts)
    where = (" WHERE " + " AND ".join(filters)) if filters else ""
    conn = get_conn()
    count_args = list(args)
    total = conn.execute(f"SELECT count(*) {join}{where}", count_args).fetchone()[0]
    cols = "r.id, r.family, r.url, r.title, r.title_html, r.meta, r.registration_number, r.category, r.discipline, r.scientific_group, r.collection_names, r.taxonomy, r.summary"
    if fts:
        order = "ORDER BY f.rank, r.rid"
    else:
        order = "ORDER BY r.rid"
    rows = conn.execute(f"SELECT {cols} {join}{where} {order} LIMIT ? OFFSET ?", [*args, per_page, (page - 1) * per_page]).fetchall()
    results = [dict(r) for r in rows]
    kinds = ["category", "discipline", "collection"]
    facets = facet_rows(conn, family, kinds)
    return 200, {
        "q": q, "family": family, "total": total, "page": page, "per_page": per_page,
        "results": results, "facets": facets,
    }


def db_version() -> tuple:
    try:
        st = os.stat(_db_path)
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return (0, 0)


def cache_get(key: tuple, version: tuple):
    global _cache_version
    with _cache_lock:
        if version != _cache_version:
            _cache.clear()
            _cache_version = version
        val = _cache.get(key)
        if val is not None:
            _cache.move_to_end(key)
        return val


def cache_put(key: tuple, version: tuple, value: bytes) -> None:
    global _cache_version
    with _cache_lock:
        if version != _cache_version:
            _cache.clear()
            _cache_version = version
        _cache[key] = value
        _cache.move_to_end(key)
        while len(_cache) > CACHE_MAX:
            _cache.popitem(last=False)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "MVSearch/1.0"
    disable_nagle_algorithm = True

    def log_message(self, fmt: str, *args) -> None:
        if getattr(self.server, "verbose", False):
            super().log_message(fmt, *args)

    def send_json(self, status: int, body: dict) -> None:
        data = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        params = {k: v[-1] for k, v in urllib.parse.parse_qs(parsed.query, keep_blank_values=True).items()}
        if parsed.path == "/api/health":
            self.send_json(200, {"ok": True, "database": _db_path})
            return
        if parsed.path == "/api/stats":
            try:
                conn = get_conn()
                total = conn.execute("SELECT count(*) FROM records").fetchone()[0]
                fams = {r[0]: r[1] for r in conn.execute("SELECT family, count(*) FROM records GROUP BY family")}
                self.send_json(200, {"records": total, "families": fams, "database_bytes": Path(_db_path).stat().st_size if Path(_db_path).exists() else 0})
            except Exception as exc:
                self.send_json(503, {"error": str(exc)})
            return
        if parsed.path in ("/api/search", "/api/search/"):
            key = tuple(sorted(params.items()))
            version = db_version()
            cached = cache_get(key, version)
            if cached is not None:
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(cached)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("X-Search-Cache", "hit")
                self.end_headers()
                self.wfile.write(cached)
                return
            try:
                status, body = search(params)
            except sqlite3.OperationalError as exc:
                status, body = 503, {"error": f"search database unavailable: {exc}"}
            except Exception as exc:
                status, body = 500, {"error": "search failed", "detail": str(exc)}
            data = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            if status == 200:
                cache_put(key, version, data)
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Search-Cache", "miss" if status == 200 else "none")
            self.end_headers()
            self.wfile.write(data)
            return
        self.send_json(404, {"error": "not found"})


def main() -> None:
    global _db_path
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8090)
    ap.add_argument("--bind", default="127.0.0.1")
    ap.add_argument("--db", type=Path, default=DB)
    ap.add_argument("--verbose", action="store_true")
    a = ap.parse_args()
    _db_path = str(a.db)
    srv = ThreadingHTTPServer((a.bind, a.port), Handler)
    srv.daemon_threads = True
    srv.request_queue_size = 256
    srv.verbose = a.verbose
    print(f"MV search service listening on http://{a.bind}:{a.port} (db {_db_path})", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
