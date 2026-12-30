#!/usr/bin/env python3
"""Snapshot a validated candidate overlay as a new submission version."""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import shutil
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODULES = ("controller.cc", "controller.hh", "loss_recovery.cc", "loss_recovery.hh",
           "reorder.cc", "reorder.hh", "scheduler.cc", "scheduler.hh")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("name")
    ap.add_argument("version", help="e.g. v08")
    ap.add_argument("--base", default="v07")
    ap.add_argument("--scores", default="", help="comma separated debug scores")
    ap.add_argument("--components", default="", help="JSON components of median/best run")
    args = ap.parse_args()
    base = ROOT / "submission" / f"satellite_{args.base}"
    out = ROOT / "submission" / f"satellite_{args.version}"
    out.mkdir(parents=True, exist_ok=True)
    for fn in MODULES:
        src = base / fn
        if src.exists():
            shutil.copyfile(src, out / fn)
    overlay = ROOT / "experiments" / args.name
    if not overlay.is_dir():
        raise SystemExit(f"missing candidate {overlay}")
    for src in sorted(overlay.iterdir()):
        if src.is_file() and src.suffix in (".cc", ".hh"):
            shutil.copyfile(src, out / src.name)
    files = sorted(p for p in out.iterdir() if p.suffix in (".cc", ".hh"))
    zip_path = ROOT / "submission" / f"OSOP_卫星优化_{args.version}.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for p in files:
            zf.write(p, p.name)
    meta = {
        "version": args.version,
        "candidate": args.name,
        "base": args.base,
        "created": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "scores": args.scores,
        "components": args.components,
        "files": {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in files},
        "zip": zip_path.name,
    }
    (out / "version.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(meta, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
