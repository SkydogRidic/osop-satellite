#!/usr/bin/env python3
"""Controller-focused variants on top of v1.5."""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "experiments" / "v14_batch32_15"
OUT = ROOT / "experiments"


def build(name, repls):
    dest = OUT / name
    dest.mkdir(parents=True, exist_ok=True)
    for fn in ("controller.cc", "controller.hh", "loss_recovery.cc", "loss_recovery.hh"):
        text = (SRC / fn).read_text(encoding="utf-8")
        if fn == "controller.cc":
            for old, new in repls:
                if old not in text:
                    raise SystemExit(f"{name}: missing {old}")
                text = text.replace(old, new)
        (dest / fn).write_text(text, encoding="utf-8")


def main():
    build("v15_initial80", [("cwnd_ = 64.0", "cwnd_ = 80.0")])
    build("v15_initial96", [("cwnd_ = 64.0", "cwnd_ = 96.0")])
    build("v15_gain106", [("STEADY_GAIN = 1.08", "STEADY_GAIN = 1.06")])
    build("v15_gain110", [("STEADY_GAIN = 1.08", "STEADY_GAIN = 1.10")])
    build("v15_startup125", [("STARTUP_GAIN = 1.20", "STARTUP_GAIN = 1.25")])
    build("v15_ratewin2", [("3 * min_rtt_ms_", "2 * min_rtt_ms_")])
    build("v15_ratewin35", [("3 * min_rtt_ms_", "7 * min_rtt_ms_ / 2")])
    build("v15_ratewin25", [("3 * min_rtt_ms_", "5 * min_rtt_ms_ / 2")])
    build("v15_mincwnd24", [("max( 16.0, min( 4096.0, target ) )",
                              "max( 24.0, min( 4096.0, target ) )")])
    print("generated controller variants")


if __name__ == "__main__":
    main()
