#!/usr/bin/env python3
"""Render one changed/added record into an isolated Nift preview project.

The main project's tracked registry, generated contexts, outputs and search DB
are never modified. The preview HTML is written under .build/previews/.
"""
from __future__ import annotations
import argparse, json, os, shutil, subprocess, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NIFT = os.environ.get("NIFT_BIN", "nift")


def run(cmd, cwd, env=None):
    p = subprocess.run(cmd, cwd=cwd, env=env, text=True, capture_output=True)
    if p.returncode:
        sys.stderr.write(p.stdout[-4000:] + "\n" + p.stderr[-4000:] + "\n")
        raise SystemExit(f"failed ({p.returncode}): {' '.join(cmd)}")
    return p


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--event", required=True, type=Path)
    ap.add_argument("--output-dir", type=Path, default=ROOT / ".build" / "previews")
    a = ap.parse_args()
    ev = json.loads(a.event.read_text())
    if isinstance(ev, list):
        ev = ev[0]
    if not ev.get("record"):
        raise SystemExit("preview requires an add or update event with a full record")
    fam = ev["record"].get("recordType") or ""
    fam = {"item": "items", "specimen": "specimens", "article": "articles"}.get(fam, fam)
    if not fam and "/" in str(ev["record"].get("id", "")):
        fam = ev["record"]["id"].split("/")[0]
    tpl = {"items": "templates/record_item.html", "specimens": "templates/record_specimen.html", "species": "templates/record_species.html", "articles": "templates/record_article.html"}[fam]
    work = ROOT / ".build" / "preview-work"
    if work.exists():
        shutil.rmtree(work)
    (work / "templates").parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(ROOT / "templates", work / "templates")
    (work / "public").mkdir(parents=True, exist_ok=True)
    shutil.copytree(ROOT / "public" / "assets", work / "public" / "assets", dirs_exist_ok=True)
    (work / ".nift").mkdir(parents=True, exist_ok=True)
    shutil.copy2(ROOT / ".nift" / "config.json", work / ".nift" / "config.json")
    ctx_out = work / ".preview-context.json"
    # Prepare one context through the same Go engine, without writing into the live project.
    p = run([sys.executable, str(ROOT / "scripts" / "prepare.py"), "--preview-event", str(a.event), "--preview-out", str(ctx_out), "--preview-template", tpl], cwd=work)
    info = json.loads(p.stdout.strip().splitlines()[-1])
    rid = info["id"]
    ctx_path = work / "generated" / "data" / "routes" / f"{rid}.json"
    ctx_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(ctx_out, ctx_path)
    tracked = {"tracked": [{"name": rid, "title": info["title"], "template": info["template"]}]}
    (work / ".nift" / "tracked.json").write_text(json.dumps(tracked) + "\n")
    env = os.environ.copy()
    env["NIFT_BIN"] = NIFT
    run([NIFT, "build", "--all"], cwd=work, env=env)
    html = work / "public" / f"{rid}.html"
    if not html.is_file():
        raise SystemExit(f"preview output missing: {html}")
    a.output_dir.mkdir(parents=True, exist_ok=True)
    dest = a.output_dir / (rid.replace("/", "_") + ".html")
    shutil.copy2(html, dest)
    print(json.dumps({"ok": True, "id": rid, "preview": str(dest), "isolated_work": str(work), "live_project_modified": False}, indent=2))


if __name__ == "__main__":
    main()
