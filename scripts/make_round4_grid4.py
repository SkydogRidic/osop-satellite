#!/usr/bin/env python3
"""Combinations of SACK evidence threshold 2 with faster early retry."""
from __future__ import annotations

import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "submission" / "satellite_v14"
OUT = ROOT / "experiments"


def make(name, margin):
    dest = OUT / name
    dest.mkdir(parents=True, exist_ok=True)
    for fn in ("controller.cc", "controller.hh", "loss_recovery.cc", "loss_recovery.hh"):
        text = (SRC / fn).read_text(encoding="utf-8")
        if fn == "loss_recovery.cc":
            text = text.replace("SACK_EVIDENCE_THRESHOLD = 3", "SACK_EVIDENCE_THRESHOLD = 2")
            text = text.replace("1.25 * estimate->second + 10.0",
                                f"{margin:.2f} * estimate->second + 10.0")
        (dest / fn).write_text(text, encoding="utf-8")


def main():
    for tag, margin in (("115", 1.15), ("120", 1.20), ("100", 1.00), ("095", 0.95)):
        make(f"v14_t2_early{tag}", margin)
    print("generated t2 x early combinations")


if __name__ == "__main__":
    main()
