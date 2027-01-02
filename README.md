# 4HEAT Lite Stove - Home Assistant Integration

> [!CAUTION]
> **This integration is a Work in Progress.**
>
> <ins>Use at your own risk.</ins> This software is provided "as is", without warranty of any kind. I am not responsible for bricked stoves, thermonuclear war, your house burning down, or you getting fired because the pellet stove kept you so warm you overslept. Please do some research if you have any concerns about features included in this integration before using it! YOU are choosing to use this, and if you point the finger at me for messing up your setup, I will laugh at you.

Home Assistant custom integration for pellet stoves equipped with a **4HEAT Lite** WiFi module. Communicates locally over TCP using the 2WC protocol — no cloud dependency. All features (sensors, controls, schedule) work via direct TCP connection to the module.

<p align="center"><a href="https://www.buymeacoffee.com/pafernanr" target="_blank"><img height="41px" width="167px" src="https://cdn.buymeacoffee.com/buttons/default-blue.png" alt="Buy Me A Coffee"></a></p>

## Known Limitations

- Depending on the stove brand/model not all registers may be available on the integration, others are disabled by default. Please refer to [REGISTER INVESTIGATION](docs/REGISTER_INVESTIGATION.md).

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

<p align="center"><a href="https://my.home-assistant.io/redirect/hacs_repository/?owner=pafernanr&amp;repository=homeassistant-4heatlite&amp;category=integration"><img src="https://my.home-assistant.io/badges/hacs_repository.svg" alt="Open your Home Assistant instance and open a repository inside the Home Assistant Community Store."></a></p>

##### Or manually add the custom repository:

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
4. Enter the Device ID (printed on the module label), a name for your stove, and the module's IP address
5. Select a **Proxy Mode** (Direct, Cloud Keepalive, or Local Only — see [Proxy Modes](docs/PROXY_MODES.md))
6. The integration will verify connectivity before completing setup

The Device ID is printed on the module's label. You can also find it in the 4HEAT mobile app (device info section).

After setup, the options let you change the proxy mode, the module address, the auto power level support, and the schedule (see [Scheduling](docs/SCHEDULING.md)). To enable debug logging, use HA's built-in toggle on the integration page.

