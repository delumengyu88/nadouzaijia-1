#!/bin/sh
set -eu
attempt=0
until alembic upgrade head; do
  attempt=$((attempt + 1))
  if [ "$attempt" -ge 20 ]; then
    echo "alembic upgrade failed" >&2
    exit 1
  fi
  sleep 1
done
if [ "${NADOU_ALLOW_DEV_SEED:-0}" = "1" ]; then
  python -m nadou seed-demo
fi
# Acceptance fixtures. The command itself refuses when the switch is off or the env is production.
if [ "${NADOU_ACCEPTANCE:-0}" = "1" ]; then
  python -m nadou seed-acceptance
fi
# NADOU_WEB_CONCURRENCY: uvicorn worker processes (default 2). Migrations ran once above.
exec uvicorn nadou.main:app --host 0.0.0.0 --port 8000 \
  --workers "${NADOU_WEB_CONCURRENCY:-2}"
