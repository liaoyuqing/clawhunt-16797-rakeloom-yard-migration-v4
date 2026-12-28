#!/usr/bin/env bash
set -uo pipefail
source /app/bin/env.sh
mkdir -p "$RAKELOOM_LOGS" "$RAKELOOM_RUN"

wait_pg() {
  for i in $(seq 1 120); do
    if pg_isready -h "$PGHOST" -p "$PGPORT" -U "$PGUSER" -d "$PGDATABASE" >/dev/null 2>&1; then return 0; fi
    sleep 0.5
  done
  return 1
}

wait_mysql() {
  for i in $(seq 1 120); do
    if MYSQL_PWD="$MYSQL_PASSWORD" mysql -h "$MYSQL_HOST" -P "$MYSQL_PORT" -u "$MYSQL_USER" -D "$MYSQL_DATABASE" -N -B -e "SELECT COUNT(*) FROM legacy_ledger" >/dev/null 2>&1; then return 0; fi
    sleep 0.5
  done
  return 1
}

wait_pg || { echo "bootstrap: postgres not ready"; exit 1; }
wait_mysql || { echo "bootstrap: mysql not ready"; exit 1; }

schema=$(psql -h "$PGHOST" -p "$PGPORT" -U "$PGUSER" -d "$PGDATABASE" -tAc "SELECT to_regclass('public.arrivals')" 2>/dev/null || true)
if [ "$schema" != "arrivals" ]; then
  for f in "$RAKELOOM_SRC"/migrations/*.sql; do
    psql -h "$PGHOST" -p "$PGPORT" -U "$PGUSER" -d "$PGDATABASE" -v ON_ERROR_STOP=1 -q -f "$f" || { echo "bootstrap: migration failed: $f"; exit 1; }
  done
  psql -h "$PGHOST" -p "$PGPORT" -U "$PGUSER" -d "$PGDATABASE" -v ON_ERROR_STOP=1 -q -f "$RAKELOOM_FIXTURES/seed_pg.sql" || { echo "bootstrap: seed failed"; exit 1; }
fi
echo "bootstrap: ready"
