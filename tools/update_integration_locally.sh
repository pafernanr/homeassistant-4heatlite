#!/usr/bin/env bash
# Deploy the integration to the HA host from tools/config.ini without a GitHub release. Run from the project root.
set -euo pipefail

source "$(dirname "${BASH_SOURCE[0]}")/config.sh"
SSH_HOST="$(cfg ha ssh_host)"
HA_URL="$(cfg ha url)"
TOKEN="$(cfg ha token)"

ssh "$SSH_HOST" "apk add rsync"
rsync -av --delete --exclude='__pycache__' custom_components/4heatlite/ "$SSH_HOST:/homeassistant/custom_components/4heatlite/"

read -r -p "Restart Home Assistant now? [y/N] " ANSWER
[[ "$ANSWER" =~ ^[Yy]$ ]] || { echo "Restart skipped."; exit 0; }
curl -sS -X POST -H "Authorization: Bearer ${TOKEN}" -H "Content-Type: application/json" "${HA_URL}/api/services/homeassistant/restart" || rc=$?
# HA closes the connection while restarting, so curl exits 52 (empty reply) on success.
[[ "${rc:-0}" == "0" || "${rc:-0}" == "52" ]] || exit "$rc"
echo "Restart requested."
