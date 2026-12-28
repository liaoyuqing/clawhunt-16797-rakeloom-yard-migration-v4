#!/usr/bin/env bash
set -uo pipefail
source /app/bin/env.sh
mkdir -p "$RAKELOOM_LOGS" "$RAKELOOM_RUN"
BASE="http://${RAKELOOM_SELF_HOST}"

build() {
  ( cd "$RAKELOOM_SRC" && cargo build --offline --quiet ) || { echo "BUILD_FAILED"; return 1; }
}

stop_all() {
  for n in arrivald yardd cutoverd legacy; do
    if [ -f "$RAKELOOM_RUN/$n.pid" ]; then
      pid=$(cat "$RAKELOOM_RUN/$n.pid" 2>/dev/null || true)
      if [ -n "${pid:-}" ] && kill -0 "$pid" 2>/dev/null; then kill "$pid" 2>/dev/null || true; fi
      rm -f "$RAKELOOM_RUN/$n.pid"
    fi
  done
  sleep 0.4
  pkill -f "$RAKELOOM_SRC/target/debug/arrivald" 2>/dev/null || true
  pkill -f "$RAKELOOM_SRC/target/debug/yardd" 2>/dev/null || true
  pkill -f "$RAKELOOM_SRC/target/debug/cutoverd" 2>/dev/null || true
  pkill -f "yard-monolith.jar" 2>/dev/null || true
  sleep 0.4
}

wait_http() {
  local url="$1"
  for i in $(seq 1 150); do
    if curl -fsS --max-time 1 "$url" >/dev/null 2>&1; then return 0; fi
    sleep 0.4
  done
  return 1
}

start() {
  build || return 1
  stop_all
  nohup java -Xms64m -Xmx192m -jar /app/legacy/yard-monolith.jar > "$RAKELOOM_LOGS/legacy.log" 2>&1 &
  echo $! > "$RAKELOOM_RUN/legacy.pid"
  for n in arrivald yardd cutoverd; do
    nohup "$RAKELOOM_SRC/target/debug/$n" > "$RAKELOOM_LOGS/$n.log" 2>&1 &
    echo $! > "$RAKELOOM_RUN/$n.pid"
  done
  local failed=0
  wait_http "$BASE:8080/health" || { echo "start: legacy not healthy"; failed=1; }
  wait_http "$BASE:8081/healthz" || { echo "start: arrivald not healthy"; failed=1; }
  wait_http "$BASE:8082/healthz" || { echo "start: yardd not healthy"; failed=1; }
  wait_http "$BASE:8083/healthz" || { echo "start: cutoverd not healthy"; failed=1; }
  if [ "$failed" = "0" ]; then echo "services: all healthy"; else echo "services: start incomplete"; fi
  return $failed
}

status() {
  local failed=0
  for pair in "legacy:8080/health" "arrivald:8081/healthz" "yardd:8082/healthz" "cutoverd:8083/healthz"; do
    local name="${pair%%:*}"
    local path="${pair#*:}"
    if curl -fsS --max-time 2 "$BASE:$path" >/dev/null 2>&1; then echo "$name OK"; else echo "$name DOWN"; failed=1; fi
  done
  return $failed
}

case "${1:-status}" in
  build) build ;;
  start) start ;;
  stop) stop_all; echo "services: stopped" ;;
  restart) stop_all; start ;;
  status) status ;;
  *) echo "usage: services.sh build|start|stop|restart|status"; exit 2 ;;
esac
