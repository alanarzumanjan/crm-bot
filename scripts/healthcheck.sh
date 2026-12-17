#!/usr/bin/env bash
# Checks the bot container. Sends one message when it stops or keeps restarting,
# and one when it is back, so a long outage is not a message every 5 minutes.
# Run from the project folder; on the server a systemd timer runs it.
set -uo pipefail

cd "$(dirname "$0")/.."
. scripts/notify.sh
STATE=".health-state"

id="$(docker compose ps -aq bot 2>/dev/null | head -1)"
status="missing"
restarts=0
if [ -n "$id" ]; then
    status="$(docker inspect -f '{{.State.Status}}' "$id")"
    restarts="$(docker inspect -f '{{.RestartCount}}' "$id")"
fi

# previous run: "up|down <container id> <restart count>"
was=up; old_id=""; old_restarts=0
[ -f "$STATE" ] && read -r was old_id old_restarts < "$STATE"

now=up
[ "$status" = "running" ] || now=down

if [ "$now" = down ] && [ "$was" = up ]; then
    notify "crm-bot is down on $(hostname): container is ${status}. Check: docker compose logs --tail 50 bot"
elif [ "$now" = up ] && [ "$was" = down ]; then
    notify "crm-bot is running again on $(hostname)."
elif [ "$now" = up ] && [ "$id" = "$old_id" ] && [ "$restarts" -gt "$old_restarts" ]; then
    # it crashed and Docker brought it back between two checks
    notify "crm-bot restarted on its own on $(hostname) (${restarts} times since deploy). Check: docker compose logs --tail 50 bot"
fi

echo "$now $id $restarts" > "$STATE"
echo "bot $status, restarts $restarts"
