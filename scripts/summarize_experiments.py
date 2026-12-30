#!/usr/bin/env python3
"""Aggregate log/experiments.jsonl into a per-candidate summary table."""
from __future__ import annotations

import json
import statistics
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
rows = []
for line in (ROOT / "log" / "experiments.jsonl").read_text(encoding="utf-8").splitlines():
    if not line.strip():
        continue
    try:
        rows.append(json.loads(line))
    except json.JSONDecodeError:
        continue

by = defaultdict(list)
for r in rows:
    if isinstance(r.get("score"), (int, float)):
        by[r["name"]].append(r)

print(f"{'candidate':32} {'n':>2} {'mean':>7} {'median':>7} {'min':>7} {'max':>7} "
      f"{'gput':>6} {'sched':>6} {'recov':>6} {'reord':>6}")
for name, rs in sorted(by.items(), key=lambda kv: -statistics.fmean(x["score"] for x in kv[1])):
    scores = [x["score"] for x in rs]
    comp_means = {}
    for key in ("goodput", "scheduling", "loss_recovery", "reorder_and_delay"):
        vals = [x.get("components", {}).get(key) for x in rs]
        vals = [v for v in vals if isinstance(v, (int, float))]
        comp_means[key] = statistics.fmean(vals) if vals else float("nan")
    print(f"{name:32} {len(rs):2d} {statistics.fmean(scores):7.2f} {statistics.median(scores):7.2f} "
          f"{min(scores):7.2f} {max(scores):7.2f} {comp_means['goodput']:6.2f} "
          f"{comp_means['scheduling']:6.2f} {comp_means['loss_recovery']:6.2f} "
          f"{comp_means['reorder_and_delay']:6.2f}")
