#!/usr/bin/env python3
"""Full build pipeline: optional prepare -> Nift build -> search DB -> reports.

Examples:
    scripts/build.py --cold --skip-prepare
    NIFT_BIN=/path/to/nift scripts/build.py --skip-prepare --skip-search

nift build (without --all) is incremental: prepared changed contexts/pages are
rebuilt, unchanged pages remain cached.
"""
from __future__ import annotations
import argparse, json, os, subprocess, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NIFT = os.environ.get("NIFT_BIN", "nift")


def run(cmd: list[str], timeout: int | None = None) -> dict:
    t = time.perf_counter()
    p = subprocess.run(cmd, cwd=ROOT, text=True, capture_output=True, timeout=timeout)
    rec = {"command": cmd, "seconds": round(time.perf_counter() - t, 3), "exit": p.returncode, "stdout_tail": p.stdout[-1500:], "stderr_tail": p.stderr[-1500:]}
    if p.returncode:
        sys.stderr.write(p.stdout[-3000:] + "\n" + p.stderr[-3000:] + "\n")
        raise SystemExit(f"command failed ({p.returncode}): {' '.join(cmd)}")
    return rec


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cold", action="store_true", help="run nift build --all")
    ap.add_argument("--skip-prepare", action="store_true")
    ap.add_argument("--skip-search", action="store_true")
    ap.add_argument("--skip-nift", action="store_true")
    ap.add_argument("--raw", default=os.environ.get("MV_RAW", ""), help="raw API snapshot directory passed to prepare")
    ap.add_argument("--prepare-args", nargs=argparse.REMAINDER, default=[])
    a = ap.parse_args()
    t0 = time.perf_counter()
    stages = {}
    if not a.skip_prepare:
        pcmd = [sys.executable, str(ROOT / "scripts" / "prepare.py")]
        if a.raw: pcmd += ["--raw", a.raw]
        pcmd += a.prepare_args
        stages["prepare"] = run(pcmd)
    if not a.skip_nift:
        cmd = [NIFT, "build"] + (["--all"] if a.cold else [])
        stages["nift_build"] = run(cmd)
    if not a.skip_search:
        stages["search_build"] = run([sys.executable, str(ROOT / "scripts" / "build_search.py")])
    total = round(time.perf_counter() - t0, 3)
    report = {"mode": "cold" if a.cold else "incremental", "nift_bin": NIFT, "seconds": total, "stages": stages}
    try:
        report["du"] = {
            "public_bytes": int(subprocess.run(["du", "-sb", str(ROOT / "public")], capture_output=True, text=True, check=True).stdout.split()[0]),
            "generated_bytes": int(subprocess.run(["du", "-sb", str(ROOT / "generated")], capture_output=True, text=True, check=True).stdout.split()[0]),
            "nift_bytes": int(subprocess.run(["du", "-sb", str(ROOT / ".nift")], capture_output=True, text=True, check=True).stdout.split()[0]),
        }
    except Exception:
        pass
    (ROOT / "generated" / "build-report.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({"mode": report["mode"], "seconds": total, "stages": {k: v["seconds"] for k, v in stages.items()}, "du": report.get("du")}, indent=2))


if __name__ == "__main__":
    main()
