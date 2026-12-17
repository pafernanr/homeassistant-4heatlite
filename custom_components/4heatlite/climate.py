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
        # A boiler main thermostat has no set point to write.
        if not self.coordinator.api.main_is_boiler:
            features |= ClimateEntityFeature.TARGET_TEMPERATURE
        return features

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
        return 1.0 if self.coordinator.api.temp_divisor == 1 else 0.1

    @property
    def min_temp(self):
        api = self.coordinator.api
        return api.temp_range[0] / api.temp_divisor if api.temp_range else 10.0

    @property
    def max_temp(self):
        api = self.coordinator.api
        return api.temp_range[1] / api.temp_divisor if api.temp_range else 40.0

    @property
    def preset_modes(self):
        limits = self.coordinator.api.power_levels()
        if limits is None:
            return []
        modes = [f"Power {level}" for level in limits.manual_levels]
        if limits.auto_value is not None:
            modes.append(PRESET_AUTO)
        return modes

    @property
    def native_current_temperature(self):
        if self.coordinator.data is None:
            return None
        return self.coordinator.data.get(self._current_key())

    @property
    def native_target_temperature(self):
        if self.coordinator.data is None or self.coordinator.api.main_is_boiler:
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
        """Boiler temperature for a boiler stove. Otherwise the probe of the thermostat in use,
        the room probe when off or unknown."""
        if self.coordinator.api.main_is_boiler:
            return "boiler_temp"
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
        power = self.coordinator.data.get("live_power")
        if power is None:
            return None
        limits = self.coordinator.api.power_levels()
        if limits is not None and power == limits.auto_value:
            return PRESET_AUTO
        return f"Power {power}"

    async def _send_command(self, cmd: list, desc: str) -> None:
        result = await self.hass.async_add_executor_job(
            self.coordinator.api.send_command, cmd
        )
        if result is None:
            _LOGGER.warning("TCP command failed: %s", desc)
        else:
            _LOGGER.debug("Sent %s command via TCP", desc)
            # target and power replies carry the new register; ON/OFF ones don't
            if not self.coordinator.apply_echo(result):
                await self.coordinator.async_request_refresh()

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        if hvac_mode == HVACMode.HEAT:
            await self._send_command(FourHeatLiteApi.build_on_command(), "ON")
        else:
            await self._send_command(FourHeatLiteApi.build_off_command(), "OFF")

    async def async_set_temperature(self, **kwargs) -> None:
        temp = kwargs.get("temperature")
        if temp is None:
            return
        selector = self._thermostat()
        cmd = self.coordinator.api.build_setpoint_command(selector, temp)
        if cmd is None:
            _LOGGER.warning(
                "Set point of thermostat %s not read yet, or no thermostat in use: set %s",
                selector,
                temp,
            )
            return
        await self._send_command(cmd, f"set temperature {temp:.1f}C (thermostat {selector})")

    async def async_set_preset_mode(self, preset_mode: str) -> None:
        api = self.coordinator.api
        limits = api.power_levels()
        if limits is None:
            return
        if preset_mode == PRESET_AUTO:
            level = limits.auto_value
        else:
            try:
                level = int(preset_mode.split()[-1])
            except (ValueError, IndexError):
                return
        if level is None:
            return
        await self._send_command(api.build_power_command(level), f"set power {level}")

    async def async_turn_on(self) -> None:
        await self.async_set_hvac_mode(HVACMode.HEAT)

    async def async_turn_off(self) -> None:
        await self.async_set_hvac_mode(HVACMode.OFF)
