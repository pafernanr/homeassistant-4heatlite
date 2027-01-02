"""Climate platform for 4HEAT Lite."""

import logging

from homeassistant.components.climate import (
    ClimateEntity,
    ClimateEntityFeature,
    HVACAction,
    HVACMode,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_NAME, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api import FourHeatLiteApi
from .const import DATA_COORDINATOR, DOMAIN
from .const_air import THERMOSTAT_TARGET_KEYS
from .coordinator import FourHeatLiteCoordinator

_LOGGER = logging.getLogger(__name__)

PRESET_AUTO = "Auto"

HEATING_STATES = {5, 6, 13}
PREHEATING_STATES = {1, 2, 3, 4, 10, 30, 31, 32, 33, 34}


def _auto_key(label: str) -> str:
    """Translation key for an Auto label: "auto", or "auto_N" while the level in use is known."""
    if label == PRESET_AUTO:
        return "auto"
    return "auto_" + label.split("(")[-1].rstrip(")")


def _room_fan_key(value: int) -> str:
    """Translation key for a room fan step: room_fan_p2, room_fan_m3 or room_fan_0."""
    if value == 0:
        return "room_fan_0"
    return f"room_fan_{'p' if value > 0 else 'm'}{abs(value)}"


def _room_fan_value(key: str) -> int:
    suffix = key.removeprefix("room_fan_")
    if suffix == "0":
        return 0
    return (-1 if suffix[0] == "m" else 1) * int(suffix[1:])


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator: FourHeatLiteCoordinator = hass.data[DOMAIN][entry.entry_id][
        DATA_COORDINATOR
    ]
    name = entry.data[CONF_NAME]
    async_add_entities([StoveClimate(coordinator, name)])


class StoveClimate(CoordinatorEntity, ClimateEntity):
    _attr_has_entity_name = True
    _attr_native_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_hvac_modes = [HVACMode.OFF, HVACMode.HEAT]

    def __init__(self, coordinator: FourHeatLiteCoordinator, stove_name: str):
        super().__init__(coordinator)
        self._stove_name = stove_name
        self._attr_translation_key = "climate"
        self._attr_unique_id = f"{stove_name}_climate"

    @property
    def supported_features(self):
        features = (
            ClimateEntityFeature.PRESET_MODE
            | ClimateEntityFeature.TURN_ON
            | ClimateEntityFeature.TURN_OFF
        )
        # A boiler main thermostat has no set point to write: on a boiler stove the room set point is used.
        if self.coordinator.api.temp_register is not None:
            features |= ClimateEntityFeature.TARGET_TEMPERATURE
        if self._has_heating_level():
            features |= ClimateEntityFeature.FAN_MODE
        if self._has_room_fan():
            features |= ClimateEntityFeature.SWING_MODE
        return features

    def _select_enabled(self, suffix: str, default: bool) -> bool:
        registry = er.async_get(self.hass)
        entity_id = registry.async_get_entity_id("select", DOMAIN, f"{self._stove_name}_{suffix}")
        if entity_id is None:
            return default
        return registry.async_get(entity_id).disabled_by is None

    # Heating level and room fan are offered while their select entity is enabled.
    # The card has no slot of its own for them: they use fan mode and swing mode.
    def _has_heating_level(self) -> bool:
        api = self.coordinator.api
        return (
            api.has_air
            and not api.automatic_heating
            and api.heating_levels() is not None
            and self._select_enabled("heating_setting", True)
        )

    def _has_room_fan(self) -> bool:
        api = self.coordinator.api
        return (
            api.has_air
            and api.fan_setting_range is not None
            and self._select_enabled("fan_setting", False)
        )

    def _auto_label(self, limits, live_key: str) -> str:
        return limits.auto_label((self.coordinator.data or {}).get(live_key))

    def _heating_mode(self, value: int, limits) -> str:
        if value == limits.auto_value:
            return _auto_key(self._auto_label(limits, "live_heating"))
        if value == 0:
            return "off"
        return str(value)

    @property
    def fan_modes(self):
        limits = self.coordinator.api.heating_levels()
        if limits is None:
            return []
        modes = [self._heating_mode(v, limits) for v in limits.manual_levels]
        if limits.auto_value is not None:
            modes.append(self._heating_mode(limits.auto_value, limits))
        return modes

    @property
    def fan_mode(self):
        limits = self.coordinator.api.heating_levels()
        value = (self.coordinator.data or {}).get("heating_setting")
        if limits is None or value is None:
            return None
        return self._heating_mode(value, limits)

    async def async_set_fan_mode(self, fan_mode: str) -> None:
        api = self.coordinator.api
        if fan_mode.lower().startswith("auto"):
            value = api.heating_levels().auto_value
        elif fan_mode == "off":
            value = 0
        else:
            value = int(fan_mode)
        await self.coordinator.async_write(api.build_heating_setting_command(value))

    @property
    def swing_modes(self):
        if self.coordinator.api.fan_setting_range is None:
            return []
        low, high = self.coordinator.api.fan_setting_range
        return [_room_fan_key(v) for v in range(low, high + 1)]

    @property
    def swing_mode(self):
        value = (self.coordinator.data or {}).get("fan_setting")
        return None if value is None else _room_fan_key(value)

    async def async_set_swing_mode(self, swing_mode: str) -> None:
        cmd = self.coordinator.api.build_fan_setting_command(_room_fan_value(swing_mode))
        await self.coordinator.async_write(cmd)

    @property
    def device_info(self):
        return {
            "identifiers": {(DOMAIN, self._stove_name)},
            "name": self._stove_name,
            "manufacturer": "4HEAT",
            "model": "Lite",
        }

    # Step and range follow what the stove reports: whole °C or 0.1 °C.
    # Power presets are the manual levels, plus Auto when enabled.
    @property
    def target_temperature_step(self):
        return 1.0 if self.coordinator.api.setpoint_divisor == 1 else 0.1

    @property
    def min_temp(self):
        api = self.coordinator.api
        return api.temp_range[0] / api.setpoint_divisor if api.temp_range else 10.0

    @property
    def max_temp(self):
        api = self.coordinator.api
        return api.temp_range[1] / api.setpoint_divisor if api.temp_range else 40.0

    @property
    def preset_modes(self):
        limits = self.coordinator.api.power_levels()
        if limits is None:
            return []
        modes = [f"power_{level}" for level in limits.manual_levels]
        if limits.auto_value is not None:
            modes.append(_auto_key(self._auto_label(limits, "live_power")))
        return modes

    @property
    def native_current_temperature(self):
        if self.coordinator.data is None:
            return None
        return self.coordinator.data.get(self._current_key())

    @property
    def native_target_temperature(self):
        if self.coordinator.data is None:
            return None
        target_key = self._target_key()
        if target_key is None:
            return None
        return self.coordinator.data.get(target_key)

    def _thermostat(self) -> int | None:
        if self.coordinator.data is None:
            return None
        return self.coordinator.data.get("thermostat")

    def _target_key(self) -> str | None:
        """Set point of the thermostat in use: none when off (0), as on the panel."""
        return THERMOSTAT_TARGET_KEYS.get(self._thermostat())

    def _current_key(self) -> str:
        """The probe of the thermostat in use: the room probe when off or unknown."""
        return {
            2: "remote_room_temp",
            3: "remote_room_temp_2",
        }.get(self._thermostat(), "room_temp")

    @property
    def hvac_mode(self):
        if self.coordinator.data is None:
            return None
        return (
            HVACMode.HEAT
            if self.coordinator.data.get("state", 0) != 0
            else HVACMode.OFF
        )

    @property
    def hvac_action(self):
        if self.coordinator.data is None:
            return None
        state = self.coordinator.data.get("state", 0)
        if state == 0:
            return HVACAction.OFF
        if state in PREHEATING_STATES:
            return HVACAction.PREHEATING
        if state in HEATING_STATES:
            return HVACAction.HEATING
        return HVACAction.IDLE

    @property
    def preset_mode(self):
        if self.coordinator.data is None:
            return None
        power = self.coordinator.data.get("power")
        if power is None:
            return None
        limits = self.coordinator.api.power_levels()
        if limits is not None and power == limits.auto_value:
            return _auto_key(self._auto_label(limits, "live_power"))
        return f"power_{power}"

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        if hvac_mode == HVACMode.HEAT:
            await self.coordinator.async_write(FourHeatLiteApi.build_on_command())
        else:
            await self.coordinator.async_write(FourHeatLiteApi.build_off_command())

    async def async_set_temperature(self, **kwargs) -> None:
        temp = kwargs.get("temperature")
        if temp is None:
            return
        selector = self._thermostat()
        cmd = self.coordinator.api.build_setpoint_command(selector, temp)
        await self.coordinator.async_write(cmd)

    async def async_set_preset_mode(self, preset_mode: str) -> None:
        api = self.coordinator.api
        limits = api.power_levels()
        if limits is None:
            return
        if preset_mode.startswith("auto"):
            level = limits.auto_value
        else:
            try:
                level = int(preset_mode.removeprefix("power_"))
            except ValueError:
                return
        if level is None:
            return
        await self.coordinator.async_write(api.build_power_command(level))

    async def async_turn_on(self) -> None:
        await self.async_set_hvac_mode(HVACMode.HEAT)

    async def async_turn_off(self) -> None:
        await self.async_set_hvac_mode(HVACMode.OFF)
