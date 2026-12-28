# Tools

Scripts for troubleshooting the 4HEAT integration. DNS and tcpdump scripts run against the router (OpenWrt) via SSH. The schedule and register scripts talk directly to the stove module via TCP.

## Configuration

All scripts read `tools/config.ini` for hostnames, ports, URLs and tokens.

```bash
cp tools/config.ini.dist tools/config.ini   # then fill in your values
```

- `tools/config.ini` is gitignored. It holds local hosts and the HA token. Never commit it.
- `tools/config.ini.dist` is the tracked template with fake values. Keep it in sync when adding keys.
- A missing file or an empty key stops the script with an `ERROR:` message.
- Shell scripts read values through `tools/config.sh` (`cfg <section> <key>`). Python scripts use `tools/config.py` (`get(section, key)`).

| Section | Key | Used by | Meaning |
|---|---|---|---|
| `[stove]` | `host`, `port` | schedule.sh, tcpdump-capture.sh, read_registers.py, recipe.py | stove module host (IP) and TCP port |
| `[router]` | `host` | dns-toggle.sh, tcpdump-capture.sh | OpenWrt router (SSH) |
| `[router]` | `cloud_host` | dns-toggle.sh | 4HEAT cloud host overridden by DNS |
| `[phone]` | `host` | tcpdump-capture.sh | phone host for `phone` / `both` captures |
| `[ha]` | `ssh_host` | update_integration_locally.sh | HA SSH host for rsync |
| `[ha]` | `url` | update_integration_locally.sh | HA base URL for the restart call |
| `[ha]` | `token` | update_integration_locally.sh | long-lived access token (Bearer auth) |

## dns-toggle.sh

Toggle the dnsmasq DNS override that redirects the 4HEAT cloud host (`[router] cloud_host`) to the local HA proxy.

```bash
./tools/dns-toggle.sh status   # show current state (default)
./tools/dns-toggle.sh on       # redirect module traffic to HA proxy
./tools/dns-toggle.sh off      # restore module traffic to Azure cloud
```

When **on**, the stove module talks to Home Assistant instead of Azure. When **off**, it talks to the real cloud (useful for app testing or comparing behavior).

The command is idempotent — running `on` when already on is a no-op.

## tcpdump-capture.sh

Capture HTTP traffic on the router for protocol analysis.

```bash
./tools/tcpdump-capture.sh stove          # capture stove module traffic, 120s
./tools/tcpdump-capture.sh phone 60       # capture phone app traffic, 60s
./tools/tcpdump-capture.sh both 300       # capture both, 5 minutes
```

- Captures port 80 (module-to-cloud) and port 8123 (module-to-HA proxy) traffic.
- Saves pcap to `/tmp/<timestamp>_<target>.pcap`.
- Press Ctrl+C to stop early.
- Open the pcap in Wireshark for analysis.
- Do not remove previous captures, they can be useful later

### Prerequisites

`tcpdump` must be installed on the router:

```bash
ssh <router-host> "opkg install tcpdump"
```
- DO NOT use tcpdump directly on the router without confirmation. use the capture tool instead

## recipe.py

Read-only combustion recipes 1-4 from the stove module (host and port from `[stove]`). Uses the same `03<register>` reads as `read_registers.py`. Never writes.

```bash
python3 tools/recipe.py --read --recipe 2                          # print settings and recipe 2 as YAML
python3 tools/recipe.py --read --recipe all --output out.yaml     # save all recipes as YAML (asks before overwrite)
```

- `--output PATH` asks `PATH exists. Overwrite? [y/N]` when the file exists. It needs an interactive terminal; without one it stops and changes nothing.

