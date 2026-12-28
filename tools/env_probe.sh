#!/usr/bin/env bash
# Thin wrapper around tools/env_probe.py: the probe itself is driven from Python so it
# behaves identically on Windows (where the repository path contains non-ASCII characters
# and MSYS path translation would break the docker compose arguments).
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
PY="${PYTHON:-}"
if [ -z "$PY" ]; then
  for candidate in python3 python py; do
    if command -v "$candidate" >/dev/null 2>&1; then PY="$candidate"; break; fi
  done
fi
if [ -z "$PY" ]; then echo "env_probe: no python interpreter found" >&2; exit 2; fi
exec "$PY" "$HERE/env_probe.py" "$@"
