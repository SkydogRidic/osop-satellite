#!/usr/bin/env python3
"""Generate round-4 candidate overlays from the v1.4 snapshot."""
from __future__ import annotations

import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "submission" / "satellite_v14"
OUT = ROOT / "experiments"
FILES = ("controller.cc", "controller.hh", "loss_recovery.cc", "loss_recovery.hh",
         "reorder.cc", "reorder.hh", "scheduler.cc", "scheduler.hh")


def make(name, replacements=None, header_repl=None):
    dest = OUT / name
    dest.mkdir(parents=True, exist_ok=True)
    for fn in ("controller.cc", "controller.hh", "loss_recovery.cc", "loss_recovery.hh"):
        src = SRC / fn
        if not src.exists():
            src = ROOT / "baseline" / "v07" / fn
        text = src.read_text(encoding="utf-8")
        if fn == "loss_recovery.cc" and replacements:
            for old, new in replacements:
                if old not in text:
                    raise SystemExit(f"{name}: missing replacement in {fn}: {old[:60]}")
                text = text.replace(old, new)
        if fn == "loss_recovery.hh" and header_repl:
            for old, new in header_repl:
                if old not in text:
                    raise SystemExit(f"{name}: missing header replacement: {old[:60]}")
                text = text.replace(old, new)
        (dest / fn).write_text(text, encoding="utf-8")


def main():
    make("v14_t2", [("SACK_EVIDENCE_THRESHOLD = 3", "SACK_EVIDENCE_THRESHOLD = 2")])
    make("v14_t4", [("SACK_EVIDENCE_THRESHOLD = 3", "SACK_EVIDENCE_THRESHOLD = 4")])
    make("v14_early115", [("1.25 * estimate->second + 10.0", "1.15 * estimate->second + 10.0")])
    make("v14_early120", [("1.25 * estimate->second + 10.0", "1.20 * estimate->second + 10.0")])
    make("v14_early135", [("1.25 * estimate->second + 10.0", "1.35 * estimate->second + 10.0")])
    make("v14_batch28_20", [("RTO_BATCH_LIMIT = 32", "RTO_BATCH_LIMIT = 28")])
    make("v14_batch36_20", [("RTO_BATCH_LIMIT = 32", "RTO_BATCH_LIMIT = 36")])
    make("v14_batch32_15", [("RTO_DEFER_MS = 20", "RTO_DEFER_MS = 15")])
    make("v14_batch32_25", [("RTO_DEFER_MS = 20", "RTO_DEFER_MS = 25")])

    # Allow a bounded number of SACK-triggered retries for one logical packet
    # (fast repair of a lost early retransmission).
    header = [("  bool sack_retry_used = false;\n", "  bool sack_retry_used = false;\n  unsigned int sack_retries_used = 0;\n")]
    base = [
        ("and not gap->second.sack_retry_used ) {",
         "and gap->second.sack_retries_used < 2 ) {"),
        ("      if ( entry.second.deadline_ms > now_ms ) {\n        entry.second.sack_retry = false;\n        entry.second.sack_retry_used = true;\n      }",
         "      if ( entry.second.deadline_ms > now_ms ) {\n        if ( entry.second.sack_retry ) {\n          ++entry.second.sack_retries_used;\n        }\n        entry.second.sack_retry = false;\n        entry.second.sack_retry_used = true;\n      }"),
        ("  it->second.sack_retry_used = true;\n", "  it->second.sack_retry_used = true;\n"),
    ]
    make("v14_resack2", base, header)
    base3 = [
        ("and not gap->second.sack_retry_used ) {",
         "and gap->second.sack_retries_used < 3 ) {"),
        ("      if ( entry.second.deadline_ms > now_ms ) {\n        entry.second.sack_retry = false;\n        entry.second.sack_retry_used = true;\n      }",
         "      if ( entry.second.deadline_ms > now_ms ) {\n        if ( entry.second.sack_retry ) {\n          ++entry.second.sack_retries_used;\n        }\n        entry.second.sack_retry = false;\n        entry.second.sack_retry_used = true;\n      }"),
    ]
    make("v14_resack3", base3, header)
    print("generated v14 grid")


if __name__ == "__main__":
    main()
