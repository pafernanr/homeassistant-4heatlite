"""The 4HEAT Lite integration."""

import logging
import socket

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_NAME, Platform
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.exceptions import ConfigEntryError, ConfigEntryNotReady, HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_registry as er

from .api import FourHeatLiteApi
from .const_air import DEFAULT_FAN_REGISTER
from .const_hydro import HYDRO_REGISTERS
from .filemap import (
    FilemapError,
    async_load_filemap,
    read_auto_support,
    read_info_defaults,
    read_log_registers,
    read_main_thermostat,
    read_remote_visible,
    read_room_thermostat,
    read_stove_type,
)
from .const import (
    CONF_ACTIVE_SCHEDULE,
    CONF_CACHED_SCHEDULE,
    CONF_CACHED_SCHEDULES,
    CONF_DEVICE_ID,
    CONF_STOVE_TYPE,
    CONF_HEATING_MAX,
    CONF_HEATING_MIN,
    CONF_POWER_MAX,
    CONF_POWER_MIN,
    CONF_MODULE_ADDRESS,
    CONF_PROXY_MODE,
    CONF_AUTO_SUPPORTED,
    CONF_SCHEDULE_ENABLED,
    DATA_COORDINATOR,
    DOMAIN,
    NUM_SCHEDULE_SLOTS,
    PROTOCOL_CCS,
    PROTOCOL_H24,
    PROXY_MODE_DIRECT,
    PROXY_MODE_KEEPALIVE,
    PROXY_MODE_LOCAL,
    PROXY_STATE,
    SCHEDULE_PROTOCOLS,
    SERVICE_GET_SCHEDULE,
    SERVICE_SET_SCHEDULE,
)
from .coordinator import FourHeatLiteCoordinator
from .schedule_card import async_register_card
from .discovery import discover_module_by_id
from .proxy import (
    ProxyDiagView,
    StoveCommandsView,
    StoveCronView,
    StoveRegisterView,
    StoveStoreView,
    StoveTimeAlignView,
    enqueue_command,
)

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [Platform.SENSOR, Platform.BINARY_SENSOR, Platform.CLIMATE]
DATA_PLATFORMS = "platforms"
# Register groups the coordinator polls, and the entities that need them:
# (platform domain, unique id suffix, enabled by default). Polled only while one is enabled.
POLL_GROUP_ENTITIES = {
    # Thermostat selector (0e/02a2): polled only while the select is enabled.
    "thermostat": (("select", "thermostat", False),),
    # Set point of the main thermostat (filemap). Climate and its sensor need it.
    "target": (("climate", "climate", True), ("sensor", "target_temp", True)),
    # Temperature unit, from the local set point range: needed to decode temperatures.
    "unit": (
        ("sensor", "room_temp", True),
        ("sensor", "remote_room_temp", False),
        ("sensor", "remote_room_temp_2", False),
    ),
    "sensors": (
        ("climate", "climate", True),
        ("sensor", "state", True),
        ("sensor", "error", True),
        ("sensor", "exhaust_temp", True),
        ("sensor", "room_temp", True),
        ("binary_sensor", "running", True),
    ),
    "climate": (("climate", "climate", True),),
    "power": (("select", "combustion_setting", True), ("climate", "climate", True)),
    "fans": (
        ("number", "ducted_fan_1_setting", False),
        ("number", "ducted_fan_2_setting", False),
        ("sensor", "ducted_fan_1", False),
        ("sensor", "ducted_fan_2", False),
    ),
    # Hydro info registers from the filemap: polled only when one of these sensors is enabled.
    # Climate shows the boiler temperature when the main thermostat is a boiler.
    "hydro": (
        ("climate", "climate", True),
        ("sensor", "boiler_temp", False),
        ("sensor", "flow_temp_1", False),
        ("sensor", "water_pressure", False),
    ),
    # DHW register is kept apart: stoves without a DHW circuit can stop answering when it is read.
    "dhw": (("sensor", "dhw_temp", False),),
    # Buffer tank and outdoor info registers (filemap comandi_log), read only while enabled.
    "buffer": (
        ("sensor", "buffer_temp", False),
        ("sensor", "bottom_buffer_temp", False),
        ("sensor", "collector_temp", False),
        ("sensor", "external_temp", False),
    ),
    "fan_setting": (
        ("select", "fan_setting", False),
        ("sensor", "heating_fan_power", False),
    ),
    "heating_setting": (("select", "heating_setting", True),),
    "live_power": (("sensor", "power_level", True),),
    "remote1_probe": (("sensor", "remote_room_temp", False),),
    "remote2_probe": (("sensor", "remote_room_temp_2", False),),
}
# Probe group -> remote zone. A probe is polled only when the filemap shows its zone.
REMOTE_PROBE_GROUPS = {"remote1_probe": "remote1", "remote2_probe": "remote2"}
# Info sensor key -> record prefix in the filemap comandi_log. Sets the default on/off of each sensor.
# Room (Hydro) is excluded: the room sensor keeps its own default.
INFO_SENSOR_RECORDS = {
    key: record for key, (_, record, _) in HYDRO_REGISTERS.items() if key != "room_temp"
} | {"airflow": "12ffed"}


