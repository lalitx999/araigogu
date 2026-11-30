#!/usr/bin/env bash
# Daily backup on the SERVER (cron): MySQL dump + uploaded media. Keeps the last 14 of each.
#   scripts/backup.sh
#   crontab:  30 3 * * *  cd /path/to/araigogu && scripts/backup.sh >> backups/backup.log 2>&1
# Optional off-site copy: set BACKUP_REMOTE to an rclone remote (e.g. "b2:araigogu-backups") and install rclone.
# Restore: scripts/restore.sh backups/araigogu-<stamp>.sql.gz backups/media-<stamp>.tar.gz
set -euo pipefail
cd "$(dirname "$0")/.."
KEEP=14
# COMPOSE_FILE / COMPOSE_PROJECT_NAME / ENV_FILE can be overridden (used to rehearse on a test stack)
export COMPOSE_FILE="${COMPOSE_FILE:-docker-compose.prod.yml}"
COMPOSE=(docker compose --env-file "${ENV_FILE:-.env.prod}")
stamp="$(date +%Y%m%d-%H%M%S)"
db_out="backups/araigogu-$stamp.sql.gz"
media_out="backups/media-$stamp.tar.gz"
mkdir -p backups
# never leave a half-written file behind: it would look like a good backup and push a real one out of rotation
trap 'rm -f "$db_out.part" "$media_out.part"' EXIT

"${COMPOSE[@]}" exec -T db sh -c \
  'mysqldump -uroot -p"$MYSQL_ROOT_PASSWORD" --single-transaction --routines --triggers "$MYSQL_DATABASE"' \
  | gzip > "$db_out.part"
gzip -t "$db_out.part"
gzip -dc "$db_out.part" | tail -n 1 | grep -q "Dump completed" || { echo "mysqldump output is incomplete" >&2; exit 1; }
mv "$db_out.part" "$db_out"

"${COMPOSE[@]}" exec -T web tar -C /app -czf - media > "$media_out.part"
gzip -t "$media_out.part"
mv "$media_out.part" "$media_out"

for pattern in "araigogu-*.sql.gz" "media-*.tar.gz"; do
  find backups -maxdepth 1 -name "$pattern" -type f | sort -r | tail -n +$((KEEP + 1)) | xargs -r rm --
done

if [ -n "${BACKUP_REMOTE:-}" ]; then
  rclone copy "$db_out" "$BACKUP_REMOTE/" && rclone copy "$media_out" "$BACKUP_REMOTE/"
fi
echo "wrote $db_out ($(du -h "$db_out" | cut -f1)) and $media_out ($(du -h "$media_out" | cut -f1))"
