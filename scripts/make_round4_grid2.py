#!/usr/bin/env python3
"""Generate additional round-4 overlays from the v1.4 snapshot."""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "submission" / "satellite_v14"
OUT = ROOT / "experiments"


def make(name, controller_repl=None, loss_repl=None):
    dest = OUT / name
    dest.mkdir(parents=True, exist_ok=True)
    for fn in ("controller.cc", "controller.hh", "loss_recovery.cc", "loss_recovery.hh"):
        src = SRC / fn
        if not src.exists():
            src = ROOT / "baseline" / "v07" / fn
        text = src.read_text(encoding="utf-8")
        repls = controller_repl if fn == "controller.cc" else loss_repl if fn == "loss_recovery.cc" else None
        if repls:
            for old, new in repls:
                if old not in text:
                    raise SystemExit(f"{name}: missing replacement in {fn}: {old[:80]}")
                text = text.replace(old, new)
        (dest / fn).write_text(text, encoding="utf-8")


def main():
    old_candidate = "max( srtt_ + max( 10.0, 4.0 * rttvar_ ), 1.05 * srtt_ + 10.0 ) );"
    for name, gain0, gain1 in (
        ("v14_floorAB_105_110", "1.05", "1.10"),
        ("v14_floorAB_110_105", "1.10", "1.05"),
        ("v14_floorAB_105_112", "1.05", "1.12"),
    ):
        new = (f"max( srtt_ + max( 10.0, 4.0 * rttvar_ ),\n"
               f"         ( path_id_ == 0 ? {gain0} : {gain1} ) * srtt_ + 10.0 ) );")
        make(name, [(old_candidate, new)])

    make("v14_ratewin_2rtt", [("3 * min_rtt_ms_", "2 * min_rtt_ms_")])
    make("v14_ratewin_4rtt", [("3 * min_rtt_ms_", "4 * min_rtt_ms_")])
    make("v14_gain_106", [("STEADY_GAIN = 1.08", "STEADY_GAIN = 1.06")])
    make("v14_gain_110", [("STEADY_GAIN = 1.08", "STEADY_GAIN = 1.10")])
    make("v14_startup_125", [("STARTUP_GAIN = 1.20", "STARTUP_GAIN = 1.25")])
    make("v14_initial96", [("cwnd_ = 64.0", "cwnd_ = 96.0")])
    make("v14_initial80", [("cwnd_ = 64.0", "cwnd_ = 80.0")])

    # RTO batch limit by measured RTT: 32 for fast path, 64 for slow/high-BDP.
    old_block = """      const uint16_t path = entry.second.info.path_id;
      unsigned int & count = rto_served[path];
      if ( count >= RTO_BATCH_LIMIT ) {"""
    new_block = """      const uint16_t path = entry.second.info.path_id;
      const auto rtt_est = path_rtt_ms_.find( path );
      const unsigned int limit = ( rtt_est != path_rtt_ms_.end()
                                   and rtt_est->second >= 100.0 ) ? 64 : 32;
      unsigned int & count = rto_served[path];
      if ( count >= limit ) {"""
    make("v14_rtoadapt", loss_repl=[(old_block, new_block)])

    # Early retry margin adaptive to path: fast path tighter, slow path looser.
    old_delay = """  uint64_t delay = static_cast<uint64_t>(
    ceil( 1.25 * estimate->second + 10.0 ) );"""
    new_delay = """  const double margin = path_id == 0 ? 1.20 : 1.25;
  uint64_t delay = static_cast<uint64_t>(
    ceil( margin * estimate->second + 10.0 ) );"""
    make("v14_early_ab", loss_repl=[(old_delay, new_delay)])

    print("generated additional v14 grid")


if __name__ == "__main__":
    main()
