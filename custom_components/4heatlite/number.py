"""Number platform for 4HEAT Lite: the room fan and the ducted fan settings."""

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
    entities = [
        DuctedFanNumber(coordinator, entry.data[CONF_NAME], "ducted_fan_1", "ducted_fan_1"),
        DuctedFanNumber(coordinator, entry.data[CONF_NAME], "ducted_fan_2", "ducted_fan_2"),
    ]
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

    def __init__(self, coordinator, stove_name):
        super().__init__(coordinator, stove_name)
        self._attr_unique_id = f"{stove_name}_{self._unique_suffix}"

    def _range(self) -> tuple[int, int]:
        return getattr(self.coordinator.api, self._range_attr)

    @property
    def native_min_value(self) -> float:
        return self._range()[0]

    @property
    def native_max_value(self) -> float:
        return self._range()[1]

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
