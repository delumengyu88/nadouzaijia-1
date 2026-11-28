#!/bin/sh
# Daily Postgres backup: pg_dump (custom format) -> local file -> COS. Keeps 7 local copies.
# Run on the host from the deploy directory (systemd timer: nadou-backup.timer).
#   COMPOSE_FILE   compose file with services db and api (default compose.prod.yml)
#   BACKUP_DIR     local directory (default /var/backups/nadou). Same disk as the DB,
#                  so the COS copy is the real off-disk backup.
#   KEEP_LOCAL     local files to keep (default 7). COS retention: bucket lifecycle rule.
set -eu
COMPOSE_FILE="${COMPOSE_FILE:-compose.prod.yml}"
BACKUP_DIR="${BACKUP_DIR:-/var/backups/nadou}"
KEEP_LOCAL="${KEEP_LOCAL:-7}"
STAMP="$(date +%Y%m%d-%H%M%S)"
FILE="nadou-${STAMP}.dump"

mkdir -p "$BACKUP_DIR"
chmod 700 "$BACKUP_DIR"

# 1. Dump inside the db container (uses the container's POSTGRES_USER / POSTGRES_DB).
docker compose -f "$COMPOSE_FILE" exec -T db sh -c \
  'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc --no-owner' > "$BACKUP_DIR/$FILE.part"

# 2. Sanity check: the archive must list its table of contents.
docker compose -f "$COMPOSE_FILE" exec -T db pg_restore --list < "$BACKUP_DIR/$FILE.part" > /dev/null
mv "$BACKUP_DIR/$FILE.part" "$BACKUP_DIR/$FILE"
sha256sum "$BACKUP_DIR/$FILE" > "$BACKUP_DIR/$FILE.sha256"

# 3. Upload with the api image (NADOU_BACKUP_COS_* come from the api env file).
docker compose -f "$COMPOSE_FILE" run --rm --no-deps -T \
  -v "$BACKUP_DIR:/backup:ro" --entrypoint python api -m nadou backup-upload "/backup/$FILE"
docker compose -f "$COMPOSE_FILE" run --rm --no-deps -T \
  -v "$BACKUP_DIR:/backup:ro" --entrypoint python api -m nadou backup-upload "/backup/$FILE.sha256"

# 4. Local retention.
ls -1t "$BACKUP_DIR"/nadou-*.dump 2>/dev/null | tail -n +"$((KEEP_LOCAL + 1))" | while read -r old; do
  rm -f "$old" "$old.sha256"
done
echo "backup ok: $FILE"
