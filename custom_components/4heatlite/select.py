"""Select platform for 4HEAT Lite: combustion and heating levels, with Auto when the filemap supports it."""

import copy
import logging

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_NAME
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .api import FourHeatLiteApi
from .const import CONF_SCHEDULES, DATA_COORDINATOR, DOMAIN, PROTOCOL_H24
from .coordinator import FourHeatLiteCoordinator
from .schedule_write import (
    deliver_command,
    disable_command,
    entry_command,
    update_proxy_schedule,
)
from .sensor import FourHeatLiteEntity

_LOGGER = logging.getLogger(__name__)

OPTION_AUTO = "auto"


def _format_room_fan(value: int) -> str:
    """Room fan step as shown in the select: +2, -3 or 0."""
    return f"{value:+d}" if value else "0"
OPTION_OFF = "off"


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator: FourHeatLiteCoordinator = hass.data[DOMAIN][entry.entry_id][
        DATA_COORDINATOR
    ]
    api = coordinator.api
    async_add_entities([ActiveScheduleSelect(coordinator, entry.data[CONF_NAME], entry)])
    if not api.has_air:
        return
    entities = [
        CombustionLevelSelect(coordinator, entry.data[CONF_NAME]),
        RoomFanSelect(coordinator, entry.data[CONF_NAME]),
        ThermostatSelect(coordinator, entry.data[CONF_NAME]),
    ]
    if not api.automatic_heating:
        entities.append(HeatingLevelSelect(coordinator, entry.data[CONF_NAME]))
    async_add_entities(entities)


async def _send_option(entity, cmd, option: str) -> None:
    """Send one register write built by the api; raises HomeAssistantError if it fails."""
    await entity.coordinator.async_write(cmd)


class LevelSelect(FourHeatLiteEntity, SelectEntity):
    """A level the stove sets as one record: manual steps, plus Auto (the top value) when supported."""

    _attr_icon = "mdi:fire"
    _data_key: str
    _levels_attr: str
    _command_attr: str
    _unique_suffix: str
    _attr_translation_key: str

    def __init__(self, coordinator, stove_name):
        super().__init__(coordinator, stove_name)
        self._attr_unique_id = f"{stove_name}_{self._unique_suffix}"

    @property
    def available(self) -> bool:
        return super().available and self._limits() is not None

    def _limits(self):
        return getattr(self.coordinator.api, self._levels_attr)()

    def _value_to_option(self, value: int) -> str:
        limits = self._limits()
        if limits is not None and value == limits.auto_value:
            return self._auto_option()
        if limits is not None and limits.low == 0 and value == 0:
            return OPTION_OFF
        return str(value)

    def _auto_option(self) -> str:
        """The translated "auto" option, or "Auto (N)" while the level in use is known."""
        live = (self.coordinator.data or {}).get(self._live_key)
        label = self._limits().auto_label(live)
        return OPTION_AUTO if label == "Auto" else label

    @property
    def options(self) -> list[str]:
        limits = self._limits()
        if limits is None:
            return []
        options = [self._value_to_option(v) for v in limits.manual_levels]
        if limits.auto_value is not None:
            options.append(self._auto_option())
        return options

    @property
    def current_option(self) -> str | None:
        if self.coordinator.data is None:
            return None
        value = self.coordinator.data.get(self._data_key)
        if value is None:
            return None
        return self._value_to_option(value)

    async def async_select_option(self, option: str) -> None:
        if option.lower().startswith(OPTION_AUTO):
            value = self._limits().auto_value
        elif option == OPTION_OFF:
            value = 0
        else:
            value = int(option)
        cmd = getattr(self.coordinator.api, self._command_attr)(value)
        await _send_option(self, cmd, option)


