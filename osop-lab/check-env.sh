#!/usr/bin/env bash
set -eu
for cmd in python3 g++ make prlimit bwrap; do
  command -v "$cmd" || { echo "缺少 $cmd，请按 README.md 安装依赖"; exit 1; }
done
python3 -c 'import sys; assert sys.version_info >= (3,10), "需要 Python 3.10 或更高版本"'
prlimit --nofile=128 -- bwrap --unshare-all --die-with-parent --ro-bind / / -- /usr/bin/true || {
  echo "当前系统不能创建隔离环境。请使用支持用户命名空间的 Ubuntu 22.04 或 WSL 2，也可直接使用网页调试。"
  exit 1
}
echo "环境检查通过"
