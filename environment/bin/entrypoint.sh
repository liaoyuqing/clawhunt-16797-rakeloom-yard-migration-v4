#!/usr/bin/env bash
set -uo pipefail
source /app/bin/env.sh
mkdir -p "$RAKELOOM_LOGS" "$RAKELOOM_RUN"
/app/bin/bootstrap.sh || echo "entrypoint: bootstrap failed"
/app/bin/services.sh start || echo "entrypoint: services start failed"
exec sleep infinity