async def _async_resolve_host(hass: HomeAssistant, host: str) -> str:
    """Resolve a hostname to its IPv4 address. Returns the original host on failure."""
    try:
        result = await hass.async_add_executor_job(
            socket.getaddrinfo, host, None, socket.AF_INET, socket.SOCK_STREAM
        )
        if result:
            return result[0][4][0]
    except OSError:
        pass
    return host


def _remove_stale_entities(hass: HomeAssistant, entry: ConfigEntry, api) -> None:
    """Drop registry entries left by the old switch and number controls, and the heating level when A04 hides it."""
    stove_name = entry.data[CONF_NAME]
    stale = [
        ("switch", f"{stove_name}_combustion_auto"),
        ("switch", f"{stove_name}_heating_auto"),
        ("number", f"{stove_name}_combustion_setting"),
        ("number", f"{stove_name}_heating_setting"),
        ("number", f"{stove_name}_fan_setting"),
        ("climate", f"{stove_name}_climate_remote_1"),
        ("climate", f"{stove_name}_climate_remote_2"),
        ("binary_sensor", f"{stove_name}_error_active"),
    ]
    if api.automatic_heating:
        stale.append(("select", f"{stove_name}_heating_setting"))
    registry = er.async_get(hass)
    for domain, unique_id in stale:
        entity_id = registry.async_get_entity_id(domain, DOMAIN, unique_id)
        if entity_id:
            registry.async_remove(entity_id)


