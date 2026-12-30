#!/usr/bin/env python3
"""Reconstruct and commit each recorded satellite version, then tag it.

Each version commit contains the runnable module sources in both
osop-lab/datagrump and modules plus the submission snapshot and ZIP.
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DG = ROOT / "osop-lab" / "datagrump"
MODULES = ROOT / "modules"
BASE = ROOT / "baseline" / "v07"
EDITABLE = ("controller.cc", "controller.hh", "loss_recovery.cc", "loss_recovery.hh",
            "reorder.cc", "reorder.hh", "scheduler.cc", "scheduler.hh")

VERSIONS = [
    ("v08", "v0.8-rto-batch32", "feat(satellite): batch-limit RTO retransmissions (v0.8)"),
    ("v09", "v0.9-sack-rto64", "feat(satellite): count distinct SACK progress and pace RTO64/10 (v0.9)"),
    ("v10", "v1.0-sack-rto32", "feat(satellite): combine distinct SACK with RTO32/20 pacing (v1.0)"),
    ("v11", "v1.1-floor112-rto64", "feat(satellite): add 1.12x SRTT RTO floor with RTO64/10 (v1.1)"),
    ("v12", "v1.2-floor112-rto32", "feat(satellite): combine RTO floor 1.12 with RTO32/20 (v1.2)"),
    ("v13", "v1.3-floor110-rto32", "feat(satellite): tune the RTO floor to 1.10x SRTT (v1.3)"),
    ("v14", "v1.4-floor105-rto32", "feat(satellite): tune the RTO floor to 1.05x SRTT (v1.4)"),
    ("v15", "v1.5-rto15", "feat(satellite): shorten RTO batch interval to 15ms (v1.5)"),
    ("v16", "v1.6-gain110", "feat(satellite): raise steady BDP gain to 1.10 (v1.6)"),
    ("v17", "v1.7-defer12-gain110", "feat(satellite): combine RTO 12ms, SACK threshold 2, gain 1.10 (v1.7)"),
    ("v18", "v1.8-batch28-gain110", "feat(satellite): tighten RTO batch to 28 at 12ms with gain 1.10 (v1.8)"),
]


def copy_version(version: str):
    for fn in EDITABLE:
        shutil.copyfile(BASE / fn, DG / fn)
        shutil.copyfile(BASE / fn, MODULES / fn)
    snap = ROOT / "submission" / f"satellite_{version}"
    for src in snap.iterdir():
        if src.is_file() and src.suffix in (".cc", ".hh"):
            shutil.copyfile(src, DG / src.name)
            shutil.copyfile(src, MODULES / src.name)


def run(*args):
    subprocess.run(["git", *args], cwd=ROOT, check=True)


def main():
    for version, tag, message in VERSIONS:
        snap = ROOT / "submission" / f"satellite_{version}"
        if not snap.is_dir():
            raise SystemExit(f"missing submission snapshot {version}")
        copy_version(version)
        run("add", "osop-lab/datagrump", "modules", f"submission/satellite_{version}",
            f"submission/OSOP_卫星优化_{version}.zip")
        run("commit", "-m", message)
        run("tag", "-f", tag)
        print(f"committed {version} -> {tag}", flush=True)


if __name__ == "__main__":
    main()
