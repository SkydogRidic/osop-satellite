#!/usr/bin/env python3
"""Build parameterized round-5 overlays on top of v1.4."""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "submission" / "satellite_v14"
OUT = ROOT / "experiments"


def build(name, *, limit=32, defer=20, threshold=3, margin=1.25, resack=1, floor=None, skip=None):
    dest = OUT / name
    dest.mkdir(parents=True, exist_ok=True)
    for fn in ("controller.cc", "controller.hh", "loss_recovery.cc", "loss_recovery.hh"):
        text = (SRC / fn).read_text(encoding="utf-8")
        if fn == "loss_recovery.hh" and resack > 1:
            text = text.replace(
                "  bool sack_retry_used = false;\n",
                "  bool sack_retry_used = false;\n  unsigned int sack_retries_used = 0;\n",
            )
        if fn == "loss_recovery.cc":
            text = text.replace("RTO_DEFER_MS = 20", f"RTO_DEFER_MS = {defer}")
            text = text.replace("RTO_BATCH_LIMIT = 32", f"RTO_BATCH_LIMIT = {limit}")
            text = text.replace("SACK_EVIDENCE_THRESHOLD = 3", f"SACK_EVIDENCE_THRESHOLD = {threshold}")
            if margin != 1.25:
                text = text.replace("1.25 * estimate->second + 10.0",
                                    f"{margin:.2f} * estimate->second + 10.0")
            if resack > 1:
                text = text.replace(
                    "and not gap->second.sack_retry_used ) {",
                    f"and gap->second.sack_retries_used < {resack} ) {{",
                )
                text = text.replace(
                    "      if ( entry.second.deadline_ms > now_ms ) {\n"
                    "        entry.second.sack_retry = false;\n"
                    "        entry.second.sack_retry_used = true;\n"
                    "      }",
                    "      if ( entry.second.deadline_ms > now_ms ) {\n"
                    "        if ( entry.second.sack_retry ) {\n"
                    "          ++entry.second.sack_retries_used;\n"
                    "        }\n"
                    "        entry.second.sack_retry = false;\n"
                    "        entry.second.sack_retry_used = true;\n"
                    "      }",
                )
        if fn == "controller.cc" and floor is not None:
            if isinstance(floor, (tuple, list)):
                a, b = floor
                new_floor = (
                    "max( srtt_ + max( 10.0, 4.0 * rttvar_ ),\n"
                    f"         ( path_id_ == 0 ? {a:.2f} : {b:.2f} ) * srtt_ + 10.0 ) );")
            else:
                new_floor = (
                    "max( srtt_ + max( 10.0, 4.0 * rttvar_ ),\n"
                    f"         {floor:.2f} * srtt_ + 10.0 ) );")
            old = ("max( srtt_ + max( 10.0, 4.0 * rttvar_ ),\n"
                   "         1.05 * srtt_ + 10.0 ) );")
            if old not in text:
                old = "max( srtt_ + max( 10.0, 4.0 * rttvar_ ), 1.05 * srtt_ + 10.0 ) );"
            if old not in text:
                raise SystemExit(f"{name}: missing floor anchor")
            text = text.replace(old, new_floor)
        (dest / fn).write_text(text, encoding="utf-8")
    if skip is not None:
        reorder = (ROOT / "baseline" / "v07" / "reorder.cc").read_text(encoding="utf-8")
        reorder = reorder.replace("SKIP_AFTER_BUFFERED = 1024", f"SKIP_AFTER_BUFFERED = {skip}")
        (dest / "reorder.cc").write_text(reorder, encoding="utf-8")


def main():
    # Next-wave combinations.
    build("v1432_15_resack2", defer=15, resack=2)
    build("v1432_15_t2_resack2", defer=15, threshold=2, resack=2)
    build("v1432_15_early115_resack2", defer=15, margin=1.15, resack=2)
    build("v1432_15_t2_early115_resack2", defer=15, threshold=2, margin=1.15, resack=2)
    build("v1432_15_t2_early120", defer=15, threshold=2, margin=1.20)
    build("v1432_15_early110", defer=15, margin=1.10)
    build("v1432_15_early112", defer=15, margin=1.12)
    build("v1432_15_early118", defer=15, margin=1.18)
    build("v1432_15_skip896", defer=15, skip=896)
    build("v1432_15_skip768", defer=15, skip=768)
    build("v1432_15_floor_105_110", defer=15, floor=(1.05, 1.10))
    build("v1432_15_floor_110_105", defer=15, floor=(1.10, 1.05))
    print("generated round-5 combos")


if __name__ == "__main__":
    main()
