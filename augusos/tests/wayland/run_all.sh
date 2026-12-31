#!/usr/bin/env bash
# Augus OS Wayland 兼容层（P1-2）测试入口
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
exec python3 "$HERE/test_wayland.py" "$@"
