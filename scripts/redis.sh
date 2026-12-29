#!/usr/bin/env bash
# Manage the local MindWeave Redis for development.
#
# Uses the redis-server binary built from source into .tools/redis/bin
# (see README, "Local backing services"). No system install, no Docker VM.
# State lives in var/redis (git-ignored).
#
# Redis is optional through Phase 7: only the health check touches it today.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
REDIS_PORT="${MINDWEAVE_REDIS_PORT:-6379}"
STATE_DIR="${MINDWEAVE_REDIS_DIR:-$ROOT/var/redis}"
REDIS_BIN="${MINDWEAVE_REDIS_BIN:-$ROOT/.tools/redis/bin/redis-server}"
CLI_BIN="$(dirname "$REDIS_BIN")/redis-cli"
PID_FILE="$STATE_DIR/redis.pid"
LOG_FILE="$STATE_DIR/redis.log"
DATA_DIR="$STATE_DIR/data"

if [[ ! -x "$REDIS_BIN" ]]; then
  echo "redis-server not found at $REDIS_BIN." >&2
  echo "Build it once with: scripts/build-redis.sh" >&2
  exit 1
fi

is_running() {
  [[ -f "$PID_FILE" ]] && kill -0 "$(cat "$PID_FILE")" 2>/dev/null
}

usage() {
  cat <<'EOF'
Usage: scripts/redis.sh <command>

  start     Start Redis on 127.0.0.1:6379 (daemonised, data in var/redis)
  stop      Stop Redis
  status    Show whether Redis is running and respond to PING
  cli       Open redis-cli against the local server
  logs      Tail var/redis/redis.log
EOF
}

start_server() {
  if is_running; then
    echo "Redis already running on 127.0.0.1:$REDIS_PORT"
    return 0
  fi
  mkdir -p "$DATA_DIR"
  echo "==> Starting Redis on 127.0.0.1:$REDIS_PORT (data: $DATA_DIR)"
  "$REDIS_BIN" \
    --daemonize yes \
    --bind 127.0.0.1 \
    --port "$REDIS_PORT" \
    --dir "$DATA_DIR" \
    --pidfile "$PID_FILE" \
    --logfile "$LOG_FILE" \
    --save "" \
    --appendonly no \
    --maxmemory 128mb \
    --maxmemory-policy allkeys-lru
  for _ in 1 2 3 4 5 6 7 8 9 10; do
    if "$CLI_BIN" -h 127.0.0.1 -p "$REDIS_PORT" ping >/dev/null 2>&1; then
      echo "Redis is ready. URL: redis://localhost:$REDIS_PORT/0"
      return 0
    fi
    sleep 0.2
  done
  echo "Redis failed to start. Last log lines:" >&2
  tail -n 20 "$LOG_FILE" >&2 || true
  exit 1
}

stop_server() {
  if is_running; then
    echo "==> Stopping Redis"
    "$CLI_BIN" -h 127.0.0.1 -p "$REDIS_PORT" shutdown nosave >/dev/null 2>&1 || kill "$(cat "$PID_FILE")" 2>/dev/null || true
    rm -f "$PID_FILE"
    echo "Redis stopped"
  else
    echo "Redis is not running"
    rm -f "$PID_FILE"
  fi
}

status_server() {
  if is_running && [[ "$("$CLI_BIN" -h 127.0.0.1 -p "$REDIS_PORT" ping 2>/dev/null || true)" == "PONG" ]]; then
    echo "Redis is running on 127.0.0.1:$REDIS_PORT (pid $(cat "$PID_FILE"))"
  else
    echo "Redis is not running"
    return 1
  fi
}

case "${1:-}" in
  start)  start_server ;;
  stop)   stop_server ;;
  status) status_server ;;
  cli)    exec "$CLI_BIN" -h 127.0.0.1 -p "$REDIS_PORT" ;;
  logs)   tail -n 50 -f "$LOG_FILE" ;;
  *)
    usage
    exit 1
    ;;
esac
