# Sensors & Entities

## Sensor Entities

| Entity | Description | Source |
|--------|-------------|--------|
| State | Stove operating state (OFF, Check Up, Ignition, Stabilization, Run, Modulation, Extinguishing, etc.) | TCP poll (0310 byte 5) |
| Error | Active error description (None, Failed Ignition, Exhaust over Temperature, etc.) | TCP poll (0310 byte 1) |
| Schedule (select, enabled by default) | Lists `off` and the entries of the stored protocol list (the protocol last saved in Options). Selecting an entry sends it to the stove and sets its `active` flag in the YAML (the integration reloads). Selecting `off` sends the disable command and clears all `active` flags. Duplicate names and the name `off` are rejected in the YAML | Stored options (`schedules`); writes via TCP and the proxy queue |
| Exhaust Temperature | Exhaust gas temperature in °C | TCP poll (0310 byte 4) |
| Temperature Local | Room temperature in °C (0.1° precision) | TCP poll (0310 bytes 10-11) |
| Target Temperature | Set point of the thermostat in use in °C (local set point from the filemap: `comandi_term_princ`, `12/005a` on Lasian and Jollymec, `12/0069` on Dielle; on a boiler stove the room thermostat `12/005a`; remote1 `12/0058`, remote2 `12/0059`). Unavailable when off | TCP poll (selector `0e/02a2`) |
| Combustion Level | Running combustion level, from state_info (0c/81 `liv_pot`). Scale is the stove's range (up to its max, 7 on a Ferlux). Shows `A` suffix (e.g. `1A`) when the Combustion Level setpoint is Auto | TCP poll (0c/81 register) |
| Heating Level | Heating level in use, 0 when off. Shows `A` suffix (e.g. `4A`) when heating is Auto. Shows `<level>Ext` during shutdown (e.g. `7Ext`), the word for "extinguishing" in the panel language (`Ext`, `Apa`, `Aus`, `Spe`). Air stoves whose filemap declares `0e/023f`. Verified on a Lasian only | TCP poll (0e/4e22 register) |

## Binary Sensor Entities

| Entity | Description |
|--------|-------------|
| Running | ON when stove is in any active state (ignition, run, modulation, stabilization) |

## Climate Entity

A climate entity is always created for display (current/target temperature, stove state). Write commands (temperature, ON/OFF, power) require the [cloud API proxy](PROXY_MODES.md) — without it, changes are logged but not sent.

The climate follows the thermostat in use, read from the selector `0e/02a2` (0 off, 1 local, 2 remote1, 3 remote2). The **Thermostat in use** select (disabled by default) writes this selector.
- **1 local**: target is the main thermostat's register from the filemap, current temperature from the room probe. Target can be set. The selector is polled only while the **Thermostat in use** select is enabled; otherwise the climate uses local.
- **Boiler main thermostat** (Hydro, e.g. Moretti): the boiler is the main thermostat, but its register is a selector, not a set point. The local set point is the room thermostat from the filemap (`12/005a`, Room thermostat, on the Moretti filemaps). Climate shows the room probe and the room set point, and can set the room set point. The boiler temperature (`12/fffc`) is its own sensor.
- **2 remote1**: target `12/0058`, current temperature from `12/ffe0`. Target can be set; the write is the record last read with the value replaced.
- **3 remote2**: target `12/0059`, current temperature from `12/ffe8`. Target can be set; same write as remote1.
- **0 off**: no target is shown, as on the panel. Current temperature from the room probe.

When the proxy is enabled:
- **HVAC modes**: OFF / HEAT (sends ON/OFF command to the module)
- **Target temperature**: 10-40°C, 0.1°C step. Written to the set point of the thermostat in use (local `12/005a`, remote1 `12/0058`, remote2 `12/0059`)
- **Preset modes**: Power levels 1 to P03 (manual steps). When the Auto power level option is on, an "Auto" preset is added and writes the stove's Auto value (range max)
- **Fan modes** (card feature "Climate fan modes"): the Heating Level (Off, manual levels, Auto). Offered while the **Heating Level** select is enabled
- **Swing modes** (card feature "Climate swing modes"): the Room Fan setting (-7..+7, shown as `-3`, `0`, `+2`). Offered while the **Room Fan** select is enabled (disabled by default)
- **Auto (N)**: while the level in use is known, Auto is listed as `Auto (N)` in the climate card and in the Combustion Level and Heating Level selects. On the climate entity the values are `auto` / `auto_N` (translated labels), and `power_N` / `room_fan_pN` / `room_fan_mN` / `room_fan_0` for the other presets and swing modes. Automations cannot select `auto` / `Auto` while the level is shown, and a state condition on it does not match
- **HVAC action**: OFF, Preheating (ignition), Heating (run/modulation), Idle (extinguishing/standby)

