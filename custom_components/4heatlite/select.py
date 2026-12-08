"""Select platform for 4HEAT Lite: combustion and heating levels, with Auto when the filemap supports it."""

import logging

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_NAME
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DATA_COORDINATOR, DOMAIN
from .coordinator import FourHeatLiteCoordinator
from .sensor import FourHeatLiteEntity

_LOGGER = logging.getLogger(__name__)

OPTION_AUTO = "auto"
OPTION_OFF = "off"


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator: FourHeatLiteCoordinator = hass.data[DOMAIN][entry.entry_id][
        DATA_COORDINATOR
    ]
    api = coordinator.api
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
    """Send one register write built by the api, then apply the echo or refresh."""
    coordinator = entity.coordinator
    if cmd is None:
        _LOGGER.warning("%s register not read yet: set %s", entity._attr_translation_key, option)
        return
    result = await entity.hass.async_add_executor_job(coordinator.api.send_command, cmd)
    if result is None:
        _LOGGER.warning("TCP command failed: set %s %s", entity._attr_translation_key, option)
        return
    _LOGGER.debug("Set %s to %s via TCP", entity._attr_translation_key, option)
    if not coordinator.apply_echo(result):
        await coordinator.async_request_refresh()


class LevelSelect(FourHeatLiteEntity, SelectEntity):
    """A level the stove sets as one record: manual steps, plus Auto (the top value) when supported."""

    _attr_icon = "mdi:fire"
    _data_key: str
    _range_attr: str
    _steps_attr: str
    _auto_attr: str
    _command_attr: str
    _unique_suffix: str
    _attr_translation_key: str
    # lowest manual value (heating has OFF = 0 below it)
    _manual_low: int = 1

    def __init__(self, coordinator, stove_name):
        super().__init__(coordinator, stove_name)
        self._attr_unique_id = f"{stove_name}_{self._unique_suffix}"

    @property
    def available(self) -> bool:
        api = self.coordinator.api
        return (
            super().available
            and getattr(api, self._range_attr) is not None
            and getattr(api, self._steps_attr) is not None
        )

    def _auto_value(self) -> int | None:
        """Auto is the stored range max (steps + 1), as on the stove."""
        if not getattr(self.coordinator.api, self._auto_attr):
            return None
        return getattr(self.coordinator.api, self._range_attr)[1]

    def _value_to_option(self, value: int) -> str:
        if value == self._auto_value():
            return OPTION_AUTO
        if self._manual_low == 0 and value == 0:
            return OPTION_OFF
        return str(value)

    @property
    def options(self) -> list[str]:
        steps = getattr(self.coordinator.api, self._steps_attr) or 0
        options = [self._value_to_option(v) for v in range(self._manual_low, steps + 1)]
        if self._auto_value() is not None:
            options.append(OPTION_AUTO)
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
        if option == OPTION_AUTO:
            value = self._auto_value()
        elif option == OPTION_OFF:
            value = 0
        else:
            value = int(option)
        cmd = getattr(self.coordinator.api, self._command_attr)(value)
        await _send_option(self, cmd, option)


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
        return [str(v) for v in range(low, high + 1)]

    @property
    def current_option(self) -> str | None:
        if self.coordinator.data is None:
            return None
        value = self.coordinator.data.get("fan_setting")
        return None if value is None else str(value)

    async def async_select_option(self, option: str) -> None:
        cmd = self.coordinator.api.build_fan_setting_command(int(option))
        await _send_option(self, cmd, option)


class CombustionLevelSelect(LevelSelect):
    """The combustion setting (0e/016c): 1-steps manual, steps + 1 = Auto."""

    _data_key = "power"
    _range_attr = "power_range"
    _steps_attr = "power_steps"
    _auto_attr = "combustion_auto"
    _command_attr = "build_power_command"
    _unique_suffix = "combustion_setting"
    _attr_translation_key = "combustion_setting"
    _manual_low = 1


class HeatingLevelSelect(LevelSelect):
    """The heating setting (0e/023f): OFF (0), 1-steps manual, steps + 1 = Auto."""

    _attr_icon = "mdi:radiator"
    _data_key = "heating_setting"
    _range_attr = "heating_setting_range"
    _steps_attr = "heating_steps"
    _auto_attr = "heating_auto"
    _command_attr = "build_heating_setting_command"
    _unique_suffix = "heating_setting"
    _attr_translation_key = "heating_setting"
    _manual_low = 0


THERMOSTAT_OPTIONS = {0: "off", 1: "integrated", 2: "remote1", 3: "remote2"}


class ThermostatSelect(FourHeatLiteEntity, SelectEntity):
    """The thermostat in use (0e/02a2): off, integrated, remote 1 or remote 2.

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
