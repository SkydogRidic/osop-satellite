#!/usr/bin/env bash
set -u
cd "$(dirname "$0")/.."
for name in "$@"; do
  python3 scripts/run_official.py "$name" || true
done
