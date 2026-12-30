#!/usr/bin/env python3
"""Print a Markdown table aggregating log/experiments.jsonl."""
from __future__ import annotations

import json
import statistics
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
rows = []
for line in (ROOT / "log" / "experiments.jsonl").read_text(encoding="utf-8").splitlines():
    if line.strip():
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            pass
by = defaultdict(list)
for r in rows:
    if isinstance(r.get("score"), (int, float)):
        by[r["name"]].append(r)

print("| 候选 | 轮数 | 均值 | 最低 | 最高 | 吞吐均分 | 调度均分 | 恢复均分 | 乱序均分 |")
print("|---|---:|---:|---:|---:|---:|---:|---:|---:|")
for name, rs in sorted(by.items(), key=lambda kv: -statistics.fmean(x["score"] for x in kv[1])):
    scores = [x["score"] for x in rs]
    cm = {}
    for k in ("goodput", "scheduling", "loss_recovery", "reorder_and_delay"):
        v = [x.get("components", {}).get(k) for x in rs]
        v = [z for z in v if isinstance(z, (int, float))]
        cm[k] = statistics.fmean(v) if v else float("nan")
    print(f"| `{name}` | {len(rs)} | {statistics.fmean(scores):.2f} | {min(scores):.2f} | "
          f"{max(scores):.2f} | {cm['goodput']:.2f} | {cm['scheduling']:.2f} | "
          f"{cm['loss_recovery']:.2f} | {cm['reorder_and_delay']:.2f} |")
