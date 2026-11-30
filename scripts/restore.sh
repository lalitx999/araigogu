#!/usr/bin/env bash
# Restore a backup made by scripts/backup.sh into the running production stack. Run on the SERVER.
#   scripts/restore.sh backups/araigogu-<stamp>.sql.gz [backups/media-<stamp>.tar.gz]
# The database is REPLACED (tables in the dump are dropped and recreated); media files from the
# archive are written over existing ones. Stops the web container meanwhile so nobody writes mid-restore.
set -euo pipefail
cd "$(dirname "$0")/.."
db_dump="${1:?usage: scripts/restore.sh <db.sql.gz> [media.tar.gz]}"
media_tar="${2:-}"
# COMPOSE_FILE / COMPOSE_PROJECT_NAME / ENV_FILE can be overridden (used to rehearse on a test stack)
export COMPOSE_FILE="${COMPOSE_FILE:-docker-compose.prod.yml}"
COMPOSE=(docker compose --env-file "${ENV_FILE:-.env.prod}")

gzip -t "$db_dump"
[ -z "$media_tar" ] || gzip -t "$media_tar"
echo "This REPLACES the production database with $db_dump${media_tar:+ and restores media from $media_tar}."
read -r -p "Type 'restore' to continue: " answer
[ "$answer" = "restore" ] || { echo "aborted"; exit 1; }

"${COMPOSE[@]}" stop web
trap '"${COMPOSE[@]}" start web' EXIT
gzip -dc "$db_dump" | "${COMPOSE[@]}" exec -T db sh -c 'mysql -uroot -p"$MYSQL_ROOT_PASSWORD" "$MYSQL_DATABASE"'
if [ -n "$media_tar" ]; then
  # web is stopped, so unpack through a throw-away container that mounts the same volume
  "${COMPOSE[@]}" run --rm --no-deps -T --entrypoint tar web -C /app -xzf - < "$media_tar"
fi
echo "restored; starting web"
