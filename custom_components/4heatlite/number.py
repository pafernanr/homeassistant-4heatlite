"""Number platform for 4HEAT Lite: the panel settings (fan, combustion, heating)."""

import logging

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_NAME
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DATA_COORDINATOR, DOMAIN
from .coordinator import FourHeatLiteCoordinator
from .sensor import FourHeatLiteEntity

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator: FourHeatLiteCoordinator = hass.data[DOMAIN][entry.entry_id][
        DATA_COORDINATOR
    ]
    if not coordinator.api.has_air:
        return
    api = coordinator.api
    entities = [
        FanSettingNumber(coordinator, entry.data[CONF_NAME]),
        CombustionSettingNumber(coordinator, entry.data[CONF_NAME]),
        DuctedFanNumber(coordinator, entry.data[CONF_NAME], "ducted_fan_1", "ducted_fan_1"),
        DuctedFanNumber(coordinator, entry.data[CONF_NAME], "ducted_fan_2", "ducted_fan_2"),
    ]
    if not api.automatic_heating:
        entities.append(HeatingSettingNumber(coordinator, entry.data[CONF_NAME]))
    async_add_entities(entities)


class SettingNumber(FourHeatLiteEntity, NumberEntity):
    """A panel setting the stove reports a range for; written as the whole record."""

    _attr_mode = NumberMode.SLIDER
    _attr_native_step = 1
    _data_key: str
    _range_attr: str
    _command_attr: str
    _label: str
    _unique_suffix: str
    # filemap-driven: the api attribute holding the manual steps (P03), and the
    # one holding Auto support. None for settings without an Auto slot.
    _steps_attr: str | None = None
    _auto_attr: str | None = None

    def __init__(self, coordinator, stove_name):
        super().__init__(coordinator, stove_name)
        self._attr_unique_id = f"{stove_name}_{self._unique_suffix}"

    @property
    def _has_auto(self) -> bool:
        return bool(self._auto_attr and getattr(self.coordinator.api, self._auto_attr))

    def _range(self) -> tuple[int, int]:
        return getattr(self.coordinator.api, self._range_attr)

    def _is_auto(self) -> bool:
        return (
            self._has_auto
            and self.coordinator.data is not None
            and self.coordinator.data.get(self._data_key) == self._range()[1]
        )

    @property
    def native_min_value(self) -> float:
        return self._range()[0]

    @property
    def native_max_value(self) -> float:
        steps = getattr(self.coordinator.api, self._steps_attr) if self._steps_attr else None
        if steps is None:
            return self._range()[1]
        return steps + 1 if self._has_auto else steps

    @property
    def native_value(self):
        if self.coordinator.data is None:
            return None
        return self.coordinator.data.get(self._data_key)

    @property
    def available(self) -> bool:
        return (
            super().available
            and getattr(self.coordinator.api, self._range_attr) is not None
            and not self._is_auto()
        )

    def _build_command(self, value: int):
        return getattr(self.coordinator.api, self._command_attr)(value)

    async def async_set_native_value(self, value: float) -> None:
        cmd = self._build_command(int(value))
        if cmd is None:
            _LOGGER.warning("%s register not read yet: set %s", self._label, value)
            return
        result = await self.hass.async_add_executor_job(
            self.coordinator.api.send_command, cmd
        )
        if result is None:
            _LOGGER.warning("TCP command failed: set %s %s", self._label, value)
            return
        _LOGGER.debug("Set %s to %s via TCP", self._label, value)
        if not self.coordinator.apply_echo(result):
            await self.coordinator.async_request_refresh()


class FanSettingNumber(SettingNumber):
    """The room fan setting (0e/038c), -7..+7 on Ferlux and Lasian stoves."""

    _attr_icon = "mdi:fan"
    _data_key = "fan_setting"
    _range_attr = "fan_setting_range"
    _command_attr = "build_fan_setting_command"
    _default_range = (-7, 7)
    _attr_translation_key = "fan_setting"
    _label = "Room Fan"
    _unique_suffix = "fan_setting"

    def _range(self) -> tuple[int, int]:
        return self.coordinator.api.fan_setting_range or self._default_range


class DuctedFanNumber(SettingNumber):
    """A ducted fan level (0e/0266, 0e/027e), range from its record. Off by default."""

    _attr_icon = "mdi:fan"
    _attr_entity_registry_enabled_default = False
    _range_attr = "fan_ranges"
    _command_attr = "build_ducted_fan_command"
    _default_range = (0, 7)

    def __init__(self, coordinator, stove_name, key: str, translation_key: str):
        self._data_key = key
        self._attr_translation_key = translation_key
        self._label = translation_key
        self._unique_suffix = f"{key}_setting"
        super().__init__(coordinator, stove_name)

    def _range(self) -> tuple[int, int]:
        return self.coordinator.api.fan_ranges.get(self._data_key, self._default_range)

    @property
    def available(self) -> bool:
        return super().available and self._data_key in self.coordinator.api.fan_ranges

    def _build_command(self, value: int):
        return self.coordinator.api.build_ducted_fan_command(self._data_key, value)


class CombustionSettingNumber(SettingNumber):
    """The combustion setting (0e/016c): 1-6 manual, 7 = Auto."""

    _attr_icon = "mdi:fire"
    _data_key = "power"
    _range_attr = "power_range"
    _command_attr = "build_power_command"
    _attr_translation_key = "combustion_setting"
    _label = "Combustion Level"
    _unique_suffix = "combustion_setting"
    _steps_attr = "power_steps"
    _auto_attr = "combustion_auto"


class HeatingSettingNumber(SettingNumber):
    """The heating setting (0e/023f): OFF (0), 1-6 manual, 7 = Auto."""

    _attr_icon = "mdi:radiator"
    _data_key = "heating_setting"
    _range_attr = "heating_setting_range"
    _command_attr = "build_heating_setting_command"
    _attr_translation_key = "heating_setting"
    _label = "Heating Level"
    _unique_suffix = "heating_setting"
    _steps_attr = "heating_steps"
    _auto_attr = "heating_auto"
