#!/usr/bin/env python3
"""Per-path RTO burst pacing on top of v1.5 (batch 32 per 15ms)."""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "experiments" / "v14_batch32_15"


def build(name, limit_b, defer_b):
    dest = ROOT / "experiments" / name
    dest.mkdir(parents=True, exist_ok=True)
    for fn in ("controller.cc", "controller.hh", "loss_recovery.hh"):
        (dest / fn).write_text((SRC / fn).read_text(encoding="utf-8"), encoding="utf-8")
    text = (SRC / "loss_recovery.cc").read_text(encoding="utf-8")
    old = (
        "      const uint16_t path = entry.second.info.path_id;\n"
        "      unsigned int & count = rto_served[path];\n"
        "      if ( count >= RTO_BATCH_LIMIT ) {\n"
        "        entry.second.deadline_ms = now_ms + RTO_DEFER_MS;"
    )
    new = (
        "      const uint16_t path = entry.second.info.path_id;\n"
        f"      const unsigned int path_limit = path == 1 ? {limit_b} : RTO_BATCH_LIMIT;\n"
        f"      const uint64_t path_defer = path == 1 ? {defer_b} : RTO_DEFER_MS;\n"
        "      unsigned int & count = rto_served[path];\n"
        "      if ( count >= path_limit ) {\n"
        "        entry.second.deadline_ms = now_ms + path_defer;"
    )
    if old not in text:
        raise SystemExit(f"{name}: pacing anchor missing")
    (dest / "loss_recovery.cc").write_text(text.replace(old, new), encoding="utf-8")


def main():
    for name, limit_b, defer_b in (
        ("v15_b64", 64, 15),
        ("v15_b48", 48, 15),
        ("v15_b32_10", 32, 10),
        ("v15_b64_10", 64, 10),
        ("v15_b64_12", 64, 12),
        ("v15_b48_10", 48, 10),
    ):
        build(name, limit_b, defer_b)
    print("generated per-path RTO pacing variants")


if __name__ == "__main__":
    main()
