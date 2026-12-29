#!/usr/bin/env bash
# Manage the local MindWeave PostgreSQL for development.
#
# Uses the self-contained PostgreSQL 16 + pgvector binaries bundled with the
# `pgserver` dev dependency: no Docker VM and no system install, which keeps
# RAM use low on an 8 GB Mac. CI and cloud deployments use the postgres
# service from deployment/compose.yaml instead.
#
# Data lives in var/pgdata (git-ignored). Logs: var/postgres.log
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VENV="${MINDWEAVE_VENV:-$ROOT/.venv}"
PY="$VENV/bin/python"
PGDATA="${MINDWEAVE_PGDATA:-$ROOT/var/pgdata}"
PGPORT="${MINDWEAVE_PGPORT:-5432}"
RUN_DIR="$ROOT/var/run"
LOG_FILE="$ROOT/var/postgres.log"

APP_ROLE="${MINDWEAVE_DB_ROLE:-mindweave}"
APP_PASSWORD="${MINDWEAVE_DB_PASSWORD:-mindweave}"
APP_DB="${MINDWEAVE_DB_NAME:-mindweave}"
TEST_DB="${MINDWEAVE_TEST_DB_NAME:-mindweave_test}"

if [[ -n "${MINDWEAVE_PGBIN:-}" ]]; then
  PG_BIN="$MINDWEAVE_PGBIN"
else
  PG_BIN="$("$PY" -c 'import pathlib, pgserver; print(pathlib.Path(pgserver.__file__).parent / "pginstall" / "bin")' 2>/dev/null || true)"
fi

if [[ -z "$PG_BIN" || ! -x "$PG_BIN/postgres" ]]; then
  echo "PostgreSQL binaries not found. Run: .venv/bin/pip install -e '.[dev]'" >&2
  exit 1
fi

usage() {
  cat <<'EOF'
Usage: scripts/db.sh <command>

  start     Initialise the cluster if needed, start PostgreSQL and ensure roles/databases
  stop      Stop PostgreSQL
  status    Show whether PostgreSQL is running
  psql [db] Open a psql shell as the application role (default: mindweave)
  init      Initialise the cluster directory only
  reset     Stop, delete var/pgdata and recreate a clean cluster
  logs      Tail var/postgres.log
EOF
}

is_running() {
  [[ -f "$PGDATA/PG_VERSION" ]] && "$PG_BIN/pg_ctl" -D "$PGDATA" status >/dev/null 2>&1
}

init_cluster() {
  if [[ -f "$PGDATA/PG_VERSION" ]]; then
    return 0
  fi
  echo "==> Initialising PostgreSQL cluster in $PGDATA"
  mkdir -p "$PGDATA" "$RUN_DIR"
  "$PG_BIN/initdb" \
    -D "$PGDATA" \
    -U postgres \
    --auth-local=trust \
    --auth-host=scram-sha-256 \
    --encoding=UTF8 \
    --locale=en_US.UTF-8 \
    >/dev/null
}

psql_admin() {
  "$PG_BIN/psql" -h "$RUN_DIR" -p "$PGPORT" -U postgres -d postgres -v ON_ERROR_STOP=1 -qAt "$@"
}

ensure_databases() {
  if ! psql_admin -c "SELECT 1 FROM pg_roles WHERE rolname='$APP_ROLE'" | grep -q 1; then
    echo "==> Creating role $APP_ROLE"
    psql_admin -c "CREATE ROLE $APP_ROLE LOGIN PASSWORD '$APP_PASSWORD' CREATEDB"
  fi
  for db in "$APP_DB" "$TEST_DB"; do
    if ! psql_admin -c "SELECT 1 FROM pg_database WHERE datname='$db'" | grep -q 1; then
      echo "==> Creating database $db"
      "$PG_BIN/createdb" -h "$RUN_DIR" -p "$PGPORT" -U postgres -O "$APP_ROLE" "$db"
    fi
  done
  # pgvector is needed from Phase 6 (retrieval). Enabling it is idempotent and cheap.
  for db in "$APP_DB" "$TEST_DB"; do
    "$PG_BIN/psql" -h "$RUN_DIR" -p "$PGPORT" -U postgres -d "$db" -v ON_ERROR_STOP=1 -qAt \
      -c "CREATE EXTENSION IF NOT EXISTS vector" >/dev/null
  done
}

start_server() {
  mkdir -p "$RUN_DIR"
  init_cluster
  if is_running; then
    echo "PostgreSQL already running on 127.0.0.1:$PGPORT"
    ensure_databases
    return 0
  fi
  if "$PG_BIN/pg_isready" -h 127.0.0.1 -p "$PGPORT" >/dev/null 2>&1; then
    echo "Port $PGPORT is already in use by another PostgreSQL server. Set MINDWEAVE_PGPORT." >&2
    exit 1
  fi
  echo "==> Starting PostgreSQL on 127.0.0.1:$PGPORT (data: $PGDATA)"
  if ! "$PG_BIN/pg_ctl" -D "$PGDATA" -l "$LOG_FILE" \
      -o "-p $PGPORT -k $RUN_DIR -c listen_addresses=127.0.0.1" -w start >/dev/null; then
    echo "PostgreSQL failed to start. Last log lines:" >&2
    tail -n 20 "$LOG_FILE" >&2 || true
    exit 1
  fi
  ensure_databases
  echo "PostgreSQL is ready. URL: postgresql+psycopg://$APP_ROLE:$APP_PASSWORD@localhost:$PGPORT/$APP_DB"
}

stop_server() {
  if is_running; then
    echo "==> Stopping PostgreSQL"
    "$PG_BIN/pg_ctl" -D "$PGDATA" -m fast -w stop >/dev/null
    echo "PostgreSQL stopped"
  else
    echo "PostgreSQL is not running"
  fi
}

status_server() {
  if is_running; then
    echo "PostgreSQL is running on 127.0.0.1:$PGPORT (data: $PGDATA)"
  else
    echo "PostgreSQL is not running"
    return 1
  fi
}

command="${1:-}"
case "$command" in
  start)  start_server ;;
  stop)   stop_server ;;
  status) status_server ;;
  init)   init_cluster ;;
  reset)
    stop_server
    rm -rf "$PGDATA"
    mkdir -p "$RUN_DIR"
    start_server
    ;;
  psql)
    shift || true
    exec "$PG_BIN/psql" -h "$RUN_DIR" -p "$PGPORT" -U "$APP_ROLE" -d "${1:-$APP_DB}"
    ;;
  logs)
    tail -n 50 -f "$LOG_FILE"
    ;;
  *)
    usage
    exit 1
    ;;
esac
