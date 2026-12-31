#!/usr/bin/env bash
# Augus Shift 插件机制测试入口（标准库 + GTK stub，隔离 HOME/状态目录）
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
exec python3 "$HERE/test_shift.py"
