#!/usr/bin/env bash
set -u
cd "$(dirname "$0")/.."
for spec in "$@"; do
  name="${spec%%:*}"
  runs=1
  if [[ "$spec" == *:* ]]; then runs="${spec##*:}"; fi
  python3 scripts/run_experiment.py "$name" --runs "$runs" || true
done
