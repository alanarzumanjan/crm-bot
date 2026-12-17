#!/usr/bin/env bash
# Restores a dump made by backup.sh. Stops the bot, replaces the database
# contents, starts the bot again. Usage: scripts/restore.sh backups/crm-....dump
set -euo pipefail

cd "$(dirname "$0")/.."
FILE="${1:?usage: scripts/restore.sh backups/crm-YYYY-MM-DD_HHMM.dump}"
[ -f "$FILE" ] || { echo "no such file: $FILE"; exit 1; }

read -r -p "This replaces all current data with $FILE. Type yes to continue: " answer
[ "$answer" = "yes" ] || { echo "canceled"; exit 1; }

docker compose stop bot
docker compose exec -T db sh -c 'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists --no-owner' < "$FILE"
docker compose start bot
echo "restored from $FILE"
