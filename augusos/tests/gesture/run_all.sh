#!/usr/bin/env bash
# Augus Gesture 手势鼠标测试入口
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
exec python3 "$HERE/test_gesture.py" "$@"