- `--read` and `--recipe` are required. `--recipe` takes `1`-`4` for that recipe's block, or `all` for all four. Settings (`visible_recipes` = P04, `current_recipe` = P08) and the global fan registers are always read.
- `--read` adds a `settings` block with `visible_recipes` and `current_recipe`, and `recipes` holds only the requested recipe(s).
- Usage errors print the full help, then the error line.
- `--busy-wait SECONDS` sets the wait after an `ERR` reply (default 60, same as `read_registers.py`). An `ERR` reply is not retried at once. Each register prints one progress line to stderr.
- Codes are the recipe-dependent parameters marked `*` in the manual (C, V, P57, P192, P193, T84, T87, T201-T211).
- Each register is `base + stride * (recipe - 1)`. Codes stored in a block step by `0x10`. P57, P192, P193, T84 and T87 step by 1.
- Each read waits 0.5 s before the query and retries up to 3 times. Timeouts can still happen. A failed read shows `n/a` with the reason.
- Each field has an inline comment with its code and register. Codes not confirmed on the panel are labeled `unverified` (currently T203–T208 and T211). The file starts with a legend.
- Rows marked `[unverified]` are inferred from pattern. T203/T211 (equal values) are not resolved.
- Values are live stove state. The stove can change them (combustion calibration), so they may differ from the recipe notes.

## update_integration_locally.sh

Deploy the integration to the local Home Assistant without cutting a GitHub Release or bumping `manifest.json`. Run from `tools/`.

```bash
cd tools && ./update_integration_locally.sh
```

Run it from the project root:

```bash
./tools/update_integration_locally.sh
```

- `rsync`s `custom_components/4heatlite/` (excluding `__pycache__`) to `<ha_fqdn>:/homeassistant/custom_components/4heatlite/` with `--delete`.
- Then calls `POST /api/services/homeassistant/restart`.
- The HA token is read from `tools/config.ini` (`[ha] token`). `update_integration_locally.sh` stops with an error if it is empty.

## schedule.sh

Read and write H24 and CCS schedules on the stove module (host and port from `[stove]`) via direct TCP. `read` renders either protocol based on the reply.

### Read current schedule

```bash
# Human-readable summary: program index, temperatures, and time slots
./tools/schedule.sh read

# Example output:
#   Register:      #13
#   Program index: 1
#   ECO:           18.0°C
#   COMFORT:       23.0°C
#   COMFORT2:      24.0°C
#   Pairs:         57
#
#   Mon 00:00  OFF
#   Mon 07:30  COMFORT
#   Mon 09:30  OFF
#   ...

# Raw H24 JSON response (for scripting or saving to file)
./tools/schedule.sh read --raw

# Save current schedule to a file for later restoration
./tools/schedule.sh read --raw > /tmp/my_schedule.json
```

### Write a schedule from file

The file must contain a valid H24 or CCS JSON command array. For H24 the program_index in the file is overridden by the command-line argument; for CCS the file is sent as is (the index is ignored).

```bash
# Write schedule from file as program index 0
./tools/schedule.sh write 0 /tmp/my_schedule.json

# Write as program index 2
./tools/schedule.sh write 2 /tmp/my_schedule.json
```

### Disable the schedule

Sends a minimal 2-pair all-OFF H24 schedule (default) or, with `ccs`, a CCS command with `period=0`. The stove stops executing any timed on/off transitions.

```bash
# Disable with program index 0 (default)
./tools/schedule.sh disable

# Disable with specific program index
./tools/schedule.sh disable 1

# Disable a CCS schedule
./tools/schedule.sh disable ccs
```

### Protocol notes

- The stove stores **one schedule at a time**. Each write replaces the previous one regardless of program_index.
- Program index is metadata the app uses to track which of its 3 local slots is active (0, 1, or 2).
- **Minimum 2 transition pairs** required. A command with only 1 pair returns `["ERR","1","1"]`.
- The `read --raw` output can be saved and re-sent with `write`. The `write` command automatically recalculates the count field for write format (count = pairs × 2 + 5), so raw responses (which use pair count) are handled correctly.

## read_registers.py

Read-only register reader for the stove module (host and port from `[stove]`, see Configuration). It never writes to the stove. For the procedure to investigate new registers, see [docs/REGISTER_INVESTIGATION.md](../docs/REGISTER_INVESTIGATION.md).

