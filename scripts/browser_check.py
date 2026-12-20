#!/usr/bin/env python3
"""HTTP/headless-browser smoke check for a running preview or nginx server."""
from __future__ import annotations
import argparse, json, re, shutil, subprocess, sys, time, urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def get(url: str) -> tuple[int, str, dict]:
    req = urllib.request.Request(url, headers={"User-Agent": "MV-Browser-Check/1.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.status, r.read().decode("utf-8", errors="replace"), dict(r.headers)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8080")
    ap.add_argument("--record", default="/items/1481662")
    ap.add_argument("--query", default="lantern slide")
    ap.add_argument("--screenshot", type=Path)
    a = ap.parse_args()
    base = a.base.rstrip("/")
    errors = []
    checks = {}
    for path in ["/", "/about", "/licences", "/search", a.record, "/assets/" + ("agent.css" if (ROOT / "public/assets/agent.css").exists() and not (ROOT / "public/assets/style.css").exists() else "style.css")]:
        try:
            status, body, headers = get(base + path)
            if status != 200:
                errors.append(f"{path}: HTTP {status}")
            if path != "/search" and not path.startswith("/assets/") and "Unofficial Nift Labs migration" not in body:
                errors.append(f"{path}: independence notice missing")
            if re.search(r"<img\b|<audio\b|<video\b|<source\b|content/media/", body, re.I):
                errors.append(f"{path}: remote/media element present")
        except Exception as exc:
            errors.append(f"{path}: {exc}")
    checks["http_pages"] = "ok" if not errors else "failed"
    # Search API and JavaScript rendering.
    try:
        status, body, _ = get(base + "/api/health")
        if status != 200 or '"ok":true' not in body.replace(" ", ""):
            errors.append("search API health failed")
        import urllib.parse
        q = urllib.parse.urlencode({"q": a.query, "page": 1, "per_page": 5})
        status, body, _ = get(base + "/api/search?" + q)
        data = json.loads(body)
        if not data.get("results"):
            errors.append("search API returned no results for smoke query")
        checks["search_api"] = {"total": data.get("total"), "returned": len(data.get("results", []))}
    except Exception as exc:
        errors.append(f"search API: {exc}")
    chrome = next((shutil.which(x) for x in ["chromium-browser", "chromium", "google-chrome", "chrome"] if shutil.which(x)), None)
    if chrome:
        cmd = [chrome, "--headless", "--no-sandbox", "--disable-gpu", "--virtual-time-budget=7000", "--dump-dom", base + "/search?" + urllib.parse.urlencode({"q": a.query})]
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=45)
            dom = p.stdout
            rendered = dom.count('class="result-title"')
            checks["headless_search"] = {"rendered_results": rendered}
            if rendered < 1:
                errors.append("headless browser rendered no search results")
            if a.screenshot:
                a.screenshot.parent.mkdir(parents=True, exist_ok=True)
                subprocess.run([chrome, "--headless", "--no-sandbox", "--disable-gpu", "--hide-scrollbars", "--window-size=1365,1000", f"--screenshot={a.screenshot}", base + a.record], capture_output=True, timeout=45)
        except Exception as exc:
            errors.append(f"headless browser: {exc}")
    else:
        checks["headless_search"] = "chromium unavailable; skipped"
    report = {"ok": not errors, "errors": errors, "checks": checks, "base": base, "record": a.record, "checked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    (ROOT / "generated" / "browser-check.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))
    if errors:
        sys.exit(1)


if __name__ == "__main__":
    main()
