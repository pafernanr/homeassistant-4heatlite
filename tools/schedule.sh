#!/bin/bash
# Read, write, and test H24 schedule slots on the 4HEAT stove module.
# Communicates directly with the module via TCP. Host and port come from tools/config.ini.
#
# Usage:
#   ./tools/schedule.sh read [--raw]
#   ./tools/schedule.sh write <program_index> <json_file>
#   ./tools/schedule.sh disable [program_index]

set -euo pipefail

source "$(dirname "${BASH_SOURCE[0]}")/config.sh"
MODULE="$(cfg stove host)"
PORT="$(cfg stove port)"

tcp_send() {
    python3 -I -c "
import socket, json, sys

host, port, payload = sys.argv[1], int(sys.argv[2]), sys.argv[3]
s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
s.settimeout(5)
s.connect((host, port))
s.send(payload.encode())
raw = s.recv(8192).decode()
s.close()
print(raw)
" "$MODULE" "$PORT" "$1"
}

cmd_read() {
    local raw
    raw=$(tcp_send '["CCG","0"]')

    if [[ "${1:-}" == "--raw" ]]; then
        echo "$raw"
        return
    fi

    python3 -I -c "
import json, sys
resp = json.loads(sys.argv[1])
if resp[0] == 'CCS' or resp[0] == 'CCG':
    periods = {'0': 'off', '1': 'daily', '2': 'weekly', '3': 'weekend'}
    days = ['mon','tue','wed','thu','fri','sat','sun']
    print('protocol: ccs')
    print(f'period: {periods.get(str(resp[2]), resp[2])}')
    data = resp[3:]
    # 7 blocks of: day, then 3 x (start, end, check)
    pos = 0
    for block in range(7):
        if pos + 10 > len(data):
            break
        day_no = data[pos]
        triples = [data[pos + 1 + 3 * k: pos + 4 + 3 * k] for k in range(3)]
        pos += 10
        dn = int(day_no) if str(day_no).isdigit() else 0
        name = days[dn - 1] if 1 <= dn <= 7 else '?'
        print(f'day {day_no} ({name}):')
        for s, e, c in triples:
            print(f'  - {{start: \"{s}\", end: \"{e}\", enabled: {"true" if c == "1" else "false"}}}')
    sys.exit(0)
if resp[0] != 'H24':
    print(f'Protocol: {resp[0]} (unsupported)')
    print(json.dumps(resp, indent=2))
    sys.exit(0)

has_hash = str(resp[2]).startswith('#')
offset = 1 if has_hash else 0
prog_idx = resp[2 + offset]
eco = int(resp[3 + offset])
comfort = int(resp[4 + offset])
comfort2 = int(resp[5 + offset])
data = resp[6 + offset:]

band_map = {eco: 'eco', comfort: 'comfort', comfort2: 'comfort2'}
days = ['mon','tue','wed','thu','fri','sat','sun']

transitions = []
for i in range(0, len(data), 2):
    transitions.append((int(data[i]), int(data[i+1])))

slots = []
current_band = None
slot_start = None
for minute, temp in transitions:
    band = band_map.get(temp)
    if band and current_band is None:
        current_band = band
        slot_start = minute
    elif (band is None or band != current_band) and current_band is not None:
        slots.append((slot_start, minute, current_band))
        if band:
            current_band = band
            slot_start = minute
        else:
            current_band = None
            slot_start = None
if current_band is not None and slot_start is not None:
    slots.append((slot_start, 7*1440, current_band))

day_slots = {}
for start_m, end_m, band in slots:
    sd, st = days[start_m // 1440], f'{(start_m % 1440) // 60:02d}:{(start_m % 1440) % 60:02d}'
    _, et = days[min(end_m // 1440, 6)], f'{(end_m % 1440) // 60:02d}:{(end_m % 1440) % 60:02d}'
    key = (st, et, band)
    day_slots.setdefault(key, []).append(sd)

merged = []
for (st, et, band), ds in day_slots.items():
    ordered = [d for d in days if d in ds]
    merged.append({'band': band, 'days': ordered, 'start': st, 'end': et})
merged.sort(key=lambda s: (days.index(s['days'][0]) * 1440 if s['days'] else 0, s['start']))

print(f'- name: schedule')
print(f'  active: true')
print(f'  comfort: {comfort / 10}')
print(f'  comfort2: {comfort2 / 10}')
print(f'  eco: {eco / 10}')
print(f'  slots:')
for s in merged:
    print(f\"    - band: {s['band']}\")
    print(f\"      days: [{', '.join(s['days'])}]\")
    print(f\"      start: '{s['start']}'\")
    print(f\"      end: '{s['end']}'\")
" "$raw"
}

cmd_write() {
    local prog_idx="$1"
    local json_file="$2"

    if [[ ! -f "$json_file" ]]; then
        echo "ERROR: File not found: $json_file" >&2
        exit 1
    fi

    local result
    result=$(python3 -I -c "
import socket, json, sys

host, port = sys.argv[1], int(sys.argv[2])
prog_idx = sys.argv[3]
json_file = sys.argv[4]

with open(json_file) as f:
    cmd = json.load(f)

if not isinstance(cmd, list) or cmd[0] not in ('H24', 'CCS'):
    print('ERROR: JSON file must contain an H24 or CCS command array', file=sys.stderr)
    sys.exit(1)

if cmd[0] == 'CCS':
    payload = json.dumps(cmd, separators=(',',':'))
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(5)
    s.connect((host, port))
    s.send(payload.encode())
    print(s.recv(4096).decode())
    s.close()
    sys.exit(0)

# Detect format and fix program_index + count
has_hash = str(cmd[2]).startswith('#')
idx_pos = 3 if has_hash else 2
cmd[idx_pos] = prog_idx

# Recalculate count for write format (pairs*2 + 5)
data_start = (6 if has_hash else 5) + 1  # after temps
num_pairs = (len(cmd) - data_start) // 2
write_count = num_pairs * 2 + 5
cmd[1] = str(write_count)

payload = json.dumps(cmd, separators=(',',':'))
s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
s.settimeout(5)
s.connect((host, port))
s.send(payload.encode())
raw = s.recv(4096).decode()
s.close()
print(raw)
" "$MODULE" "$PORT" "$prog_idx" "$json_file")

    echo "Result: $result"
}

cmd_disable() {
    if [[ "${1:-}" == "ccs" ]]; then
        local ccs_cmd
        ccs_cmd=$(python3 -I -c "
import json
cmd = ['CCS', '71', '0']
for d in range(1, 8):
    cmd.append(str(d))
    cmd += ['00:00', '00:00', '0'] * 3
print(json.dumps(cmd, separators=(',', ':')))
")
        echo "Result: $(tcp_send "$ccs_cmd")"
        return
    fi
    local prog_idx="${2:-${1:-0}}"
    [[ "${1:-}" == "h24" ]] || prog_idx="${1:-0}"
    local result
    result=$(tcp_send "[\"H24\",\"9\",\"#13\",\"${prog_idx}\",\"180\",\"230\",\"240\",\"0\",\"0\",\"0\",\"0\"]")
    echo "Result: $result"
}

case "${1:-help}" in
    read)
        cmd_read "${2:-}"
        ;;
    write)
        if [[ $# -lt 3 ]]; then
            echo "Usage: $0 write <program_index> <json_file>"
            exit 1
        fi
        cmd_write "$2" "$3"
        ;;
    disable)
        cmd_disable "${2:-0}" "${3:-}"
        ;;
    *)
        echo "Usage: $0 {read [--raw] | write <idx> <file> | disable [h24|ccs] [idx]}"
        exit 1
        ;;
esac
