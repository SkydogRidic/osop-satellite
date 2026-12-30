#!/usr/bin/env bash
set -eu
cd "$(dirname "$0")"
if [ "$#" != 1 ]; then echo '用法   bash run.sh test|basic|weak|mobile|datacenter|satellite|all'; exit 2; fi
if [ "$1" = test ]; then
  exec python3 -B tests/run_transport_tests.py
fi
exec python3 -B -m lab.local "$1"
