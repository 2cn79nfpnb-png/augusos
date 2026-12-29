#!/bin/sh
# Augus 区域模拟 · 真实出口测试汇总（标准库 + 本地 mock，非 root 可运行）
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
cd "$ROOT"
python3 "$HERE/test_egress.py"
python3 "$HERE/test_egress_advanced.py"
