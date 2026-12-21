#!/usr/bin/env python3
"""Build and run the native Go preparation engine.

Full import:
    scripts/prepare.py --raw /root/data/mv/raw
Incremental change-set:
    scripts/prepare.py --changed events/update.json [--changed events/add.json ...]

The engine writes compact per-record contexts under generated/data/routes,
the tracked-page registry for Nift, compact row-array record contexts, routes.jsonl and per-family search JSONL
sources. Raw API snapshots live outside version control.
"""
from __future__ import annotations
import os, subprocess, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "scripts" / "prepare_go"
BIN = ROOT / ".build" / "prepare-go"
MODE = "agent"


def ensure_binary() -> None:
    if BIN.exists():
        newest = max((SRC / "main.go").stat().st_mtime_ns, (SRC / "go.mod").stat().st_mtime_ns)
        if BIN.stat().st_mtime_ns >= newest:
            return
    BIN.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["go", "build", "-o", str(BIN), "."], cwd=SRC, check=True)


if __name__ == "__main__":
    ensure_binary()
    os.environ.setdefault("GOGC", "400")
    os.execv(str(BIN), [str(BIN), "--root", str(ROOT), "--mode", MODE, *sys.argv[1:]])
