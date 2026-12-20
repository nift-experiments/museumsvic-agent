#!/usr/bin/env python3
"""Local preview server: clean-URL static pages plus /api proxy to search_server."""
from __future__ import annotations
import argparse, http.server, urllib.error, urllib.parse, urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PUBLIC = ROOT / "public"
SEARCH = "http://127.0.0.1:8090"


class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(PUBLIC), **kwargs)

    def log_message(self, fmt: str, *args) -> None:
        pass

    def _proxy(self) -> bool:
        if self.path.startswith("/api/"):
            url = SEARCH + self.path
            try:
                with urllib.request.urlopen(url, timeout=30) as r:
                    data = r.read()
                    self.send_response(r.status)
                    for k in ("Content-Type", "Cache-Control"):
                        if r.headers.get(k):
                            self.send_header(k, r.headers[k])
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
            except urllib.error.HTTPError as e:
                data = e.read()
                self.send_response(e.code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            except Exception:
                data = b'{"error":"search service unavailable"}'
                self.send_response(503)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            return True
        return False

    def do_GET(self) -> None:
        if self._proxy():
            return
        parsed = urllib.parse.urlsplit(self.path)
        path = urllib.parse.unquote(parsed.path)
        target = PUBLIC / path.lstrip("/")
        if path == "/":
            target = PUBLIC / "index.html"
        elif path.endswith("/"):
            target = target / "index.html"
        elif target.is_dir():
            target = target / "index.html"
        elif not target.exists() and (PUBLIC / (path.lstrip("/") + ".html")).exists():
            target = PUBLIC / (path.lstrip("/") + ".html")
        if target.is_file() and target.resolve().is_relative_to(PUBLIC.resolve()):
            data = target.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", self.guess_type(str(target)))
            self.send_header("Content-Length", str(len(data)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(data)
            return
        self.send_error(404)


def main() -> None:
    global SEARCH
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--bind", default="127.0.0.1")
    ap.add_argument("--search-url", default=SEARCH)
    a = ap.parse_args()
    SEARCH = a.search_url.rstrip("/")
    srv = http.server.ThreadingHTTPServer((a.bind, a.port), Handler)
    srv.daemon_threads = True
    print(f"MV preview listening on http://{a.bind}:{a.port} (search {SEARCH})", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
