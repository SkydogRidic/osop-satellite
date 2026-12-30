#!/usr/bin/env python3
"""Try accumulating SACK evidence for up to two/three earliest holes (RFC 6675 style)."""
from __future__ import annotations

import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "experiments" / "v14_batch32_15"
OUT = ROOT / "experiments"

OLD = """  if ( new_evidence > 0 and highest_acknowledged != NO_SEQUENCE_NUMBER
       and not packets_.empty() ) {
    auto gap = packets_.begin();
    if ( gap->first < highest_acknowledged
         and not gap->second.sack_retry_used ) {
      gap->second.sack_evidence += new_evidence;
      if ( gap->second.sack_evidence >= SACK_EVIDENCE_THRESHOLD ) {
        gap->second.sack_retry = true;
      }
    }
  }"""


def multi_block(limit: int) -> str:
    return f"""  if ( new_evidence > 0 and highest_acknowledged != NO_SEQUENCE_NUMBER
       and not packets_.empty() ) {{
    unsigned int selected = 0;
    for ( auto gap = packets_.begin();
          gap != packets_.end() and selected < {limit}; ++gap ) {{
      if ( gap->first >= highest_acknowledged ) {{
        break;
      }}
      if ( gap->second.sack_retry_used ) {{
        continue;
      }}
      ++selected;
      gap->second.sack_evidence += new_evidence;
      if ( gap->second.sack_evidence >= SACK_EVIDENCE_THRESHOLD ) {{
        gap->second.sack_retry = true;
      }}
    }}
  }}"""


def build(name, source: Path, limit: int, threshold=None, defer=None):
    dest = OUT / name
    dest.mkdir(parents=True, exist_ok=True)
    for fn in ("controller.cc", "controller.hh", "loss_recovery.hh"):
        (dest / fn).write_text((source / fn).read_text(encoding="utf-8"), encoding="utf-8")
    text = (source / "loss_recovery.cc").read_text(encoding="utf-8")
    if threshold is not None:
        text = text.replace("SACK_EVIDENCE_THRESHOLD = 3", f"SACK_EVIDENCE_THRESHOLD = {threshold}")
    if defer is not None:
        text = text.replace("RTO_DEFER_MS = 15", f"RTO_DEFER_MS = {defer}")
    if OLD not in text:
        raise SystemExit(f"{name}: evidence block not found")
    text = text.replace(OLD, multi_block(limit))
    (dest / "loss_recovery.cc").write_text(text, encoding="utf-8")


def main():
    build("v15_multi2", BASE, 2)
    build("v15_multi3", BASE, 3)
    build("v15_multi2_t2", BASE, 2, threshold=2)
    build("v1432_12_t2_multi2", OUT / "v1432_12_t2", 2)
    print("generated multi-hole SACK variants")


if __name__ == "__main__":
    main()
