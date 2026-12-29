#!/usr/bin/env sh
# Apply database migrations, then run the given command.
# Set MINDWEAVE_RUN_MIGRATIONS=false to skip (e.g. when a release job migrates).
set -eu

if [ "${MINDWEAVE_RUN_MIGRATIONS:-true}" = "true" ]; then
  alembic -c /app/alembic.ini upgrade head
fi

exec "$@"