class ActiveScheduleSelect(FourHeatLiteEntity, SelectEntity):
    """The stove schedule: off, or one entry of the stored protocol's list. Selecting it writes to the stove."""

    _attr_icon = "mdi:calendar-clock"
    _attr_translation_key = "active_schedule"

    def __init__(self, coordinator, stove_name, entry: ConfigEntry):
        super().__init__(coordinator, stove_name)
        self._entry = entry
        self._attr_unique_id = f"{stove_name}_active_schedule"

    def _schedules(self) -> dict:
        return self._entry.options.get(CONF_SCHEDULES) or {}

    @staticmethod
    def _entries(schedules: dict) -> list:
        protocol = schedules.get("protocol", PROTOCOL_H24)
        return [e for e in schedules.get(protocol) or [] if isinstance(e, dict)]

    @property
    def options(self) -> list[str]:
        names = [str(e.get("name")) for e in self._entries(self._schedules())]
        return [OPTION_OFF, *names]

    @property
    def current_option(self) -> str:
        active = FourHeatLiteApi.get_active_schedule(self._schedules())
        return str(active[2].get("name")) if active else OPTION_OFF

    async def async_select_option(self, option: str) -> None:
        schedules = copy.deepcopy(self._schedules())
        protocol = schedules.get("protocol", PROTOCOL_H24)
        if option != OPTION_OFF and option not in self.options:
            raise ServiceValidationError(
                translation_domain=DOMAIN,
                translation_key="unknown_schedule",
                translation_placeholders={"schedule": option},
            )
        for entry in self._entries(schedules):
            entry["active"] = option != OPTION_OFF and str(entry.get("name")) == option

        if option == OPTION_OFF:
            cmd = disable_command(schedules)
            new_active = None
        else:
            new_active = FourHeatLiteApi.get_active_schedule(schedules)
            cmd = entry_command(protocol, new_active[2], new_active[1])

        status = await deliver_command(self.hass, self._entry, cmd)
        if status == "rejected":
            raise HomeAssistantError(translation_domain=DOMAIN, translation_key="schedule_rejected")
        if status != "ok":
            raise HomeAssistantError(translation_domain=DOMAIN, translation_key="schedule_send_failed")

        self.hass.config_entries.async_update_entry(
            self._entry, options={**self._entry.options, CONF_SCHEDULES: schedules}
        )
        if new_active is not None:
            update_proxy_schedule(self.hass, self._entry, {**new_active[2], "protocol": protocol})


class RoomFanSelect(FourHeatLiteEntity, SelectEntity):
    """The room fan setting (0e/038c): -7..+7, no Auto."""

    _attr_icon = "mdi:fan"
    _attr_translation_key = "fan_setting"
    _attr_entity_registry_enabled_default = False
    _default_range = (-7, 7)

    def __init__(self, coordinator, stove_name):
        super().__init__(coordinator, stove_name)
        self._attr_unique_id = f"{stove_name}_fan_setting"

    def _range(self) -> tuple[int, int]:
        return self.coordinator.api.fan_setting_range or self._default_range

    @property
    def available(self) -> bool:
        return super().available and self.coordinator.api.fan_setting_range is not None

    @property
    def options(self) -> list[str]:
        low, high = self._range()
        return [_format_room_fan(v) for v in range(low, high + 1)]

    @property
    def current_option(self) -> str | None:
        if self.coordinator.data is None:
            return None
        value = self.coordinator.data.get("fan_setting")
        return None if value is None else _format_room_fan(value)

    async def async_select_option(self, option: str) -> None:
        cmd = self.coordinator.api.build_fan_setting_command(int(option))
        await _send_option(self, cmd, option)


class CombustionLevelSelect(LevelSelect):
    """The combustion setting (0e/016c): 1-steps manual, steps + 1 = Auto."""

    _data_key = "power"
    _live_key = "live_power"
    _levels_attr = "power_levels"
    _command_attr = "build_power_command"
    _unique_suffix = "combustion_setting"
    _attr_translation_key = "combustion_setting"


class HeatingLevelSelect(LevelSelect):
    """The heating setting (0e/023f): OFF (0), 1-steps manual, steps + 1 = Auto."""

    _attr_icon = "mdi:radiator"
    _data_key = "heating_setting"
    _live_key = "live_heating"
    _levels_attr = "heating_levels"
    _command_attr = "build_heating_setting_command"
    _unique_suffix = "heating_setting"
    _attr_translation_key = "heating_setting"


THERMOSTAT_OPTIONS = {0: "off", 1: "local", 2: "remote1", 3: "remote2"}


class ThermostatSelect(FourHeatLiteEntity, SelectEntity):
    """The thermostat in use (0e/02a2): off, local, remote 1 or remote 2.

    Disabled by default. Climate follows this selector.
    """

    _attr_icon = "mdi:thermostat"
    _attr_translation_key = "thermostat"
    _attr_entity_registry_enabled_default = False
    _attr_options = list(THERMOSTAT_OPTIONS.values())

    def __init__(self, coordinator, stove_name):
        super().__init__(coordinator, stove_name)
        self._attr_unique_id = f"{stove_name}_thermostat"

    @property
    def available(self) -> bool:
        return super().available and self.current_option is not None

    @property
    def current_option(self) -> str | None:
        if self.coordinator.data is None:
            return None
        value = self.coordinator.data.get("thermostat")
        return THERMOSTAT_OPTIONS.get(value)

    async def async_select_option(self, option: str) -> None:
        value = next(v for v, name in THERMOSTAT_OPTIONS.items() if name == option)
        cmd = self.coordinator.api.build_thermostat_command(value)
        await _send_option(self, cmd, option)
