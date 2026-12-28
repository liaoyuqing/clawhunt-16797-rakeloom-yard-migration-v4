#!/usr/bin/env bash
set -euo pipefail
cd /app/rakeloom
git apply --whitespace=nowarn /solution/reference.patch
bash /app/bin/services.sh restart
echo "solve: reference applied and services restarted"
