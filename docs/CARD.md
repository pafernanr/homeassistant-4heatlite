# Schedule card

The integration ships a Lovelace card that shows the stored schedule as a timeline. The window is centered on the current time: a configurable number of hours in the past and in the future. It is loaded automatically, so no Lovelace resource is needed.

## Configuration

```yaml
type: custom:schedule-4heatlite-card
entity: select.<stove>_schedule
title: Stove schedule           # optional
thermostat: local               # local (default), remote1, remote2
hours_past: 12                  # 0 to 48, default 12
hours_future: 12                # 0 to 48, default 12
label_format_past_on: "{start} - {end}\\n{initial} > {final}"   # default shown here
label_format_future_on: "{start} - {end}\\n^{target}"            # default shown here
label_format_past_off: "{start} - {end}\\n{initial} > {final}"   # default shown here
label_format_future_off: "{start} - {end}"                       # default shown here
```

`entity` is the **Schedule** select of the stove. The visual editor sets these options and offers only the thermostats whose temperature sensor is enabled.

## What it shows

- **H24 bands:** colored by state: eco green, normal yellow, warm orange. The label is the past or future format, with the placeholders filled in.
- **Off:** blue, labeled `off`.
- **CCS:** `On` (red) and `Off` (blue) segments.
- The stored YAML is shown, not the stove's live state. The card reloads every minute, and when the Schedule select changes.
- With no active entry the whole line is `off`, with the "No schedule" label.

## Label format

`label_format_past_on` and `label_format_past_off` apply to bands that have started (including the band that contains now). `label_format_future_on` and `label_format_future_off` apply to bands that haven't started yet. The `_on` formats are for heating bands (eco, normal, warm), the `_off` formats for off bands. All four are free text, and the same placeholders apply:

| Placeholder | Value |
|---|---|
| `{initial}` | first room temperature reading in the band |
| `{avg}` | mean of the readings in the band |
| `{final}` | last reading in the band |
| `{target}` | the band's target temperature |
| `{start}` | the band's start time, `HH:MM` |
| `{end}` | the band's end time, `HH:MM` |

- A placeholder with no value renders as an empty string. Off bands have readings too, so `{initial}`, `{avg}`, and `{final}` work there. Only `{target}` is empty for off bands.
- `\n` starts a new line inside the band. The bar grows to fit the lines.
- Brackets and other text are literal.

The label format is the only control for what is shown inside a band.

## Thermostat

`thermostat` picks the room temperature sensor used for the readings: Local (the stove's room probe), Remote 1, or Remote 2. The remote choices are offered only when their sensor is enabled in Home Assistant.

## Window

`hours_past` and `hours_future` are integers from 0 to 48. Past and future are independent, so `hours_past: 12` with `hours_future: 24` shows 36 hours and centers the line on the current time at one third.

## Data

The card calls the websocket command `4heatlite/schedule` with the select entity id, the thermostat, and the window. The command reads the stored schedules from the config entry and the room temperature history from the recorder. It does not contact the stove.

The recorder must keep the chosen temperature sensor. Without its history, bands have no readings, and the label shows the target only.