```bash
python3 tools/read_registers.py 0c0081 0e016c 0e038c   # print specific registers as CSV to stdout (CSV label or module address, 0c0081 = 0c81)
python3 tools/read_registers.py --group 0e --from 0000 --to 03ff  # snapshot 0e/0000..0e/03ff -> /tmp/snap-<timestamp>.csv
python3 tools/read_registers.py --group 0c --from 0000 --to 00ff  # snapshot 0c/0000..0c/00ff (module address 0c00..0cff, last byte sent)
python3 tools/read_registers.py                        # snapshot of DEFAULT_GROUP FIRST_REGISTER..LAST_REGISTER
python3 tools/read_registers.py --output /tmp/snap-A.csv --group 0e --from 0000 --to 03ff  # retry failed rows, add missing registers in range
python3 tools/read_registers.py --diff A.csv B.csv     # registers whose value changed between two snapshots
```

- Snapshots are written to `/tmp`. The path is printed at start.
- A register that gets no valid reply is written as `record` = `REQUEST_FAILED: <failure_reason>` (e.g. `timeout`, `no_reply`, `connection_error: ...`), with empty `val1_dec`..`human3`. The reply label is not checked against the requested address, so any non-empty reply is accepted.
- Columns: `val1_dec`, `val2_dec`, `val3_dec` are the three 16-bit fields after the register address, as decimal integers: bytes 3-4, 5-6, 7-8. Their meaning is confirmed only for `val1` (the value). `human1`..`human3` are the same fields as text, with the register's rule applied: `0e038c` signed, `0c0081` ASCII digit in `human1`, `0e016c`/`0e023f` `Auto` in `human1` when val1 = val3, `12005a` tenths of a degree in `human1` (`40.0 ºC`). Rules live in `human_fields()` (`TEMP_REGISTERS` for temperatures). Files with the older headers are still accepted by `--output` and migrated in place to the current layout, rebuilt from the `record`.
- `--group` selects the register group, limited to the confirmed groups `0c`, `0e`, `12` (default `0e`). `--from`/`--to` and CSV `register` are always group + 4 hex digits (e.g. `0c0081`, `0e016c`). For `0c` only the last byte is sent to the module (`0c81`), so the range must stay within `0000`–`00ff`. `0e` and `12` use the full 4 digits (`--from 0000 --to 03ff`).
- `--output CSV` creates or completes a snapshot CSV in place (rewrites `CSV`, using `--group` and the `--from`/`--to` range, default `0000`–`03ff`). If `CSV` does not exist, it is created with the snapshot header. If `CSV` exists, the script asks `[c]omplete or [o]verwrite?` (overwrite deletes it and reads the whole range; needs a terminal):
  - Rows with an empty `val1_dec` (`REQUEST_FAILED`, `ERR`, others) inside `--from`..`--to` are read again and replaced in their position, with the current run's timestamp. Rows outside the range are left as they are.
  - Registers in the range that are missing from the file are read and appended at the end.
  - Retried rows are rewritten after each register, and missing registers are appended, so progress survives an exit. Rows with `REQUEST_FAILED: err_reply` or `REQUEST_FAILED: empty_reply` are not retried. The CSV must have the snapshot header. Conflicts with `--diff` and positional registers.
- Snapshot progress uses the `rich` library (`pip install rich`): percent, done/total registers and time remaining.
- `--from`/`--to` override the group's default range (`0000`–`00ff` for `0c`, `0000`–`03ff` for `0e`/`12`), within `--group`.
- Each read waits `--sleep` seconds before sending. A timeout or an empty reply is recorded as a failure and the script moves to the next register.
- An `["ERR","1","N"]` reply (module busy, N = 4) is recorded as `REQUEST_FAILED: err_reply`, the row is written and the progress bar advances at once. The script then waits `--busy-wait` seconds (default 50), with the progress bar showing a countdown, and moves to the next register.
- Connection options, all optional: `--host`, `--port`, `--timeout`, `--sleep`, `--busy-wait`. Host and port default to `[stove]` in `tools/config.ini`; the other defaults are the constants at the top of the script.


