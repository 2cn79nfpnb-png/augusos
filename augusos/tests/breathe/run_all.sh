#!/usr/bin/env bash
# Run all Augus Breathe tests (isolated temp HOME + fake system commands + GTK stub).
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"
for t in test_engine.py test_gui.py test_ai.py test_integrations.py test_sandbox.py; do
  echo "=== $t ==="
  python3 "$HERE/$t"
done
echo "ALL BREATHE TESTS PASSED"
