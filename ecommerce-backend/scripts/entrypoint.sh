#!/bin/sh
# Container entrypoint: migrate, seed (optional), then hand PID 1 to uvicorn for clean SIGTERM handling.
set -eu

echo "entrypoint: applying database migrations"
alembic upgrade head

if [ "${SEED_ON_STARTUP:-true}" = "true" ]; then
  echo "entrypoint: seeding product catalogue"
  python -m scripts.seed_products
fi

echo "entrypoint: starting API"
exec uvicorn app.main:app \
  --host 0.0.0.0 \
  --port "${APP_PORT:-8000}" \
  --no-access-log \
  --timeout-graceful-shutdown 20
