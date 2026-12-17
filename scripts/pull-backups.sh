#!/usr/bin/env bash
# Copies the server's backups to this computer, so a lost server does not
# mean lost data. Run on your own machine: scripts/pull-backups.sh [ssh-host] [target]
set -euo pipefail

HOST="${1:-ovh}"
TARGET="${2:-$HOME/backups/crm-bot}"
mkdir -p "$TARGET"
chmod 700 "$TARGET"
rsync -a --chmod=F600 "$HOST:crm-bot/backups/" "$TARGET/"
ls -lt "$TARGET" | head -5