All write commands go over TCP to the module. A failed write (no reply, an `ERR` reply, or a register not read yet) shows an error in Home Assistant instead of only logging it.

## Register Sensors (polled)

Additional sensors read over TCP like the others, in every mode. Remote probes, fans, airflow and counters are polled only while an enabled entity needs them, and airflow and counters only when the filemap declares them.

| Entity | Data key | Register | Source (filemap) | Notes |
|--------|----------|----------|-----------------|-------|
| Temperature Remote 1 | `remote_room_temp` | 12/ffe0 | Temp ambiente remota | Disabled by default. Read only while enabled. Shows unavailable when 0 (no probe) |
| Temperature Remote 2 | `remote_room_temp_2` | 12/ffe8 | Temp ambiente remota 2 | Disabled by default. Read only while enabled. Shows unavailable when 0 (no probe) |
| Airflow | `airflow` | 12/ffed | Flusso aria | Raw value (unit TBD) |
| Room Fan Power | `heating_fan_power` | Fan setting `0e/038c` (-7..+7) | Potencia ventilador sala | Disabled by default |
| Ducted Fan 1 | `ducted_fan_1` | 0e/0266 | Potencia canalizada 1 | Disabled by default |
| Ducted Fan 2 | `ducted_fan_2` | 0e/027e | Potencia canalizada 2 | Disabled by default |
| Cleaning Counter | `cleaning_counter` | 12/ffde | CLEANING 4WEB | Diagnostic |
| Service Counter | `service_counter` | 12/ffdf | SERVICE 4WEB | Diagnostic, disabled by default |

Register 12/fff7 (room temp) is also parsed but not exposed as an entity — it duplicates the 0310 sensor block. 12/ffff (exhaust temp) is read over TCP on every poll: on some stoves 0310 byte 4 stays 0.

