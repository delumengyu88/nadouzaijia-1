#!/bin/sh
# Restore a backup into a NEW database, check it, then (manually) switch over.
#   sh restore_db.sh /var/backups/nadou/nadou-YYYYmmdd-HHMMSS.dump [target_db]
# Never restores over the live database. See 部署与迁移说明 第 6 节.
set -eu
DUMP="$1"
TARGET="${2:-nadou_restore}"
COMPOSE_FILE="${COMPOSE_FILE:-compose.prod.yml}"
[ -f "$DUMP" ] || { echo "no such file: $DUMP"; exit 1; }
if [ -f "$DUMP.sha256" ]; then sha256sum -c "$DUMP.sha256"; fi
docker compose -f "$COMPOSE_FILE" exec -T db sh -c "createdb -U \"\$POSTGRES_USER\" $TARGET"
docker compose -f "$COMPOSE_FILE" exec -T db sh -c \
  "pg_restore -U \"\$POSTGRES_USER\" -d $TARGET --no-owner --exit-on-error" < "$DUMP"
docker compose -f "$COMPOSE_FILE" exec -T db sh -c \
  "psql -U \"\$POSTGRES_USER\" -d $TARGET -c 'select version_num from alembic_version' \
   -c 'select count(*) as users from users' -c 'select count(*) as orders from orders'"
echo "restored into $TARGET. Switch DATABASE_URL to it only after checking the counts."
