#!/usr/bin/env python3
"""Run one named candidate overlay on the public satellite case and record it.

Usage (inside WSL):
  python3 scripts/run_experiment.py <name> [--runs N] [--base-version v07]
Candidate overlays are optional files in experiments/<name>/ (only editable
*.cc/*.hh module files). The v0.7 submission snapshot is restored first so an
overlay never leaks into another experiment.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LAB = ROOT / "osop-lab"
DG = LAB / "datagrump"
EXPERIMENTS = ROOT / "experiments"
LOG = ROOT / "log" / "experiments"
JSONL = ROOT / "log" / "experiments.jsonl"
EDITABLE = ("controller.cc", "controller.hh", "loss_recovery.cc", "loss_recovery.hh",
            "reorder.cc", "reorder.hh", "scheduler.cc", "scheduler.hh")


def latest_result():
    base = LAB / "results"
    if not base.is_dir():
        return None
    dirs = sorted((p for p in base.iterdir() if p.is_dir()), key=lambda p: p.name)
    return dirs[-1] if dirs else None


def prepare(name: str, base_version: str):
    # Use a complete 8-file baseline when available. submission/satellite_*
    # snapshots only contain changed modules, which would let an experiment's
    # changed *_hh file leak into the next candidate.
    base = ROOT / "baseline" / base_version
    if not base.is_dir():
        base = ROOT / "submission" / f"satellite_{base_version}"
    if not base.is_dir():
        raise SystemExit(f"missing base snapshot {base}")
    for fn in EDITABLE:
        src = base / fn
        if src.exists():
            shutil.copyfile(src, DG / fn)
    overlay = EXPERIMENTS / name
    if overlay.is_dir():
        for src in sorted(overlay.iterdir()):
            if src.is_file() and src.suffix in (".cc", ".hh"):
                if src.name not in EDITABLE:
                    raise SystemExit(f"unexpected overlay file {src}")
                shutil.copyfile(src, DG / src.name)


def run_once(name: str, run_index: int, retries: int = 2):
    LOG.mkdir(parents=True, exist_ok=True)
    before = {p.name for p in (LAB / "results").iterdir()} if (LAB / "results").is_dir() else set()
    started = time.time()
    last_error = ""
    for attempt in range(retries + 1):
        proc = subprocess.run(["bash", "run.sh", "satellite"], cwd=LAB, text=True,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        result_path = None
        report = None
        for d in sorted((p for p in (LAB / "results").iterdir() if p.is_dir() and p.name not in before),
                        key=lambda p: p.name, reverse=True) if (LAB / "results").is_dir() else []:
            candidate = d / "satellite" / "report.json"
            if candidate.exists():
                try:
                    report = json.loads(candidate.read_text(encoding="utf-8"))
                    result_path = candidate
                    break
                except Exception as exc:  # noqa: BLE001
                    last_error = f"bad report: {exc}"
        if report and report.get("rounds"):
            row = report["rounds"][0]
            metrics = row.get("metrics", {})
            summary = {
                "time": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
                "name": name,
                "run": run_index,
                "attempt": attempt,
                "score": row.get("final_score"),
                "valid": row.get("valid"),
                "components": row.get("components", {}),
                "goodput_mbps": metrics.get("goodput_mbps"),
                "reorder_p95_ms": metrics.get("reorder_p95_ms"),
                "queueing_delay_p95_ms": metrics.get("queueing_delay_p95_ms"),
                "first_sent": metrics.get("first_sent"),
                "delivered": metrics.get("delivered"),
                "first_lost": metrics.get("first_lost"),
                "recovered_1s": metrics.get("recovered_1s"),
                "retransmissions": metrics.get("retransmissions"),
                "timeout_events": metrics.get("timeout_events"),
                "duplicate_arrivals": metrics.get("duplicate_arrivals"),
                "b_40_43_mbps": metrics.get("b_40_43_mbps"),
                "a_45_48_mbps": metrics.get("a_45_48_mbps"),
                "report": str(result_path),
                "elapsed_s": round(time.time() - started, 1),
            }
            dest = LOG / f"{name}_run{run_index}.json"
            shutil.copyfile(result_path, dest)
            with JSONL.open("a", encoding="utf-8") as f:
                f.write(json.dumps(summary, ensure_ascii=False) + "\n")
            print(f"[{name}] run={run_index} attempt={attempt} score={summary['score']} "
                  f"valid={summary['valid']} components={summary['components']} "
                  f"gput={summary['goodput_mbps']:.2f} reorder={summary['reorder_p95_ms']:.1f}ms "
                  f"loss={summary['first_lost']}/{summary['recovered_1s']} retx={summary['retransmissions']} "
                  f"timeouts={summary['timeout_events']} dup={summary['duplicate_arrivals']} "
                  f"elapsed={summary['elapsed_s']}s", flush=True)
            return summary
        last_error = f"no valid report (exit {proc.returncode}): {proc.stdout[-1200:]}"
        print(f"[{name}] run={run_index} attempt={attempt} failed: {last_error}", flush=True)
    summary = {"time": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
               "name": name, "run": run_index, "score": None, "valid": False,
               "error": last_error, "elapsed_s": round(time.time() - started, 1)}
    with JSONL.open("a", encoding="utf-8") as f:
        f.write(json.dumps(summary, ensure_ascii=False) + "\n")
    return summary


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("name")
    parser.add_argument("--runs", type=int, default=1)
    parser.add_argument("--base-version", default="v07")
    args = parser.parse_args()
    prepare(args.name, args.base_version)
    for i in range(1, args.runs + 1):
        run_once(args.name, i)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
