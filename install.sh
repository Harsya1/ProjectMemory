#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PY=""
for candidate in python3 python; do
  if bin="$(command -v "$candidate" 2>/dev/null)" && "$bin" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)' >/dev/null 2>&1; then
    PY="$bin"
    break
  fi
done

if [[ -z "$PY" ]]; then
  echo "ERROR: Python 3.10+ is required (install Python 3 or use 'npx skills add Harsya1/ProjectMemory')." >&2
  exit 1
fi

exec "$PY" "$REPO_DIR/install.py" "$@"
