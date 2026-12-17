#!/bin/bash
# Capture HTTP traffic on the router for 4HEAT troubleshooting.
# Runs tcpdump on the router via SSH and saves pcap locally.
# Hosts come from tools/config.ini.
#
# Usage: ./tools/tcpdump-capture.sh [stove|phone|both] [duration_seconds]
#
# Ctrl+C to stop early. Pcap saved to /tmp/.

set -euo pipefail

source "$(dirname "${BASH_SOURCE[0]}")/config.sh"
CAPTURE_DIR="/tmp"

ROUTER="$(cfg router host)"
STUFA_HOST="$(cfg stove host)"
PHONE_HOST="$(cfg phone host)"
TARGET="${1:-stove}"
DURATION="${2:-120}"

resolve_ip() {
    local ip
    ip=$(getent hosts "$1" | awk '{print $1}')
    if [[ -z "$ip" ]]; then
        echo "ERROR: Cannot resolve $1" >&2
        exit 1
    fi
    echo "$ip"
}

case "$TARGET" in
    stove)
        ip=$(resolve_ip "$STUFA_HOST")
        filter="host $ip"
        label="stove"
        ;;
    phone)
        ip=$(resolve_ip "$PHONE_HOST")
        filter="host $ip"
        label="phone"
        ;;
    both)
        ip_stove=$(resolve_ip "$STUFA_HOST")
        ip_phone=$(resolve_ip "$PHONE_HOST")
        filter="host $ip_stove or host $ip_phone"
        label="both"
        ;;
    *)
        echo "Usage: $0 [stove|phone|both] [duration_seconds]"
        exit 1
        ;;
esac

# Add port filter for HTTP (module->cloud) and HA proxy traffic
filter="($filter) and (port 80 or port 8123)"

timestamp=$(date +%Y%m%d_%H%M%S)
outfile="${CAPTURE_DIR}/${timestamp}_${label}.pcap"


echo "Target: $TARGET ($filter)"
echo "Duration: ${DURATION}s (Ctrl+C to stop early)"
echo "Output: $outfile"
echo ""

ssh "$ROUTER" "tcpdump -i any -s 0 -w - '$filter'" > "$outfile" &
SSH_PID=$!

cleanup() {
    kill "$SSH_PID" 2>/dev/null || true
    wait "$SSH_PID" 2>/dev/null || true
    local size
    size=$(stat --format=%s "$outfile" 2>/dev/null || echo "0")
    if [[ "$size" -gt 0 ]]; then
        echo ""
        echo "Saved: $outfile ($(du -h "$outfile" | cut -f1))"
    else
        rm -f "$outfile"
        echo ""
        echo "No packets captured."
    fi
}
trap cleanup EXIT

sleep "$DURATION"
