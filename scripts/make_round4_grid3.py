#!/usr/bin/env python3
"""More round-4 v1.4 variants: true early retry margins below RTO."""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "submission" / "satellite_v14" / "loss_recovery.cc"


def make(name, old, new):
    text = SRC.read_text(encoding="utf-8")
    if old not in text:
        raise SystemExit(f"missing in v1.4 loss: {old}")
    dest = ROOT / "experiments" / name
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "loss_recovery.cc").write_text(text.replace(old, new), encoding="utf-8")
    # Reuse v1.4 controller and headers for a complete, unambiguous overlay.
    for fn in ("controller.cc", "controller.hh", "loss_recovery.hh"):
        src = ROOT / "submission" / "satellite_v14" / fn
        if src.exists():
            (dest / fn).write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
        else:
            src = ROOT / "baseline" / "v07" / fn
            (dest / fn).write_text(src.read_text(encoding="utf-8"), encoding="utf-8")


def main():
    old = "ceil( 1.25 * estimate->second + 10.0 ) )"
    for tag in ("100", "095", "090", "085"):
        margin = f"{int(tag)/100:.2f}"
        make(f"v14_early{tag}", old, f"ceil( {margin} * estimate->second + 10.0 ) )")
    print("generated early-retry variants")


if __name__ == "__main__":
    main()
