#!/usr/bin/env python3
"""Run all three official seeds for one candidate, retrying transient harness errors.

Usage (inside WSL): python3 scripts/run_official.py <name> [--seeds 3]
This mirrors lab.evaluation.assess(mode='official') but retries a round when the
link log is transiently incomplete (a known host-scheduling failure mode).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import statistics
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from run_experiment import prepare  # noqa: E402


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("name")
    parser.add_argument("--base-version", default="v07")
    parser.add_argument("--seeds", type=int, default=3)
    args = parser.parse_args()
    prepare(args.name, args.base_version)
    sys.path.insert(0, str(ROOT / "osop-lab"))
    from lab import ROOT as LABROOT, SEEDS
    from lab.evaluation import diagnostics
    from lab.metrics import collect
    from lab.runner import compile_project, round_log, run_round
    from lab.scoring import evaluate

    outdir = ROOT / "log" / "official"
    outdir.mkdir(parents=True, exist_ok=True)
    started = time.time()
    rounds = []
    with TemporaryDirectory(prefix="osop-official-") as tmp:
        tmp = Path(tmp)
        warnings = compile_project(tmp, template=LABROOT)
        if warnings:
            print(warnings[:1000], flush=True)
        for seed in SEEDS[: args.seeds]:
            result = None
            last_error = None
            for attempt in range(3):
                directory = tmp / (f"satellite-{seed}" + (f"-retry{attempt}" if attempt else ""))
                try:
                    run_round(tmp, "satellite", seed, directory, window=1024)
                    metrics = collect("satellite", directory)
                except Exception as exc:  # noqa: BLE001 - retry any incomplete harness round
                    last_error = f"{type(exc).__name__}: {exc}"
                    print(f"[official:{args.name}] seed={seed} attempt={attempt} failed: {last_error}",
                          flush=True)
                    continue
                diag = diagnostics(directory)
                metrics["timeout_events"] = diag.get("timeouts")
                if diag.get("samples"):
                    metrics["sender_samples"] = diag.get("samples", [])
                if diag.get("receiver_samples"):
                    metrics["receiver_samples"] = diag["receiver_samples"]
                result = evaluate("satellite", metrics)
                result["metrics"] = metrics
                result["seed"] = seed
                result["round_log"] = round_log(directory)[-20000:]
                rounds.append(result)
                print(f"[official:{args.name}] seed={seed} attempt={attempt} "
                      f"score={result.get('final_score')} valid={result.get('valid')} "
                      f"components={result.get('components')}", flush=True)
                break
            if result is None:
                result = {"scenario": "satellite", "valid": False, "final_score": 0,
                          "max_score": 100, "components": {}, "reason": last_error, "seed": seed}
                rounds.append(result)
    scores = [r.get("final_score") or 0 for r in rounds]
    ordered = sorted(rounds, key=lambda r: r.get("final_score") or 0)
    median_row = ordered[len(ordered) // 2]
    report = {"scenario": "satellite", "mode": "official-retry-safe",
              "rounds": rounds, "final_score": median_row.get("final_score"),
              "components": median_row.get("components"),
              "max_score": median_row.get("max_score")}
    dest = outdir / f"{args.name}.json"
    if dest.exists():
        stamp = dt.datetime.fromtimestamp(dest.stat().st_mtime).strftime("%Y%m%d-%H%M%S")
        dest.replace(outdir / f"{args.name}__{stamp}.json")
    dest.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    with (outdir / "official_summary.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps({
            "time": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
            "name": args.name,
            "scores": scores,
            "median": report["final_score"],
            "components": report.get("components"),
        }, ensure_ascii=False) + "\n")
    print(f"[official:{args.name}] rounds={scores} median={report['final_score']} "
          f"elapsed={round(time.time() - started, 1)}s", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
