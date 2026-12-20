#!/usr/bin/env python3
"""Apply CMS-style change events incrementally.

Pipeline:
  prepare.py --changed EVENTS  -> changed contexts + tracked/routes/search source
  nift build                   -> rebuild only affected pages
  update_search.py             -> update affected SQLite FTS rows/facets
  optional verification script

Event format (one JSON object or array per file):
  {"op": "update", "record": { ...full API-shaped record... }}
  {"op": "add",    "record": { ...full API-shaped record... }}
  {"op": "delete", "family": "items", "id": "items/123"}
"""
from __future__ import annotations
import argparse, json, os, subprocess, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NIFT = os.environ.get("NIFT_BIN", "nift")


def run(cmd: list[str]) -> dict:
    t = time.perf_counter()
    p = subprocess.run(cmd, cwd=ROOT, text=True, capture_output=True)
    if p.returncode:
        sys.stderr.write(p.stdout[-3000:] + "\n" + p.stderr[-3000:] + "\n")
        raise SystemExit(f"command failed ({p.returncode}): {' '.join(cmd)}")
    return {"command": cmd, "seconds": round(time.perf_counter() - t, 3), "stdout_tail": p.stdout[-1000:], "stderr_tail": p.stderr[-1000:]}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--event", action="append", required=True, help="change-event JSON file (repeatable)")
    ap.add_argument("--skip-build", action="store_true")
    ap.add_argument("--skip-search", action="store_true")
    a = ap.parse_args()
    t0 = time.perf_counter()
    stages = {}
    cmd = [sys.executable, str(ROOT / "scripts" / "prepare.py")]
    for e in a.event:
        cmd += ["--changed", str(Path(e).resolve())]
    stages["prepare"] = run(cmd)
    changes = ROOT / "generated" / "changes.jsonl"
    if not a.skip_build:
        stages["nift_build"] = run([NIFT, "build"])
    if not a.skip_search:
        if changes.exists() and changes.stat().st_size:
            stages["search_update"] = run([sys.executable, str(ROOT / "scripts" / "update_search.py")])
        else:
            stages["search_update"] = {"skipped": "no changes"}
    total = round(time.perf_counter() - t0, 3)
    report = {"events": a.event, "seconds": total, "stages": stages}
    (ROOT / "generated" / "incremental-run-report.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({"seconds": total, "stages": {k: v.get("seconds") if "seconds" in v else v for k, v in stages.items()}}, indent=2))


if __name__ == "__main__":
    main()