To add multiple stoves, run the "Add Integration" flow once per stove. See [Proxy Modes](docs/PROXY_MODES.md#multiple-modules) for the firewall rules.

## Features

All features work via direct TCP connection to the module. Commands take effect immediately, and schedules are sent over TCP.

| Feature | Direct (default) | Cloud Keepalive | Local Only |
|---------|-----------------|-----------------|------------|
| Core sensors (state, temperatures, power, errors) | Yes | Yes | Yes |
| Additional sensors (airflow, fans, remote temps, counters) | Yes | Yes | Yes |
| Write commands (ON/OFF, target temperature, combustion and heating settings) | Yes | Yes | Yes |
| Schedule management (weekly heating program) | Yes (TCP) | Yes (TCP) | Yes (TCP) |
| 4HEAT mobile app (same WiFi) | Yes | Yes | Yes |
| 4HEAT mobile app (remote/cloud) | Yes | Yes | No |
| Requires DNS/DNAT | No | Yes | Yes |

- **Direct:** the module talks to HA over TCP and to the 4HEAT cloud on its own. No router setup.
- **Cloud Keepalive:** HA answers the module locally. Only keepalives are mirrored to Azure, so the mobile app still sees the device online.
- **Local Only:** nothing goes to Azure. The device appears offline in the 4HEAT app.

Details and network setup: [Proxy Modes](docs/PROXY_MODES.md).

## Sensors

- **Core:** state, error, exhaust and room temperature, target temperature, combustion level, and the running and error-active binary sensors.
- **Additional** (all modes): remote room temperatures, airflow, room fan power, ducted fans, and maintenance counters.

Full entity list and register map: [Sensors & Entities](docs/SENSORS.md).

<p align="center"><a href="docs/images/sensors.png"><img src="docs/images/sensors.png" width="320" alt="Sensors card"></a></p>

### Climate

The climate entity shows the room temperature and the target. The preset is the combustion setting: **Auto** or **Combustion N**. Add the card features **Climate fan modes** (heating level) and **Climate swing modes** (room fan) to control both from the same card; each needs its select entity enabled. Auto shows the level in use, e.g. `Auto (4)`.

<p align="center"><a href="docs/images/climate.png"><img src="docs/images/climate.png" width="320" alt="Climate card"></a></p>

### Temperatures

Show the state, error, combustion level, exhaust temperature and airflow.

<p align="center"><a href="docs/images/temperatures.png"><img src="docs/images/temperatures.png" width="640" alt="Temperatures history chart"></a></p>

## Write Commands

- ON / OFF
- Target temperature (10–40 °C, 0.1 °C step)
- Combustion and heating levels, with an **Auto** option
- Room fan (-7 to +7)

All are available through the climate entity and the number and select entities. See [Sensors & Entities](docs/SENSORS.md#climate-entity).

<p align="center"><a href="docs/images/controls.png"><img src="docs/images/controls.png" width="320" alt="Controls card"></a></p>

## Schedule Management

The stove stores one heating schedule at a time, in one of two protocols: **H24** (default) or **CCS**. Not every stove supports both.

- **Options:** the stove is the source of truth. The schedule is shown as YAML, with a **Schedule on** switch and a **Schedule Protocol** radio button.
- **Error log:** the activity list shows state and error changes with their time.

<p align="center"><a href="docs/images/error-log.png"><img src="docs/images/error-log.png" width="320" alt="Error log"></a></p>

- **Schedule select:** choose any stored entry, or Off, from the stove's **Schedule** select.

<p align="center"><a href="docs/images/schedule-select.png"><img src="docs/images/schedule-select.png" width="320" alt="Schedule select"></a></p>

- **Timeline card:** Shows the active schedule slots. See [Schedule card](docs/CARD.md).

<p align="center"><a href="docs/images/schedule-card.png"><img src="docs/images/schedule-card.png" width="720" alt="Schedule timeline card"></a></p>

- **Services:** `4heatlite.get_schedule` and `4heatlite.set_schedule` for automations.

> [!NOTE]
> The stove stores only one schedule (H24 or CCS) at a time. Selecting the other protocol replaces the schedule stored on the stove, and switching the schedule off overwrites it too, so the stove loses its H24 program. The YAML kept in Home Assistant is not touched: Enable H24/CCS again to write it back.

YAML examples, validation rules, and the protocol details are in [Scheduling](docs/SCHEDULING.md#yaml-examples).

## Command Delivery

Simple writes (ON/OFF, temperature, power) and schedules use TCP direct. The module polls the proxy's command queue about every 60 seconds. The integration never enqueues commands, so the module always receives an empty queue. All sensor values are read over TCP every 60 seconds, in every mode.

Examples for both methods: [Proxy Endpoints](docs/PROXY_ENDPOINTS.md#command-delivery).

## Documentation

- [Sensors & Entities](docs/SENSORS.md) — entity list, register map, 2WC protocol, state/error codes
- [Proxy Modes](docs/PROXY_MODES.md) — architecture, direct/cloud_keepalive/local_only modes, network setup, stunnel
- [Proxy Endpoints](docs/PROXY_ENDPOINTS.md) — endpoint reference, request/response formats, command delivery
- [Scheduling](docs/SCHEDULING.md) — H24/CCS schedule protocols, YAML examples, timeAlign clock sync, schedule read/write
- [Schedule card](docs/CARD.md) — 24 h timeline card of the stored schedule, loaded automatically

## Related Projects

- [homeassistant-4heat](https://github.com/zaubererty/homeassistant-4heat) — HA integration for the older 4HEAT module (SEL/SEC protocol)
- [4heat-esphome](https://github.com/leoshusar/4heat-esphome) — ESPHome component for direct ESP32-to-stove serial connection (Tiemme protocol)

## License

GPL-3.0 — see [LICENSE](LICENSE).
