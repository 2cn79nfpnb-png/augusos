#!/usr/bin/env bash
# Augus OS 构建链路（P1-1）测试入口
# 用法: bash tests/base/run_all.sh [-v]
#   AUGUS_INDEX_DIR   Ubuntu Packages.gz 索引目录（缺省 ../../ubuntu-idx）
#   AUGUS_STRICT_INDEX=1  索引缺失也视为失败（CI 用）
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
export AUGUS_INDEX_DIR="${AUGUS_INDEX_DIR:-$ROOT/../../../ubuntu-idx}"
exec python3 "$HERE/test_base.py" "$@"
