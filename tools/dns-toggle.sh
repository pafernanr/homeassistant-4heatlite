#!/bin/bash
# Toggle the dnsmasq DNS override for the 4HEAT cloud host on the router.
# This override redirects the 4HEAT module's cloud traffic to the local HA proxy.
# Router and cloud host come from tools/config.ini.
#
# Usage: ./tools/dns-toggle.sh [on|off|status]

set -euo pipefail

source "$(dirname "${BASH_SOURCE[0]}")/config.sh"
ROUTER="$(cfg router host)"
CLOUD_HOST="$(cfg router cloud_host)"

router_ip=$(getent ahostsv4 "$ROUTER" | awk 'NR==1{print $1}')
if [[ -z "$router_ip" ]]; then
    echo "ERROR: Cannot resolve $ROUTER"
    exit 1
fi

DNS_ENTRY="/${CLOUD_HOST}/${router_ip}"

get_status() {
    local current
    current=$(ssh -4 "$ROUTER" "uci get dhcp.@dnsmasq[0].address 2>/dev/null; true") || { echo "ERROR: ssh to $ROUTER failed" >&2; exit 1; }
    if echo "$current" | grep -qF "$CLOUD_HOST"; then
        echo "on"
    else
        echo "off"
    fi
}

get_fw_state() {
    ssh -4 "$ROUTER" "uci show firewall" | awk -F"'" '
        /\.name=/ { sec = $0; sub(/\.name=.*/, "", sec); if ($2 == "4heat-proxy") target = sec }
        /\.enabled=/ { s = $0; sub(/\.enabled=.*/, "", s); if (s == target) dis = ($2 == "0") }
        END { if (target == "") print "missing"; else print (dis ? "off" : "on") }'
}

set_fw_rule() {
    local idx
    idx=$(ssh -4 "$ROUTER" "i=0; while uci -q get firewall.@redirect[\$i] >/dev/null; do [ \"\$(uci -q get firewall.@redirect[\$i].name)\" = '4heat-proxy' ] && { echo \$i; break; }; i=\$((i+1)); done")
    if [[ -z "$idx" ]]; then
        echo "ERROR: redirect 4heat-proxy not found on $ROUTER"
        exit 1
    fi
    ssh -4 "$ROUTER" "uci set firewall.@redirect[$idx].enabled='$1' && uci commit firewall && /etc/init.d/firewall reload"
}

case "${1:-status}" in
    status)
        state=$(get_status)
        echo "DNS override: $state"
        if [[ "$state" == "on" ]]; then
            echo "  $CLOUD_HOST -> $router_ip (traffic goes to HA proxy)"
        else
            echo "  $CLOUD_HOST -> Azure (traffic goes to cloud)"
        fi
        echo "Port forward 4heat-proxy: $(get_fw_state)"
        ;;
    on)
        if [[ "$(get_status)" == "on" && "$(get_fw_state)" == "on" ]]; then
            echo "DNS override and port forward already on"
            exit 0
        fi
        echo "Enabling DNS override: $CLOUD_HOST -> $router_ip"
        ssh -4 "$ROUTER" "uci add_list dhcp.@dnsmasq[0].address='${DNS_ENTRY}' && uci commit dhcp && /etc/init.d/dnsmasq restart"
        set_fw_rule 1
        if [[ "$(get_status)" != "on" || "$(get_fw_state)" != "on" ]]; then
            echo "ERROR: override or port forward not active after enable"
            exit 1
        fi
        echo "Done. Module traffic now goes to HA proxy."
        ;;
    off)
        if [[ "$(get_status)" == "off" && "$(get_fw_state)" == "off" ]]; then
            echo "DNS override and port forward already off"
            exit 0
        fi
        echo "Disabling DNS override: $CLOUD_HOST -> Azure"
        ssh -4 "$ROUTER" "uci del_list dhcp.@dnsmasq[0].address='${DNS_ENTRY}' && uci commit dhcp && /etc/init.d/dnsmasq restart"
        set_fw_rule 0
        if [[ "$(get_status)" != "off" || "$(get_fw_state)" != "off" ]]; then
            echo "ERROR: override or port forward still active after disable"
            exit 1
        fi
        echo "Done. Module traffic now goes to Azure cloud."
        ;;
    *)
        echo "Usage: $0 [on|off|status]"
        exit 1
        ;;
esac
