#!/usr/bin/env bash
# Add-on entrypoint. Reads HA add-on options, then starts the Living Room
# remote server. Secrets are never printed.
set -eu

CONFIG_FILE=/data/options.json

if [[ ! -f "$CONFIG_FILE" ]]; then
  echo "FATAL: $CONFIG_FILE not found — HA didn't pass add-on options."
  exit 1
fi

opt() {
  jq -r --arg key "$1" '.[$key] // ""' "$CONFIG_FILE"
}

REMOTE_HOST=$(opt remote_host)
REMOTE_MAC=$(opt remote_mac)
DOCKS=$(jq -c '
  if (.docks | type) == "array" and (.docks | length) > 0 then
    [.docks[] | select(type == "string" and length > 0)]
  else
    [ (.sub_dock_host // ""), (.tv_dock_host // "") | select(length > 0) ]
  end
' "$CONFIG_FILE")
LISTEN_PORT=$(jq -r '.listen_port // 8793' "$CONFIG_FILE")
LOG_LEVEL=$(jq -r '.log_level // "INFO"' "$CONFIG_FILE")
LIVING_ROOM_SELECT=$(opt living_room_select)
LG_PLAYER=$(opt lg_player)
DENON_PLAYER=$(opt denon_player)
SKY_PLAYER=$(opt sky_player)
APPLETV_PLAYER=$(opt appletv_player)
APPLETV_REMOTE=$(opt appletv_remote)
PS5_SWITCH=$(opt ps5_switch)
BLURAY_PLAYER=$(opt bluray_player)
LG_SCREEN_ON=$(opt lg_screen_on)
LG_SCREEN_OFF=$(opt lg_screen_off)
LG_UC_PLAYER=$(opt lg_uc_player)
UB820_REMOTE=$(opt ub820_remote)
PANASONIC3_REMOTE=$(opt panasonic3_remote)
PANASONIC3_CODESET=$(opt panasonic3_codeset)
LIGHTS=$(opt lights)
FIRETV_HOST=$(opt firetv_host)
UC_FIRETV_PORT=$(jq -r ".uc_firetv_port // 9095" "$CONFIG_FILE")
PUSH_MODE=$(jq -r ".push_mode // "direct"" "$CONFIG_FILE")
PUSH_RELAY_URL=$(opt push_relay_url)

if [[ -z "$REMOTE_HOST" ]]; then
  echo "INFO: remote_host is blank — starting in standalone mode (no Remote 3)."
fi

export REMOTE_HOST DOCKS REMOTE_MAC LISTEN_PORT LOG_LEVEL
export LIVING_ROOM_SELECT LG_PLAYER DENON_PLAYER SKY_PLAYER APPLETV_PLAYER APPLETV_REMOTE
export PS5_SWITCH BLURAY_PLAYER LG_SCREEN_ON LG_SCREEN_OFF LG_UC_PLAYER
export UB820_REMOTE PANASONIC3_REMOTE PANASONIC3_CODESET LIGHTS FIRETV_HOST UC_FIRETV_PORT PUSH_MODE PUSH_RELAY_URL
export DATA_DIR=/data
export HA_URL="${HA_URL:-http://supervisor/core}"

echo "==> Starting Living Room Remote server on port ${LISTEN_PORT}."
echo "==> Home Assistant is the primary server. A second home server on port 8793 can stay as the backup."
exec python /app/server.py
