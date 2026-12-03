#!/bin/sh
# Nightly database backup (both schemas: public and bot). Run from cron on the VM:
#   30 2 * * * /opt/inventory-app/deploy/backup.sh >> /var/log/inventory-backup.log 2>&1
# Keeps KEEP_DAYS days of dumps in BACKUP_DIR. Copy BACKUP_DIR off the VM as well
# (e.g. rclone or the provider's snapshot): a backup on the same disk is not enough.
set -eu
cd "$(dirname "$0")/.."
DIR="${BACKUP_DIR:-/var/backups/inventory}"
KEEP_DAYS="${KEEP_DAYS:-14}"
mkdir -p "$DIR"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
OUT="$DIR/inventory-$STAMP.dump"
# DC: the compose command (overridable for a test stack).
DC="${DC:-docker compose -f docker-compose.prod.yml --env-file deploy/.env}"
$DC exec -T db pg_dump -U postgres -d inventory --format=custom > "$OUT.partial"
mv "$OUT.partial" "$OUT"
find "$DIR" -name 'inventory-*.dump' -type f -mtime "+$KEEP_DAYS" -delete
echo "$(date -u +%FT%TZ) backup ok: $OUT ($(wc -c < "$OUT") bytes)"
