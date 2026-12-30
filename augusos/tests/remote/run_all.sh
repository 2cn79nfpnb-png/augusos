#!/usr/bin/env bash
# Augus RemoteDesk 深度整合测试入口
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
exec python3 "$HERE/test_remote.py" "$@"