def _wanted_poll_groups(hass: HomeAssistant, entry: ConfigEntry, api) -> set[str]:
    """Register groups that an enabled entity needs. Disabled entities are not polled.

    An entity missing from the registry yet takes its default (ducted fans are off by default).
    A remote probe is not polled when the filemap does not show its zone.
    """
    registry = er.async_get(hass)
    stove_name = entry.data[CONF_NAME]
    wanted: set[str] = set()
    for group, entities in POLL_GROUP_ENTITIES.items():
        zone = REMOTE_PROBE_GROUPS.get(group)
        if zone and not api.remote_visible.get(zone):
            continue
        for domain, suffix, default_enabled in entities:
            if group == "heating_setting" and api.automatic_heating:
                continue
            entity_id = registry.async_get_entity_id(domain, DOMAIN, f"{stove_name}_{suffix}")
            if entity_id:
                enabled = registry.async_get(entity_id).disabled_by is None
            else:
                enabled = api.info_defaults.get(suffix, default_enabled)
            if enabled:
                wanted.add(group)
                break
    return wanted


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    """Set up the schedule card (JS, websocket command) once for the integration."""
    await async_register_card(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up 4HEAT Lite from a config entry."""
    proxy_mode = entry.options.get(CONF_PROXY_MODE, PROXY_MODE_DIRECT)
    device_id = entry.data.get(CONF_DEVICE_ID, "")
    stored_host = entry.data[CONF_HOST]

    if device_id:
        fresh_ip = await hass.async_add_executor_job(
            discover_module_by_id, device_id
        )
        if fresh_ip:
            host = fresh_ip
            if fresh_ip != stored_host:
                hass.config_entries.async_update_entry(
                    entry, data={**entry.data, CONF_HOST: fresh_ip}
                )
                _LOGGER.info(
                    "Device %s IP changed: %s -> %s", device_id, stored_host, fresh_ip
                )
        else:
            host = await _async_resolve_host(hass, stored_host)
    else:
        host = await _async_resolve_host(hass, stored_host)

    coordinator = FourHeatLiteCoordinator(hass, host)
    api = coordinator.api
    api.fan_register = DEFAULT_FAN_REGISTER
    info = await hass.async_add_executor_job(api.query_product_info)
    if not info:
        raise ConfigEntryNotReady("Could not read the product code from the stove")
    try:
        filemap = await async_load_filemap(hass, info["product_code"], info["product_version"])
    except FilemapError as err:
        raise ConfigEntryNotReady(str(err)) from err
    stove_type = read_stove_type(filemap)
    if stove_type is None:
        raise ConfigEntryError("The stove filemap shows neither Air nor Hydro registers")
    main_thermostat = read_main_thermostat(filemap)
    if main_thermostat is None:
        raise ConfigEntryError("The stove filemap declares no main thermostat")
    if entry.data.get(CONF_STOVE_TYPE) != stove_type:
        hass.config_entries.async_update_entry(
            entry, data={**entry.data, CONF_STOVE_TYPE: stove_type}
        )
    api.set_stove_type(stove_type)
    api.set_main_thermostat(*main_thermostat, read_room_thermostat(filemap))
    # The temperature scale (0310 byte 18) is needed before the first temperature decode.
    await hass.async_add_executor_job(api.query_sensors)
    api.log_registers = read_log_registers(filemap)
    api.info_defaults = read_info_defaults(filemap, INFO_SENSOR_RECORDS)
    if api.has_air:
        support, comando = read_auto_support(filemap)
        auto_on = entry.options.get(CONF_AUTO_SUPPORTED, False)
        api.combustion_auto = auto_on and support["combustion"]
        api.heating_auto = auto_on and support["heating"]
        api.comando_auto = comando
        api.remote_visible = read_remote_visible(filemap)
        # Read once. A stove that does not answer keeps the defaults: steps follow the power range.
        steps = await hass.async_add_executor_job(api.query_steps)
        automatic_heating = await hass.async_add_executor_job(api.query_automatic_heating)
        if steps is None or automatic_heating is None:
            _LOGGER.info(
                "Stove did not answer manual steps (0e/0171) or heating mode (0e/023c): using defaults"
            )
        _remove_stale_entities(hass, entry, api)
    if api.has_air:
        if CONF_POWER_MIN not in entry.data:
            power_range = await hass.async_add_executor_job(api.query_power_range)
            heating_range = await hass.async_add_executor_job(api.query_heating_range)
            if not power_range or not heating_range:
                raise ConfigEntryNotReady("Could not read the power ranges from the stove")
            hass.config_entries.async_update_entry(
                entry,
                data={
                    **entry.data,
                    CONF_POWER_MIN: power_range[0],
                    CONF_POWER_MAX: power_range[1],
                    CONF_HEATING_MIN: heating_range[0],
                    CONF_HEATING_MAX: heating_range[1],
                },
            )
        api.power_range = (entry.data[CONF_POWER_MIN], entry.data[CONF_POWER_MAX])
        api.heating_setting_range = (
            entry.data[CONF_HEATING_MIN],
            entry.data[CONF_HEATING_MAX],
        )
    _LOGGER.info("Stove type: %s", entry.data[CONF_STOVE_TYPE])

    hass.data.setdefault(DOMAIN, {})

    coordinator.set_proxy_mode(proxy_mode in (PROXY_MODE_LOCAL, PROXY_MODE_KEEPALIVE))


    proxy_state = hass.data[DOMAIN].get(PROXY_STATE)
    if proxy_state is None:
        proxy_state = {"devices": {}, "hosts": {}, "pending": {}, "hass": hass}
        hass.data[DOMAIN][PROXY_STATE] = proxy_state

    module_address = entry.options.get(CONF_MODULE_ADDRESS, "") or host

    device_entry = {
        "coordinator": coordinator,
        "proxy_mode": proxy_mode,
        "host": host,
        "module_address": module_address,
        "entry_id": entry.entry_id,
        "device_key": entry.data.get("device_key", ""),
    }

    if device_id:
        proxy_state["devices"][device_id] = device_entry
        proxy_state["hosts"][host] = device_id
    else:
        proxy_state["pending"][entry.entry_id] = device_entry

    if not proxy_state.get("_views_registered"):
        hass.http.register_view(StoveRegisterView(proxy_state))
        hass.http.register_view(StoveCommandsView(proxy_state))
        hass.http.register_view(StoveStoreView(proxy_state))
        hass.http.register_view(StoveCronView(proxy_state))
        hass.http.register_view(StoveTimeAlignView(proxy_state))
        hass.http.register_view(ProxyDiagView(proxy_state))
        proxy_state["_views_registered"] = True

    if not hass.data[DOMAIN].get("_services_registered"):
        _register_services(hass)
        hass.data[DOMAIN]["_services_registered"] = True

    entry_data = {
        DATA_COORDINATOR: coordinator,
    }

    platforms = list(PLATFORMS) + [Platform.NUMBER, Platform.SELECT]
    entry_data[DATA_PLATFORMS] = platforms

    hass.data[DOMAIN][entry.entry_id] = entry_data

    coordinator.wanted_groups = _wanted_poll_groups(hass, entry, coordinator.api)
    await coordinator.async_config_entry_first_refresh()
    await hass.config_entries.async_forward_entry_setups(entry, platforms)

    entry.async_on_unload(entry.add_update_listener(_async_update_listener))

    return True


def _resolve_entry(hass: HomeAssistant, config_entry_id: str | None = None):
    """Find entry data and device entry for a service call."""
    domain_data = hass.data.get(DOMAIN, {})
    proxy_state = domain_data.get(PROXY_STATE, {})

    if config_entry_id:
        entry_data = domain_data.get(config_entry_id)
        if not entry_data:
            raise HomeAssistantError(f"Config entry {config_entry_id} not found")
    else:
        entries = {
            k: v for k, v in domain_data.items()
            if k not in (PROXY_STATE, "_services_registered") and isinstance(v, dict)
        }
        if len(entries) == 1:
            config_entry_id, entry_data = next(iter(entries.items()))
        elif not entries:
            raise HomeAssistantError("No 4HEAT Lite stoves configured")
        else:
            raise HomeAssistantError(
                "Multiple stoves configured — specify config_entry_id"
            )

    device_entry = None
    for dev in proxy_state.get("devices", {}).values():
        if dev.get("entry_id") == config_entry_id:
            device_entry = dev
            break

    return entry_data, device_entry


def _register_services(hass: HomeAssistant) -> None:
    """Register get_schedule and set_schedule services."""

    async def async_get_schedule(call: ServiceCall):
        entry_data, device_entry = _resolve_entry(
            hass, call.data.get("config_entry_id")
        )

        schedule = None
        coordinator = entry_data.get(DATA_COORDINATOR)
        if coordinator:
            schedule = await hass.async_add_executor_job(
                coordinator.api.query_schedule
            )
        if schedule is not None and device_entry is not None:
            device_entry["last_schedule"] = schedule
        if schedule is None and device_entry:
            schedule = device_entry.get("last_schedule")

        if schedule is None:
            raise HomeAssistantError(
                "Failed to read schedule from module: no reply, or unsupported "
                "or malformed response"
            )

        return schedule

    async def async_set_schedule(call: ServiceCall):
        entry_data, device_entry = _resolve_entry(
            hass, call.data.get("config_entry_id")
        )

        schedule = call.data["schedule"]
        protocol = call.data["protocol"]
        if protocol == PROTOCOL_CCS:
            error = FourHeatLiteApi.validate_ccs_schedule(schedule)
        else:
            error = FourHeatLiteApi.validate_schedule(schedule)
        if error:
            raise HomeAssistantError(f"Invalid schedule: {error}")

        if protocol == PROTOCOL_CCS:
            cmd = FourHeatLiteApi.build_ccs_command(schedule)
        else:
            cmd = FourHeatLiteApi.build_schedule_command(
                schedule, call.data.get("program_index", 0)
            )
        coordinator = entry_data.get(DATA_COORDINATOR)

        tcp_ok = False
        if coordinator:
            result = await hass.async_add_executor_job(
                coordinator.api.send_command, cmd
            )
            if FourHeatLiteApi.is_command_rejected(result):
                raise HomeAssistantError(
                    f"The stove rejected the {protocol.upper()} schedule (the "
                    "protocol may be unsupported). The previous schedule was kept."
                )
            if result and len(result) >= 3 and str(result[2]) == "OK":
                tcp_ok = True

        proxy_state = hass.data[DOMAIN].get(PROXY_STATE, {})
        device_id = None
        for did, dev in proxy_state.get("devices", {}).items():
            if dev is device_entry:
                device_id = did
                break

        if device_id:
            enqueue_command(proxy_state, device_id, cmd)

        if not tcp_ok and not device_id:
            raise HomeAssistantError(
                "Failed to deliver schedule: no TCP and no proxy queue"
            )

        if device_entry:
            device_entry["last_schedule"] = {**schedule, "protocol": protocol}

    hass.services.async_register(
        DOMAIN,
        SERVICE_GET_SCHEDULE,
        async_get_schedule,
        schema=vol.Schema({
            vol.Optional("config_entry_id"): cv.string,
        }),
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_SET_SCHEDULE,
        async_set_schedule,
        schema=vol.Schema({
            vol.Optional("config_entry_id"): cv.string,
            vol.Required("schedule"): dict,
            vol.Optional("protocol", default=PROTOCOL_H24): vol.In(
                SCHEDULE_PROTOCOLS
            ),
            vol.Optional("program_index", default=0): vol.All(
                int, vol.Range(min=0, max=NUM_SCHEDULE_SLOTS - 1)
            ),
        }),
    )


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Migrate config entry to current version."""
    if entry.version == 1:
        options = dict(entry.options)
        old_mode = options.get(CONF_PROXY_MODE, PROXY_MODE_LOCAL)
        if old_mode == "cloud_sync":
            options[CONF_PROXY_MODE] = PROXY_MODE_DIRECT
        data = dict(entry.data)
        hass.config_entries.async_update_entry(
            entry, data=data, options=options, version=2
        )
        _LOGGER.info("Migrated config entry %s to version 2", entry.entry_id)

    if entry.version == 2:
        options = dict(entry.options)
        old_enabled = options.pop(CONF_SCHEDULE_ENABLED, True)
        old_schedule = options.pop(CONF_CACHED_SCHEDULE, None)
        options[CONF_ACTIVE_SCHEDULE] = 0 if old_enabled else None
        options[CONF_CACHED_SCHEDULES] = [
            old_schedule, None, None
        ]
        hass.config_entries.async_update_entry(
            entry, options=options, version=3
        )
        _LOGGER.info("Migrated config entry %s to version 3", entry.entry_id)

    if entry.version == 3:
        options = dict(entry.options)
        old_schedules = options.get(CONF_CACHED_SCHEDULES, [None] * 3)
        old_active = options.get(CONF_ACTIVE_SCHEDULE)
        new_schedules = []
        for i, sched in enumerate(old_schedules):
            if sched is None:
                sched = {"temperatures": {"eco": 18, "normal": 21, "warm": 23}, "slots": []}
            sched = dict(sched)
            sched["name"] = f"Schedule {i + 1}"
            sched["active"] = old_active == i
            new_schedules.append(sched)
        options[CONF_CACHED_SCHEDULES] = new_schedules
        options[CONF_ACTIVE_SCHEDULE] = old_active
        hass.config_entries.async_update_entry(
            entry, options=options, version=4
        )
        _LOGGER.info("Migrated config entry %s to version 4", entry.entry_id)

    if entry.version == 4:
        data = dict(entry.data)
        host = data.get(CONF_HOST, "")
        resolved = await _async_resolve_host(hass, host)
        data[CONF_HOST] = resolved
        hass.config_entries.async_update_entry(
            entry, data=data, version=5
        )
        _LOGGER.info("Migrated config entry %s to version 5", entry.entry_id)

    return True


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Handle options update."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    entry_data = hass.data[DOMAIN].get(entry.entry_id, {})

    platforms = entry_data.get(DATA_PLATFORMS, PLATFORMS)
    unload_ok = await hass.config_entries.async_unload_platforms(entry, platforms)

    if unload_ok:
        proxy_state = hass.data[DOMAIN].get(PROXY_STATE)
        if proxy_state:
            proxy_state["pending"].pop(entry.entry_id, None)

            remove_ids = [
                did
                for did, d in proxy_state["devices"].items()
                if d.get("entry_id") == entry.entry_id
            ]
            for did in remove_ids:
                proxy_state["devices"].pop(did, None)

            remove_hosts = [
                h for h, did in proxy_state["hosts"].items() if did in remove_ids
            ]
            for h in remove_hosts:
                proxy_state["hosts"].pop(h, None)

        hass.data[DOMAIN].pop(entry.entry_id, None)

        remaining = [
            k for k in hass.data[DOMAIN]
            if k not in (PROXY_STATE, "_services_registered")
        ]
        if not remaining and hass.data[DOMAIN].get("_services_registered"):
            hass.services.async_remove(DOMAIN, SERVICE_GET_SCHEDULE)
            hass.services.async_remove(DOMAIN, SERVICE_SET_SCHEDULE)
            hass.data[DOMAIN].pop("_services_registered", None)

    return unload_ok
