#!/usr/bin/env bash
# Dumps the database to backups/crm-YYYY-MM-DD_HHMM.dump and keeps the last
# KEEP_DAYS days. Run from the project folder. On failure a Telegram message
# goes to ALERT_CHAT_ID (or every master).
set -euo pipefail

cd "$(dirname "$0")/.."
KEEP_DAYS="${KEEP_DAYS:-14}"
DIR="backups"
FILE="$DIR/crm-$(date +%Y-%m-%d_%H%M).dump"

. scripts/notify.sh
notify_failure() { notify "crm-bot backup failed on $(hostname), see: journalctl -u crm-backup"; }
trap 'rm -f "$FILE.tmp"; notify_failure' ERR

umask 077
mkdir -p "$DIR"
docker compose exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --format=custom' > "$FILE.tmp"
# an empty or tiny file means pg_dump wrote nothing useful
[ "$(stat -c %s "$FILE.tmp")" -gt 1024 ]
mv "$FILE.tmp" "$FILE"

find "$DIR" -name 'crm-*.dump' -mtime +"$KEEP_DAYS" -delete
echo "saved $FILE ($(du -h "$FILE" | cut -f1))"
