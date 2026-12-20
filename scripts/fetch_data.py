#!/usr/bin/env python3
"""Resumable metadata acquisition and validation for Museums Victoria Collections.

Guidance from the public API documentation: identify your client with a
User-Agent and stay at or below 20 requests per 10 seconds. This script uses a
more smooth default interval of 0.65 seconds (about 15.4 requests per 10 seconds), honors Retry-After,
and only downloads JSON metadata pages. Image, audio and video binaries are
never fetched. The public API is geo-restricted; run acquisition from Australia.
"""
from __future__ import annotations
import argparse, concurrent.futures, email.utils, gzip, json, os, pathlib, random, sys, threading, time, urllib.error, urllib.request
from collections import deque

API = "https://collections.museumsvictoria.com.au/api"
UA = "Nift-MV-Migration-Experiment/1.0 (unofficial public collection-metadata experiment; https://nift.dev)"
FAMILIES = ("items", "specimens", "species", "articles")
PERPAGE = 100


class Limiter:
    """Smooth fixed-interval pacing (no bursts across server windows)."""
    def __init__(self, interval_s: float):
        self.interval = interval_s
        self.next = 0.0
        self.lock = threading.Lock()

    def acquire(self) -> None:
        with self.lock:
            now = time.monotonic()
            when = max(now, self.next)
            self.next = when + self.interval
        delay = when - time.monotonic()
        if delay > 0:
            time.sleep(delay)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", type=pathlib.Path, default=pathlib.Path(os.environ.get("MV_DATA_ROOT", "/root/data/mv")))
    ap.add_argument("--validate-only", action="store_true")
    ap.add_argument("--interval", type=float, default=0.65, help="seconds between request starts (0.65 ≈ 15.4 requests/10 s, below the 20/10 s documented limit; smooth pacing avoids burst-window 429s)")
    ap.add_argument("--workers", type=int, default=12, help="concurrent HTTP workers; the smooth interval limiter remains the hard request-rate cap")
    ap.add_argument("--families", nargs="*", default=list(FAMILIES))
    a = ap.parse_args()
    root = a.root
    raw = root / "raw"
    raw.mkdir(parents=True, exist_ok=True)
    snapshot_path = root / "snapshot.json"
    snapshot = json.loads(snapshot_path.read_text()) if snapshot_path.exists() else None

    if a.validate_only:
        problems = []
        if not snapshot:
            problems.append("snapshot.json is missing")
            summary = {}
        else:
            summary = {}
            for fam in FAMILIES:
                files = sorted((raw / fam).glob("page-*.json.gz"))
                expect_pages = snapshot["families"][fam]["total_pages"]
                count = 0
                valid = 0
                for p in files:
                    try:
                        data = json.load(gzip.open(p, "rt", encoding="utf-8"))
                        if not isinstance(data, list) or not data:
                            problems.append(f"invalid/empty page {p.name}")
                            continue
                        valid += 1
                        count += len(data)
                    except Exception as exc:
                        problems.append(f"cannot read {p}: {exc}")
                if len(files) != expect_pages:
                    problems.append(f"{fam}: page count {len(files)} != {expect_pages}")
                if count != snapshot["families"][fam]["total_results"]:
                    problems.append(f"{fam}: record count {count} != {snapshot['families'][fam]['total_results']}")
                # Validate unique IDs and family prefix ordering-independent
                seen = set()
                dupes = 0
                for p in files:
                    data = json.load(gzip.open(p, "rt", encoding="utf-8"))
                    for r in data:
                        rid = r.get("id")
                        if rid in seen:
                            dupes += 1
                        else:
                            seen.add(rid)
                if dupes:
                    problems.append(f"{fam}: {dupes} duplicate record ids")
                summary[fam] = {"pages": len(files), "valid_pages": valid, "records": count, "unique_ids": len(seen), "bytes_gzip": sum(p.stat().st_size for p in files)}
                print(f"validated {fam}: {count} records across {len(files)} pages", flush=True)
        report = {"ok": not problems, "problems": problems, "snapshot": snapshot.get("total_results") if snapshot else None, "families": summary, "checked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        out = root / "validation-summary.json"
        out.write_text(json.dumps(report, indent=2) + "\n")
        print(json.dumps(report, indent=2))
        if problems:
            sys.exit(1)
        return

    limiter = Limiter(a.interval)
    stats_lock = threading.Lock()
    stats = {"requests": 0, "pages": 0, "bytes": 0, "retries": 0, "errors": 0}

    def fetch(family: str, page: int, attempts: int = 8):
        url = f"{API}/{family}?perpage={PERPAGE}&page={page}"
        for attempt in range(attempts):
            limiter.acquire()
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json, */*;q=0.5", "Accept-Encoding": "identity"})
            try:
                with urllib.request.urlopen(req, timeout=90) as r:
                    body = r.read()
                    headers = {k.lower(): v for k, v in r.headers.items()}
                    if r.status != 200 or "json" not in headers.get("content-type", ""):
                        raise RuntimeError(f"bad response {r.status} {headers.get('content-type')} {body[:120]!r}")
                    data = json.loads(body)
                    if not isinstance(data, list):
                        raise RuntimeError("response is not a JSON array")
                    with stats_lock:
                        stats["requests"] += 1
                    return data, headers
            except urllib.error.HTTPError as e:
                with stats_lock:
                    stats["requests"] += 1
                    stats["retries"] += 1
                retry_after = e.headers.get("Retry-After") if e.headers else None
                delay = None
                if retry_after:
                    try:
                        delay = float(retry_after)
                    except ValueError:
                        try:
                            delay = max(0.0, email.utils.parsedate_to_datetime(retry_after).timestamp() - time.time())
                        except Exception:
                            delay = None
                if delay is None:
                    delay = min(120, 5 * (2 ** attempt)) + random.random() * 2
                print(f"HTTP {e.code} {family} page {page}: retry in {delay:.1f}s", flush=True)
                time.sleep(delay)
            except Exception as e:
                with stats_lock:
                    stats["retries"] += 1
                print(f"ERR {family} page {page}: {e}; retry {attempt + 1}", flush=True)
                time.sleep(min(60, 3 * (2 ** attempt)) + random.random())
        raise RuntimeError(f"failed {family} page {page} after {attempts} attempts")

    def valid_page(path: pathlib.Path, expected_last: bool = False):
        try:
            with gzip.open(path, "rt", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, list) or not data:
                return None
            if len(data) > PERPAGE or (not expected_last and len(data) != PERPAGE):
                return None
            return data
        except Exception:
            return None

    def write_page(family: str, page: int, data) -> None:
        p = raw / family / f"page-{page:06d}.json.gz"
        tmp = p.with_suffix(".tmp")
        rawb = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        p.parent.mkdir(parents=True, exist_ok=True)
        with gzip.open(tmp, "wb", compresslevel=5) as f:
            f.write(rawb)
        os.replace(tmp, p)
        with stats_lock:
            stats["pages"] += 1
            stats["bytes"] += len(rawb)

    probe = {}
    known = snapshot["families"] if snapshot else {}
    for fam in a.families:
        p1 = raw / fam / "page-000001.json.gz"
        if fam in known and valid_page(p1) is not None:
            info = known[fam]
            probe[fam] = {"total_results": info["total_results"], "total_pages": info["total_pages"], "sample_keys": info.get("sample_keys", [])}
            print(f"{fam}: resuming from snapshot ({info['total_results']} records / {info['total_pages']} pages)", flush=True)
            continue
        data, headers = fetch(fam, 1)
        total_results = int(headers.get("total-results", "0"))
        total_pages = int(headers.get("total-pages", "0"))
        if total_results <= 0 or total_pages <= 0:
            raise RuntimeError(f"missing totals for {fam}: {headers}")
        probe[fam] = {"total_results": total_results, "total_pages": total_pages, "fetched_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "sample_keys": sorted(data[0].keys()) if data else []}
        write_page(fam, 1, data)
        print(f"{fam}: total_results={total_results} total_pages={total_pages} first_page={len(data)}", flush=True)

    snap = {
        "api_root": API, "user_agent": UA, "perpage": PERPAGE,
        "request_interval_seconds": a.interval,
        "requested_at": (snapshot or {}).get("requested_at", time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())),
        "resumed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "families": probe, "total_results": sum(x["total_results"] for x in probe.values()),
        "licensing": {"collection_data": "CC0", "curatorial_text": "CC BY 4.0 unless otherwise stated", "media": "individual rights; no media binaries downloaded"},
    }
    snapshot_path.write_text(json.dumps(snap, indent=2) + "\n")

    def get_page(fam: str, page: int) -> None:
        expected_last = page == probe[fam]["total_pages"]
        p = raw / fam / f"page-{page:06d}.json.gz"
        if valid_page(p, expected_last) is not None:
            return
        data, _ = fetch(fam, page)
        if not data:
            raise RuntimeError(f"empty page {fam}/{page}")
        if page < probe[fam]["total_pages"] and len(data) != PERPAGE:
            raise RuntimeError(f"short page {fam}/{page}: {len(data)} != {PERPAGE}")
        write_page(fam, page, data)

    jobs = [(fam, page) for fam in a.families for page in range(1, probe[fam]["total_pages"] + 1)]
    failure = None

    def work(job):
        nonlocal failure
        fam, page = job
        for attempt in range(3):
            try:
                get_page(fam, page)
                return
            except Exception as e:
                print(f"page failure {fam}/{page} attempt {attempt + 1}: {e}", flush=True)
                time.sleep(5)
        failure = f"{fam}/{page}"

    with concurrent.futures.ThreadPoolExecutor(max_workers=a.workers) as ex:
        futs = [ex.submit(work, j) for j in jobs]
        for i, _ in enumerate(concurrent.futures.as_completed(futs), 1):
            if i % 100 == 0 or i == len(futs):
                print(json.dumps({"done": i, "total": len(futs), **stats, "time": time.strftime("%H:%M:%SZ", time.gmtime())}), flush=True)
    if failure:
        raise SystemExit(f"FAILED {failure}")
    print("ACQUISITION_COMPLETE (run with --validate-only to verify record/page totals)", flush=True)


if __name__ == "__main__":
    main()
