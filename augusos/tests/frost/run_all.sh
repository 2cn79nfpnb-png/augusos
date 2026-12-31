#!/usr/bin/env bash
# Augus Frost · CRIU/cgroup/SIGSTOP 后端 + Wayland 降级测试入口（标准库 + GTK stub，非 root 可运行）。
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
python3 "$HERE/test_frost.py" "$@"
echo "ALL FROST TESTS PASSED"
