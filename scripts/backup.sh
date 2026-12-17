#!/usr/bin/env bash
# Dumps the database to backups/crm-YYYY-MM-DD_HHMM.dump and keeps the last
# KEEP_DAYS days. Run from the project folder. On failure every master gets a
# Telegram message.
set -euo pipefail

cd "$(dirname "$0")/.."
KEEP_DAYS="${KEEP_DAYS:-14}"
DIR="backups"
FILE="$DIR/crm-$(date +%Y-%m-%d_%H%M).dump"

# reads one value from .env without sourcing it (values may contain spaces)
env_value() { grep -E "^$1=" .env | tail -1 | cut -d= -f2- || true; }

notify_failure() {
    local token ids
    token="$(env_value BOT_TOKEN)"
    ids="$(env_value ADMIN_IDS),$(env_value ADMIN_ID)"
    for id in ${ids//,/ }; do
        curl -fsS -o /dev/null "https://api.telegram.org/bot${token}/sendMessage" \
            --data-urlencode "chat_id=${id}" \
            --data-urlencode "text=crm-bot backup failed on $(hostname), see: journalctl -u crm-backup" || true
    done
}
trap 'rm -f "$FILE.tmp"; notify_failure' ERR

umask 077
mkdir -p "$DIR"
docker compose exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --format=custom' > "$FILE.tmp"
# an empty or tiny file means pg_dump wrote nothing useful
[ "$(stat -c %s "$FILE.tmp")" -gt 1024 ]
mv "$FILE.tmp" "$FILE"

find "$DIR" -name 'crm-*.dump' -mtime +"$KEEP_DAYS" -delete
echo "saved $FILE ($(du -h "$FILE" | cut -f1))"
