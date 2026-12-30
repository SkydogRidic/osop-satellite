#!/usr/bin/env python3
"""Path-specific early-retry margins on top of defer12 + SACK threshold2."""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "experiments" / "v1432_12_t2"
OUT = ROOT / "experiments"


def build(name, a, b):
    dest = OUT / name
    dest.mkdir(parents=True, exist_ok=True)
    for fn in ("controller.cc", "controller.hh", "loss_recovery.hh"):
        (dest / fn).write_text((SRC / fn).read_text(encoding="utf-8"), encoding="utf-8")
    text = (SRC / "loss_recovery.cc").read_text(encoding="utf-8")
    old = "  uint64_t delay = static_cast<uint64_t>(\n    ceil( 1.25 * estimate->second + 10.0 ) );"
    new = (
        f"  const double margin = path_id == 0 ? {a:.2f} : {b:.2f};\n"
        "  uint64_t delay = static_cast<uint64_t>(\n"
        "    ceil( margin * estimate->second + 10.0 ) );"
    )
    if old not in text:
        raise SystemExit(f"{name}: early delay anchor missing")
    (dest / "loss_recovery.cc").write_text(text.replace(old, new), encoding="utf-8")


def main():
    for name, a, b in (
        ("v1432_12_t2_earlyA125_B095", 1.25, 0.95),
        ("v1432_12_t2_earlyA115_B095", 1.15, 0.95),
        ("v1432_12_t2_earlyA125_B100", 1.25, 1.00),
        ("v1432_12_t2_earlyA115_B090", 1.15, 0.90),
        ("v1432_12_t2_earlyA095_B125", 0.95, 1.25),
    ):
        build(name, a, b)
    print("generated path-specific early-retry variants")


if __name__ == "__main__":
    main()
