# 4HEAT Lite Stove - Home Assistant Integration

> **WARNING: This integration is a Work in Progress and currently in Beta.**
> Use at your own risk. This software is provided "as is", without warranty of any kind. We are not responsible for bricked stoves, thermonuclear war, your house burning down, or you getting fired because the pellet stove kept you so warm you overslept. Please do some research if you have any concerns about features included in this integration before using it! YOU are choosing to use this, and if you point the finger at us for messing up your setup, we will laugh at you.

Home Assistant custom integration for pellet stoves equipped with a **4HEAT Lite** WiFi module. Communicates locally over TCP using the 2WC protocol — no cloud dependency. All features (sensors, controls, schedule) work via direct TCP connection to the module.

<a href="https://www.buymeacoffee.com/pafernanr" target="_blank"><img height="41px" width="167px" src="https://cdn.buymeacoffee.com/buttons/default-blue.png" alt="Buy Me A Coffee"></a>

## Known Limitations

**Air stoves only** (for now): tested with an air stove. At setup you choose the stove type: Air, Hydro, or Air + Hydro. Only the registers of the chosen type are requested, because requesting an unsupported register can lock the module. Existing entries are Air. Hydro entities are not created yet. Hydro stoves are untested. They may use a different cloud backend and expose additional registers (boiler pressure, water temperature) that are not mapped. Using this integration on a hydro stove may have unexpected results. Continue only if you know what you are doing. The maintainers are not responsible for any damage.

## Compatibility

