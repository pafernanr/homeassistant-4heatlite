"""Schedule timeline card: serves the card JS and a read-only websocket command with the stored schedule."""

import json
from datetime import timedelta
from pathlib import Path

import voluptuous as vol

from homeassistant.components import websocket_api
from homeassistant.components.frontend import add_extra_js_url
from homeassistant.components.http import StaticPathConfig
from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.history import state_changes_during_period
from homeassistant.const import CONF_NAME
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.translation import async_get_translations
from homeassistant.util import dt as dt_util

from .api import FourHeatLiteApi
from .const import CONF_SCHEDULES, DOMAIN, PROTOCOL_H24

CARD_URL = f"/{DOMAIN}/schedule-card.js"
CARD_DIR = Path(__file__).parent / "www"
CARD_LABELS_CATEGORY = "common"
DEFAULT_WINDOW = timedelta(hours=12)
MAX_WINDOW = timedelta(hours=96)
# Card thermostat choice -> room temperature sensor (unique_id suffix after the stove name).
THERMOSTAT_SENSORS = {
    "local": "room_temp",
    "remote1": "remote_room_temp",
    "remote2": "remote_room_temp_2",
}


def _version() -> str:
    manifest = Path(__file__).parent / "manifest.json"
    return json.loads(manifest.read_text(encoding="utf-8")).get("version", "")


def card_payload(schedules: dict, labels: dict) -> dict:
    """Active entry as per-day segments {from, to, state} for the card."""
    result = {"protocol": None, "name": None, "temperatures": {}, "days": {}, "labels": labels}
    active = FourHeatLiteApi.get_active_schedule(schedules)
    if active is None:
        return result
    protocol, _, entry = active
    result["protocol"] = protocol
    result["name"] = entry.get("name")
    days: dict[str, list] = result["days"]

    if protocol == PROTOCOL_H24:
        result["temperatures"] = entry.get("temperatures") or {}
        for slot in entry.get("slots") or []:
            for day in slot.get("days") or []:
                days.setdefault(day, []).append(
                    {"from": slot["from"], "to": slot["to"], "state": slot.get("band")}
                )
    else:
        per_day = FourHeatLiteApi.ccs_slots_by_day(entry)
        for day, slots in per_day.items():
            for slot in slots:
                if isinstance(slot, dict) and slot.get("active", True):
                    days.setdefault(day, []).append(
                        {"from": slot["from"], "to": slot["to"], "state": "on"}
                    )
    return result


def _sensor_entity_id(hass: HomeAssistant, entry, thermostat: str) -> str | None:
    """Entity id of a room temperature sensor, or None when it is missing or disabled."""
    registry = er.async_get(hass)
    entity_id = registry.async_get_entity_id(
        "sensor", DOMAIN, f"{entry.data[CONF_NAME]}_{THERMOSTAT_SENSORS[thermostat]}"
    )
    if entity_id is None or registry.async_get(entity_id).disabled:
        return None
    return entity_id


def _available_thermostats(hass: HomeAssistant, entry) -> list[str]:
    return [key for key in THERMOSTAT_SENSORS if _sensor_entity_id(hass, entry, key)]


async def _room_readings(hass: HomeAssistant, entity_id: str | None, start, end) -> list:
    """Temperature readings [epoch_ms, value] from the recorder, sorted by time."""
    if entity_id is None:
        return []
    states = await get_instance(hass).async_add_executor_job(
        lambda: state_changes_during_period(
            hass, start, end, entity_id, include_start_time_state=True, no_attributes=True
        )
    )
    readings = []
    for state in states.get(entity_id, []):
        try:
            value = float(state.state)
        except ValueError:
            continue
        readings.append([int(state.last_changed.timestamp() * 1000), value])
    readings.sort()
    return readings


async def _card_labels(hass: HomeAssistant) -> dict:
    """Translated card strings, keyed without the component prefix."""
    translations = await async_get_translations(
        hass, hass.config.language, CARD_LABELS_CATEGORY, {DOMAIN}
    )
    prefix = f"component.{DOMAIN}.{CARD_LABELS_CATEGORY}."
    return {key[len(prefix):]: value for key, value in translations.items() if key.startswith(prefix)}


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/card_labels"})
@websocket_api.async_response
async def ws_card_labels(hass: HomeAssistant, connection, msg):
    """Translated card strings for the card and its editor."""
    connection.send_result(msg["id"], await _card_labels(hass))


@websocket_api.websocket_command({
    vol.Required("type"): f"{DOMAIN}/schedule",
    vol.Required("entity_id"): cv.entity_id,
    vol.Optional("sensor", default="local"): vol.In(list(THERMOSTAT_SENSORS)),
    vol.Optional("start"): vol.Coerce(int),
    vol.Optional("end"): vol.Coerce(int),
})
@websocket_api.async_response
async def ws_schedule(hass: HomeAssistant, connection, msg):
    """Stored schedule of the config entry that owns the given schedule entity, plus room readings."""
    entity = er.async_get(hass).async_get(msg["entity_id"])
    entry = hass.config_entries.async_get_entry(entity.config_entry_id) if entity else None
    if entry is None or entry.domain != DOMAIN:
        connection.send_error(msg["id"], "not_found", "Not a 4HEAT Lite schedule entity")
        return

    now = dt_util.utcnow()
    end = dt_util.utc_from_timestamp(msg["end"] / 1000) if "end" in msg else now + DEFAULT_WINDOW
    start = dt_util.utc_from_timestamp(msg["start"] / 1000) if "start" in msg else now - DEFAULT_WINDOW
    if end <= start or end - start > MAX_WINDOW:
        connection.send_error(msg["id"], "invalid_window", "Window must be positive and at most 96 h")
        return

    labels = await _card_labels(hass)
    schedules = entry.options.get(CONF_SCHEDULES) or {}
    payload = card_payload(schedules, labels)
    payload["thermostats"] = _available_thermostats(hass, entry)
    payload["readings"] = await _room_readings(
        hass, _sensor_entity_id(hass, entry, msg["sensor"]), start, end
    )
    connection.send_result(msg["id"], payload)


async def async_register_card(hass: HomeAssistant) -> None:
    """Serve the card JS, load it on every page and register the websocket commands."""
    if hass.data.get(f"{DOMAIN}_card_registered"):
        return
    hass.data[f"{DOMAIN}_card_registered"] = True
    await hass.http.async_register_static_paths(
        [StaticPathConfig(CARD_URL, str(CARD_DIR / "schedule-card.js"), cache_headers=False)]
    )
    add_extra_js_url(hass, f"{CARD_URL}?v={await hass.async_add_executor_job(_version)}")
    websocket_api.async_register_command(hass, ws_schedule)
    websocket_api.async_register_command(hass, ws_card_labels)