Every `12` and `0e` record has the same layout: `<group + address, 3 bytes> <value, 2> <min, 2> <max, 2> ...`. "temp unit" means 0.1 °C or whole °C, see [Temperature unit](#temperature-unit).

### Register map

Register layout of every value the integration reads over TCP. The module also sends these values in its `/store` push, but the integration does not use the push.

| Prefix | Register | Group | Decode | Key |
|--------|----------|-------|--------|-----|
| `10` | 0310 main block | compound | `_decode_0310()` — 19 bytes | state, error, on_off, exhaust_temp, room_temp |
| `12ffff` | Exhaust temp | 12 | bytes 3-4, ×1 | exhaust_temp (`0312ffff`, air stoves) |
| `12fff7` | Room temp | 12 | bytes 3-4, temp unit | room_temp on hydro (air stoves read it from 0310) |
| `12fffc` | Boiler temp (Hydro, filemap comandi_log) | 12 | bytes 3-4, temp divisor (0310 byte 18) | boiler_temp (default from filemap visible_info) |
| `12ffe4` | Flow temp 1 (Hydro) | 12 | bytes 3-4, temp divisor (0310 byte 18) | flow_temp_1 (default from filemap visible_info) |
| `12ffe2` | DHW temp (Hydro) | 12 | bytes 3-4, temp divisor (0310 byte 18) | dhw_temp (default from filemap visible_info). Read only when dhw_temp is enabled: it has its own poll group, because a Hydro stove without a DHW circuit stopped answering TCP after this read ([issue #13](https://github.com/pafernanr/homeassistant-4heatlite/issues/13)) |
| `12fffb` | Water pressure (Hydro) | 12 | bytes 3-4, raw mbar, shown in bar (÷1000) | water_pressure (default from filemap visible_info) |
| `12fffa` | Buffer temp (Hydro, filemap comandi_log) | 12 | bytes 3-4, temp divisor (0310 byte 18) | buffer_temp (default from filemap visible_info). Read only when a buffer sensor is enabled (`buffer` poll group) |
| `12fff8` | Bottom buffer probe temp (Hydro) | 12 | bytes 3-4, temp divisor (0310 byte 18) | bottom_buffer_temp (default from filemap visible_info). `buffer` poll group |
| `12fff9` | Collector temp (Hydro) | 12 | bytes 3-4, temp divisor (0310 byte 18) | collector_temp (default from filemap visible_info). `buffer` poll group |
| `12fff6` | External temp (Hydro) | 12 | bytes 3-4, temp divisor (0310 byte 18) | external_temp (default from filemap visible_info). `buffer` poll group |
| `12ffe0` | Remote room temp | 12 | bytes 3-4, temp unit | remote_room_temp |
| `12ffe8` | Remote room temp 2 | 12 | bytes 3-4, temp unit | remote_room_temp_2 |
| `12ffed` | Airflow | 12 | bytes 3-4, ×1 | airflow |
| `12ffde` | Cleaning counter | 12 | bytes 3-4, ×1 | cleaning_counter |
| `12ffdf` | Service counter | 12 | bytes 3-4, ×1 | service_counter |
| `12005a` | Target temp | 12 | bytes 3-4, temp unit | target_temp |
| `120058` | Unknown | 12 | bytes 3-4, ×1 | reg_120058 |
| `120059` | Unknown | 12 | bytes 3-4, ×1 | reg_120059 |
| `0e016c` | Combustion setting. Range (min, max) from the record. Max = Auto, manual is min to max - 1. Writes; reads the setting, not the live output | 0e | bytes 3-4 | power |
| `0e023f` | Heating setting. Range (min, max) from the record: min = OFF (0), max = Auto, manual is min+1 to max - 1. Writable | 0e | bytes 3-4 | heating_setting (Heating Level select: Off, 1..P03, Auto) |
| `0e0266` | Ducted fan 1. Range (min, max) from the record. Writable (number entity, disabled by default) | 0e | bytes 3-4 | ducted_fan_1 |
| `0e027e` | Ducted fan 2. Range (min, max) from the record. Writable (number entity, disabled by default) | 0e | bytes 3-4 | ducted_fan_2 |
| `0e0231` | Unknown | 0e | bytes 3-4 | reg_0e0231 |
| `0c81` | State info: running power level | 0c | byte 3, ASCII digit (`liv_pot`) | live_power (Combustion Level sensor), module_info (raw) |
| `0e4e22` | Heating level in use | 0e | bytes 15-16 (level); bytes 3-4 (heating setting) | live_heating (Heating Level sensor) |

## How Sensors Are Updated

The integration reads every value over TCP. It polls every 60 seconds in all modes. A register is queried only when an enabled entity needs it. Climate and Target Temperature read only the set point of the thermostat in use. Local is the main thermostat's filemap register (`12/005a` on Lasian and Jollymec, `12/0069` on Dielle; on a boiler stove, the room thermostat `12/005a`). The selector (`0e/02a2`) is polled only while the **Thermostat in use** select is enabled; otherwise the local thermostat is used. Remote zones are `12/0058` or `12/0059`. A remote zone is read only when the filemap shows it (`
The integration reads every value over TCP. It polls every 60 seconds in all modes. A register is queried only when an enabled entity needs it. Climate and Target Temperature read only the set point of the thermostat in use. Local is the main thermostat's filemap register (`12/005a` on Lasian and Jollymec, `12/0069` on Dielle; on a boiler stove, the room thermostat `12/005a`). The selector (`0e/02a2`) is polled only while the **Thermostat in use** select is enabled; otherwise the local thermostat is used. Remote zones are `12/0058` or `12/0059`. A remote zone is read only when the filemap shows it (`comandi_menu`, `03120058` / `03120059`, `visible`).

## 2WC Protocol

The 4HEAT Lite module exposes a TCP server on port 80. The integration sends JSON-encoded 2WC commands to read sensor registers from the stove's controller board via the module's RS485 bus.

```
Query:    ["2WC","1","0310"]
Response: ["2WC","1","<38 hex chars>"]
```

The 19-byte response contains the stove state, error code, exhaust temperature, room temperature, and other registers.

### Register Map (0310 response)

| Byte(s) | Field | Unit | Notes |
|---------|-------|------|-------|
| 0 | Header | - | Always 0x10 |
| 1 | Error | enum | See `ERROR_KEYS` in const.py |
| 2 | On/Off | flag | 0=off, 1=on (stays 1 during cooldown) |
| 3 | Unknown | - | |
| 4 | Exhaust temp | °C | 1-byte unsigned; always 0 on some stoves, 12/ffff is used instead |
| 5 | State | enum | See `STATE_NAMES` in const.py |
| 6-9 | Unknown | - | |
| 10-11 | Room temp | temp unit | 2-byte big-endian |
| 12-18 | Unknown | - | |

### State Values

| Code | State |
|------|-------|
| 0 | OFF |
| 1 | Check Up |
| 2-4 | Ignition |
| 5 | Run |
| 6 | Modulation |
| 7 | Extinguishing |
| 8 | Safety |
| 9 | Block |
| 10 | Recover Ignition |
| 11 | Standby |
| 13 | Run M |
| 30-34 | Ignition |

### Error Codes

| Code | Error |
|------|-------|
| 0 | None |
| 1 | Safety Thermostat HV1 |
| 2 | Safety PressureSwitch HV2 |
| 3 | Exhaust Temp lowering |
| 4 | Water over Temperature |
| 5 | Exhaust over Temperature |
| 7 | Encoder: No Signal |
| 8 | Encoder: Fan regulation failed |
| 9 | Low boiler pressure |
| 10 | High boiler pressure |
| 11 | Clock reset (power loss) |
| 12-14 | Failed/Ignition error |
| 15 | Lack of Voltage |
| 16-17 | Ignition error |
| 18 | Lack of Voltage |
| 44 | Door error |

### Write Command Format

Write commands use function code `05` followed by the register address and data:

```
["2WC","1","05<register><data>"]
```

Example — set target temperature to 28.8°C:
```
["2WC","1","0512005a0120006401900001000100"]
```

- `05` — write function
- `12005a` — register group 12, address 005a (target temperature)
- `0120` — 28.8°C (0x120 = 288, in 0.1°C units)
- `0064` — min 10.0°C
- `0190` — max 40.0°C
- `0001000100` — trailing register data

On whole-degree stoves a write sends back the whole record last read, with only the value replaced. This is the format the 4HEAT cloud sends:
```
["2WC","1","0512005a0019000a00280000000100000000"]
```
- `12005a0019000a00280000000100000000` — the record of 12/005a as read, with the value set to `0019` (25 °C); `000a` and `0028` are its min and max, 10 and 40 °C

The short frame `0512005a0019000a00280000` (from [issue #2](https://github.com/pafernanr/homeassistant-4heatlite/issues/2)) is echoed by the module, but on a Ferlux it did not reliably reach the board: the panel kept the old value. With the whole record, target 26→25 and power P1→P3→P1 changed on the panel.

The module answers with the updated register, e.g. `["2WC","1","12005a0019000a0028..."]`. A reply carrying the whole register cache holds the old value, so only a single-record reply is published as the new state.

### Room fan setting

The room fan setting of the panel is the register `0e/038c`, found on both Ferlux and Lasian stoves. It is an offset from -7 to +7 on the speed the board picks. It has no Auto. `0e/023f` is the heating setting, not the room fan:
```
0e038c 0005 fff9 0007 00000001038c0000      +5, min -7, max +7
```
Values are two's complement (`fff9` = -7). Writing the whole record with the value replaced changed the panel (+5 → +2).

The **Room Fan** select entity (-7..+7, one option per step) is always created on `0e/038c`, with the range the record reports. It is disabled by default, and so is the Room Fan Power sensor. The register is polled only while one of them is enabled in Home Assistant.

### Combustion and heating settings

- `0e/016c` (Combustion) and `0e/023f` (Heating): the UI max is P03 (`0e/0171`) plus 1 when Auto is enabled, otherwise P03. Auto is off by default. The option "Auto power level supported" (options flow, `auto_supported`) enables it per stove: turn it on only if the stove's panel or app shows Auto (Lasian: on; Jollymec: off). The filemap (`gest_potenze`, `auto` "1" = Auto is the top value) is read only when the option is on. The filemap is downloaded at setup into `config/4heatlite/2ways_<code>_<version>.json` and reused. Heating OFF = the register's min (0).
- A04 (`0e/023c`): when 1, the Heating Level select is not created (and is removed if it existed).
- Sliders stop at max - 1 and are unavailable while the value equals the max (Auto).
- The Combustion and Heating Level selects list the manual steps and Auto (Heating also has Off). Selecting a value sends one command, so 5 to 1 is a single write.
- Verified: both registers write and read back; combustion and heating were restored to the original values after testing.
- The **Combustion Level** sensor (`0c/0081`) is the live output. It follows `0e/016c` while the stove runs and reads 0 when off. It does not follow `0e/023f`.
- The **Heating Level** sensor reads `0e/4e22`. Its value (bytes 3-4) is the heating setting; its last 2 bytes are the level in use. Checked against a Lasian panel: 0 to 5 in Auto and Manual 5. During shutdown it returned the Auto slot (7) while the panel showed 0. The sensor shows the slot with the extinguishing suffix (e.g. `7Ext`, translated with the `common.extinguishing` string).

To look for a register on another stove, read the `0e` group one address at a time (`["2WC","1","030e<address>"]`, read-only), change the setting on the panel, read again and compare. The full procedure is in [REGISTER_INVESTIGATION.md](REGISTER_INVESTIGATION.md).

### Stove type

The stove type is detected from the stove's filemap at setup: **Air**, **Hydro**, or **Air + Hydro**. **Hydro** means the filemap declares a boiler thermostat (`gest_termostati`, e.g. Moretti `030E00C7`). **Air** means it declares the heating setting `0e/023f` or `0e/0231`. Setup stops if the filemap has neither, or if it has no main thermostat (`comandi_term_princ`). Hydro info registers (boiler, flow 1, water pressure and DHW temperatures, `0312fffc`, `0312ffe4`, `0312fffb`, `0312ffe2`) are the ones `comandi_log` declares. The type is stored in the entry as `stove_type` and shown read-only in the options. Only the registers of the detected type are requested. Air registers (combustion, heating, fan, live level, flue, airflow, remote probes, counters) are requested for Air and Air + Hydro. Shared registers (`0310` main block, and the main thermostat set point from `comandi_term_princ`, `12/005a` on Lasian and Jollymec, `12/0069` on Dielle) are requested for every type. Air + Hydro is a stove with both: Dielle is Air, and a Hydro stove shows its room set point and room probe in climate, with its boiler temperature as a separate sensor.

**Default on/off of info sensors.** Each info sensor (`airflow`, boiler, flow 1, DHW, water pressure, buffer, bottom buffer probe, collector, external) takes its default from the filemap `comandi_log` entry `visible_info` of its register (`read_info_defaults` in `filemap.py`). `visible_info: true` means enabled by default; `false` means disabled. Same rule for Air and Hydro. A register missing from the filemap keeps its static default. A disabled sensor is not polled. The default applies only to new entities; existing entities keep their enabled state.

Air registers live in `custom_components/4heatlite/const_air.py`. Hydro registers live in `const_hydro.py`. Shared constants stay in `const.py`.

### Temperature unit

Byte 18 of the 0310 reply (`pos_punto`, the decimal position) sets the scale of every temperature: divisor = 10 ** byte 18. `0` means whole °C (Moretti Hydro, Jollymec), `1` means 0.1 °C (Lasian). Verified on the Lasian (room 17.4 °C at byte 18 = 1, info `12/fff7` agrees) and the Moretti Tecnika (boiler 76 °C at byte 18 = 0, info `12/fffc` agrees). The range of the set point (`12/005a`) is not used. On a Moretti Hydro (Clessidra Idro) `12/005a` is the room set point, `00f5` = 24.5 °C with the panel at 24.5 °C.

The unit applies to 0310 temperatures, info temperatures (boiler, flow 1, buffer, collector, bottom probe, external, room on Hydro, `12/fff7`), remote probes and the target temperature; the climate entity's step and range follow it. On Hydro, the room temperature comes from `12/fff7` because 0310 carries the boiler water temperature. The weekly schedule (H24) still uses 0.1 °C and has not been tested on whole-degree stoves.

### Module quirks

- **Busy answer**: the module sometimes replies `["ERR","1","4"]`. Every query is retried twice, 1.5 s apart. Each group of registers (config, fans, fan setting, heating setting, live power) keeps its last values for two failed polls. After that its entities show Unknown until the module answers again. The sensor block keeps its last data the same way and makes the device unavailable only after that.
- **Whole cache**: a single-register read can come back with the whole register cache (`["2WC","1","1000…","0c81…","12ffff…",…]`). The record that starts with the requested register is picked out of it.
- **One client at a time**: TCP exchanges with the module are serialized inside the integration.