This integration works with the **4HEAT Lite** WiFi module, which uses the `wifi4heat.azurewebsites.net` backend. Other Tiemme-based modules or other brands may use different endpoints and are not supported. It does NOT work with the older 4HEAT module that uses the SEL/SEC protocol — for that, see [homeassistant-4heat](https://github.com/zaubererty/homeassistant-4heat).

How to tell which module you have — connect to port 80 and send a test command:

```bash
# 4HEAT Lite: send a JSON 2WC sensor query
echo -n '["2WC","1","0310"]' | nc -w 3 <MODULE_IP> 80

# Lite response: JSON array with register data
# ["2WR","1","031000000012005a00e6..."]

# Original 4HEAT: send a SEL status query
echo -n 'SEL' | nc -w 3 <MODULE_IP> 80

# Original response: plain text with SEC prefix
# SEC ...
```

- **4HEAT Lite** (this integration): responds with `["2WR","1","..."]` JSON
- **Original 4HEAT**: responds with `SEC` plain text

Tested with a Lasian Eriste air pellet stove. Stoves whose module uses the `wifi4heat.azurewebsites.net` backend are expected to work. Other stoves and modules are untested.

## Installation

### HACS (recommended)

[![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=pafernanr&repository=homeassistant-4heatlite&category=integration)

Or manually add the custom repository:

1. Open HACS in Home Assistant
2. Click the three-dot menu (top right) and select **Custom repositories**
3. Paste `https://github.com/pafernanr/homeassistant-4heatlite` and select **Integration** as category
4. Click **Add**
5. Find "4HEAT Lite Stove" in HACS and click **Download**
6. Restart Home Assistant

HACS will notify you in Home Assistant when a new version is available.

### Manual

1. Download the [latest release](https://github.com/pafernanr/homeassistant-4heatlite/releases/latest)
2. Copy the `custom_components/4heatlite/` directory to your Home Assistant `config/custom_components/` directory
3. Restart Home Assistant

With manual installation you will not receive update notifications.

## Configuration

1. Go to Settings > Devices & Services > Add Integration
2. Search for "4HEAT Lite Stove"
3. Enter your 4HEAT account email and password (used once to retrieve the device key from the 4HEAT cloud)
4. Enter the Device ID (printed on the module label), a name for your stove, the module's IP address, and the stove type (Air, Hydro, or Air + Hydro)
5. Select a **Proxy Mode** (Direct, Cloud Keepalive, or Local Only — see [Proxy Modes](docs/PROXY_MODES.md))
6. The integration will verify connectivity before completing setup

### Device ID

The Device ID is printed on the module's label. You can also find it in the 4HEAT mobile app (device info section).

### Options

After setup, go to the integration's options to change:
- **Proxy Mode**: Direct, Cloud Keepalive, or Local Only (see [Proxy Modes](docs/PROXY_MODES.md))
- **Fan setting**: number entity (-7..+7)
- **Heating Schedules**: YAML editor with multiple named schedules. Set `active: true` on one to send it to the stove. See the [schedule example](#schedule-management) below.
- **Module product** (read-only): the product code and version read locally from the module (`CF5`), with a link to download the stove's filemap (communication type assumed `2ways`).

To enable debug logging, use HA's built-in toggle: go to the integration page, click the three-dot menu, and select "Enable debug logging".

### Multiple Stoves

To add multiple stoves, run the "Add Integration" flow once per stove — each gets its own config entry with its own module IP. In Local Only mode, each module needs its own firewall DNAT rule (`src_ip` = that module's IP). See [Proxy Modes](docs/PROXY_MODES.md#multiple-modules).

## Features and Modes

All features work via direct TCP connection to the module. Commands (ON/OFF, temperature, power, schedule) are sent instantly over TCP and take effect immediately. Schedules are delivered via dual path: TCP direct (immediate) + proxy command queue (backup, delivered on next module poll ~60s).

| Feature | Direct (default) | Cloud Keepalive | Local Only |
|---------|-----------------|-----------------|------------|
| [Core sensors](#sensors) (state, temperatures, power, errors) | Yes | Yes | Yes |
| [Additional sensors](#sensors) (airflow, fans, remote temps, counters) | No | Yes | Yes |
| [Write commands](#write-commands) (ON/OFF, target temperature, combustion and heating settings) | Yes | Yes | Yes |
| [Schedule management](#schedule-management) (weekly heating program) | Yes (TCP + queue) | Yes (TCP + queue) | Yes (TCP + queue) |
| 4HEAT mobile app (same WiFi) | Yes | Yes | Yes |
| 4HEAT mobile app (remote/cloud) | Yes | Yes | No |
| Requires DNS/DNAT | No | Yes | Yes |

### Direct Mode (default)

The module communicates with both HA (via TCP direct) and the 4HEAT cloud (via its own WiFi connection). No router configuration needed. The 4HEAT mobile app works normally alongside HA.

### Cloud Keepalive Mode

Module traffic is intercepted and handled locally by HA (requires [DNS override and firewall DNAT rule](docs/PROXY_MODES.md#network-setup-openwrt)). Only `/register` and `/store` keepalives are mirrored to Azure via HTTPS, so the mobile app sees the device as online. Commands are controlled exclusively by HA. Best of both worlds: local command control + mobile app compatibility.

### Local Only Mode

Module traffic is intercepted and handled locally by HA (requires [DNS override and firewall DNAT rule](docs/PROXY_MODES.md#network-setup-openwrt)). Nothing is sent to Azure — the device appears offline in the cloud. The mobile app will show "No device found".

In this mode:
- No data reaches the 4HEAT cloud (privacy)
- The 4HEAT mobile app will **not** work remotely
- HA receives real-time sensor push via the proxy's `/store` endpoint (in addition to TCP polling)

### Sensors

Core sensors (TCP polling, all modes):

- **State**: operating state (OFF, Ignition, Run, Modulation, Extinguishing, etc.)
- **Error**: active error description (None, Failed Ignition, Exhaust over Temperature, etc.)
- **Exhaust temperature**: exhaust gas temperature in °C
- **Room temperature**: room temperature in °C (0.1° precision)
- **Target temperature**: configured target room temperature in °C
- **Combustion Level**: running combustion level, on the stove's own scale
- **Running**: binary sensor, ON when stove is in any active state
- **Error Active**: binary sensor, ON when an error code is present

Additional sensors (proxy store push, cloud_keepalive/local_only modes):

- **Remote Room Temperature** / **Remote Room Temperature 2**: remote temperature probes (°C, shows unavailable when no probe connected)
- **Airflow**: combustion airflow (raw value)
- **Room Fan Power**: room fan setting (`0e/038c`), not the heating fan
- **Ducted Fan 1** / **Ducted Fan 2**: ducted fan speed levels (disabled by default)
- **Cleaning Counter** / **Service Counter**: maintenance counters (diagnostic)

See [Sensors & Entities](docs/SENSORS.md) for the full register map and 2WC protocol details.

### Write Commands

Sent via [TCP direct](#tcp-direct) — instant response, no polling delay.

- **ON / OFF**: start or stop the stove
- **Target temperature**: set room target (10-40°C, 0.1°C step)
- **Combustion** and **Heating** (Level): number entities. The range (min, max) is read from the stove at setup. The top value is Auto, manual steps are below it; heating also has OFF at the minimum. An **Auto** switch per setting (on = Auto, off = last manual value)
- **Room Fan**: number entity (-7..+7)
- **Ducted Fan 1 Setting** / **Ducted Fan 2 Setting**: number entities for the ducted fans (`0e/0266`, `0e/027e`), range read from the stove. Disabled by default; enable them only if the stove has ducted fans

All write commands are available via the [climate entity](docs/SENSORS.md#climate-entity) (HVAC modes, temperature slider, power presets).

### Schedule Management

View and edit the stove's heating schedule directly from HA. Two schedule protocols exist: **H24** (default) and **CCS**. Not every stove supports both, and the stove stores only one schedule at a time. Schedules are delivered via [dual delivery](#command-delivery-methods) — TCP direct (immediate) + command queue (backup).

- **Options Flow**: the stove is the source of truth. Each time the screen opens the integration reads the stove schedule and merges it into the saved YAML: the matching entry becomes the active one, or the stove schedule is inserted at the start of its protocol list if it matches none. If the stove cannot be read, the saved YAML is shown with a warning.
- **Services**: `4heatlite.get_schedule` and `4heatlite.set_schedule` (optional `protocol: h24|ccs`) for automations

See [Scheduling](docs/SCHEDULING.md) for the H24/CCS protocol details.

> **Warning:** the stove stores only one schedule (H24 or CCS) at a time. Selecting the other protocol replaces the schedule stored on the stove, and **Off** (like the mobile app's disable) overwrites it too, so the stove loses its H24 program. The YAML kept in Home Assistant is not touched: select H24 again to write it back. If the stove does not support the protocol it rejects the write, the previous schedule is kept and an error is shown.

Only the keys shown in the examples are accepted. Validation errors name the problem and where it is: an unknown key is reported as `Unexpected key "x" on line N`, other errors (missing key, bad time, unknown band) show the entry name and slot number.

Choose the protocol with the **Schedule Protocol** radio button (Off / H24 / CCS). Step 2 of the options screen then shows only the YAML list of that protocol, a plain list of entries.

#### H24 example

`temperatures` defines the three temperatures (°C): `eco`, `normal` and `warm`. Each slot's `band` is one of those three names and selects which temperature applies; any other value is rejected with an "Unknown band" error.

```yaml
- name: Autumn
  active: false
  temperatures:
    eco: 18
    normal: 21
    warm: 23
  slots:
    - days: [mon, tue, wed, thu, fri]
      from: '06:30'
      to: '08:30'
      band: normal
    - days: [mon, tue, wed, thu, fri]
      from: '18:00'
      to: '22:00'
      band: warm
    - days: [sat, sun]
      from: '08:00'
      to: '23:00'
      band: normal
- name: Winter
  active: false
  temperatures:
    eco: 18
    normal: 21
    warm: 23
  slots:
    - days: [mon, tue, wed, thu, fri]
      from: '06:00'
      to: '20:00'
      band: normal
```

#### CCS example

Max 3 slots per group.

```yaml
- name: weekly (same every day)
  active: false
  period: weekly
  weekly_slots:
    - {from: '08:00', to: '10:00', active: true}
    - {from: '13:00', to: '15:00', active: true}
    - {from: '19:30', to: '21:30', active: true}
- name: weekend (Mon-Fri / Sat-Sun)
  active: false
  period: weekend
  workday_slots:
    - {from: '06:30', to: '08:30', active: true}
    - {from: '18:00', to: '22:00', active: true}
  weekend_slots:
    - {from: '08:00', to: '23:00', active: true}
- name: daily (per day)
  active: false
  period: daily           # omitted days are disabled
  daily_slots:
    mon:
      - {from: '06:30', to: '08:30', active: true}
    sat:
      - {from: '08:00', to: '23:00', active: true}
    sun:
      - {from: '08:00', to: '23:00', active: true}
- name: weekly vacation (same every day)
  active: false
  period: weekly
  weekly_slots:
    - {from: '08:00', to: '10:00', active: false}
    - {from: '13:00', to: '15:00', active: false}
    - {from: '19:30', to: '21:30', active: true}
```

A list may hold several entries (e.g. Autumn and Winter), but exactly one must have `active: true`. That entry is sent to the stove on save. Choose **Off** to disable the schedule; the lists stay unchanged.

### Command Delivery Methods

The module accepts commands via two methods. The integration uses both for schedule delivery (TCP primary, queue backup). Simple write commands (ON/OFF, temperature, power) use TCP only.

#### TCP Direct

Raw JSON array sent to the module on port 80. No HTTP framing — just a plain TCP socket. The module parses the JSON, executes the command, and responds on the same connection. **JSON must be compact** (no spaces) — the module rejects spaced JSON with `["ERR","1","1"]`.

```bash
# Read sensors
echo -n '["2WC","1","0310"]' | nc -w 3 <MODULE_IP> 80

# Turn ON
echo -n '["2WC","1","0504000000"]' | nc -w 3 <MODULE_IP> 80

# Turn OFF
echo -n '["2WC","1","0505000000"]' | nc -w 3 <MODULE_IP> 80

# Set target temperature to 23.0°C (0x00E6 = 230)
echo -n '["2WC","1","0512005a00e6006401900001000100"]' | nc -w 3 <MODULE_IP> 80

# Read current schedule
echo -n '["CCG","0"]' | nc -w 3 <MODULE_IP> 80

# Write a schedule (compact JSON, no spaces)
echo -n '["H24","119","#13","1","180","230","240","0","0","450","230","570","0",...,"9930","0"]' | nc -w 3 <MODULE_IP> 80
# Response: ["H24","1","OK"]
```

#### Command Queue

The module polls `GET /api/devices/commands?id=<device_id>&removefromserver=true` every ~60 seconds. The proxy returns queued commands in compact JSON. This is the same protocol the 4HEAT cloud uses.

```bash
# Check the queue (without draining it)
curl -s 'http://<HA_IP>:8123/api/devices/commands?id=<DEVICE_ID>'

# Check the queue (drain it, as the module does)
curl -s 'http://<HA_IP>:8123/api/devices/commands?id=<DEVICE_ID>&removefromserver=true'

# Response when commands are queued:
# [{"id":"24018919","comando":["H24","119","#13","1","180","230","240",...]}]

# Response when empty:
# []
```

The queue is populated by the integration when delivering schedules. Commands are cleared only when the module polls with `removefromserver=true`.

See [Proxy Modes](docs/PROXY_MODES.md) for architecture and [Proxy Endpoints](docs/PROXY_ENDPOINTS.md) for the endpoint reference.

## Documentation

- [Sensors & Entities](docs/SENSORS.md) — entity list, register map, 2WC protocol, state/error codes
- [Proxy Modes](docs/PROXY_MODES.md) — architecture, direct/cloud_keepalive/local_only modes, network setup, stunnel
- [Proxy Endpoints](docs/PROXY_ENDPOINTS.md) — endpoint reference, request/response formats, values decoding
- [Scheduling](docs/SCHEDULING.md) — H24/CCG schedule protocols, timeAlign clock sync, schedule read/write

## Related Projects

- [homeassistant-4heat](https://github.com/zaubererty/homeassistant-4heat) — HA integration for the older 4HEAT module (SEL/SEC protocol)
- [4heat-esphome](https://github.com/leoshusar/4heat-esphome) — ESPHome component for direct ESP32-to-stove serial connection (Tiemme protocol)

## License

GPL-3.0 — see [LICENSE](LICENSE).
