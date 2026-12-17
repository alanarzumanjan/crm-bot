# Sourced by the other scripts. notify "text" sends a Telegram message to
# ALERT_CHAT_ID from .env, or to every master when it is empty.

# reads one value from .env without sourcing it (values may contain spaces)
env_value() { grep -E "^$1=" .env | tail -1 | cut -d= -f2- || true; }

notify() {
    local token ids chat
    token="$(env_value BOT_TOKEN)"
    ids="$(env_value ALERT_CHAT_ID)"
    [ -n "$ids" ] || ids="$(env_value ADMIN_IDS),$(env_value ADMIN_ID)"
    for chat in ${ids//,/ }; do
        curl -fsS -o /dev/null "https://api.telegram.org/bot${token}/sendMessage" \
            --data-urlencode "chat_id=${chat}" --data-urlencode "text=$1" || true
    done
}
