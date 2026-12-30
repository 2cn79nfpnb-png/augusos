#!/usr/bin/env bash
# Augus AutoUpdate 测试入口
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
exec python3 "$HERE/test_autoupdate.py" "$@"
