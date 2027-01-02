"""Sensor platform for 4HEAT Lite."""

import logging

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_NAME, UnitOfPressure, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.translation import async_get_translations
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import (
    DATA_COORDINATOR,
    DOMAIN,
    ERROR_KEYS,
    STATE_KEYS,
    UNKNOWN_KEY,
)
from .const_air import REGISTER_HEATING, THERMOSTAT_TARGET_KEYS
from .coordinator import FourHeatLiteCoordinator

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator: FourHeatLiteCoordinator = hass.data[DOMAIN][entry.entry_id][
        DATA_COORDINATOR
    ]
    name = entry.data[CONF_NAME]

    entities = [
        StoveStateSensor(coordinator, name),
        StoveErrorSensor(coordinator, name),
        RoomTemperatureSensor(coordinator, name),
        TargetTemperatureSensor(coordinator, name),
    ]

    if coordinator.api.has_air:
        entities += [ExhaustTemperatureSensor(coordinator, name), PowerLevelSensor(coordinator, name)]
        entities += [RegisterSensor(coordinator, name, defn) for defn in REGISTER_SENSOR_DEFS]
        if REGISTER_HEATING in coordinator.api.log_registers:
            entities.append(HeatingLevelSensor(coordinator, name))

    if coordinator.api.has_water:
        entities += [RegisterSensor(coordinator, name, defn) for defn in HYDRO_SENSOR_DEFS]

    async_add_entities(entities)


class FourHeatLiteEntity(CoordinatorEntity):
    """Base entity for 4HEAT Lite."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: FourHeatLiteCoordinator, stove_name: str) -> None:
        super().__init__(coordinator)
        self._stove_name = stove_name

    @property
    def device_info(self):
        return {
            "identifiers": {(DOMAIN, self._stove_name)},
            "name": self._stove_name,
            "manufacturer": "4HEAT",
            "model": "Lite",
        }


class StoveStateSensor(FourHeatLiteEntity, SensorEntity):
    _attr_icon = "mdi:fire"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = sorted({*STATE_KEYS.values(), UNKNOWN_KEY})
    _attr_translation_key = "operating_state"

    def __init__(self, coordinator, stove_name):
        super().__init__(coordinator, stove_name)
        self._attr_unique_id = f"{stove_name}_state"

    @property
    def native_value(self):
        if self.coordinator.data is None:
            return None
        state = self.coordinator.data["state"]
        return STATE_KEYS.get(state, UNKNOWN_KEY)

    @property
    def extra_state_attributes(self):
        if self.coordinator.data is None:
            return None
        return {"state_code": self.coordinator.data["state"]}


class StoveErrorSensor(FourHeatLiteEntity, SensorEntity):
    _attr_icon = "mdi:alert-circle-outline"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = sorted({*ERROR_KEYS.values(), UNKNOWN_KEY})
    _attr_translation_key = "error"

    def __init__(self, coordinator, stove_name):
        super().__init__(coordinator, stove_name)
        self._attr_unique_id = f"{stove_name}_error"

    @property
    def native_value(self):
        if self.coordinator.data is None:
            return None
        error = self.coordinator.data["error"]
        return ERROR_KEYS.get(error, UNKNOWN_KEY)

    @property
    def extra_state_attributes(self):
        if self.coordinator.data is None:
            return None
        return {"error_code": self.coordinator.data["error"]}


class ExhaustTemperatureSensor(FourHeatLiteEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator, stove_name):
        super().__init__(coordinator, stove_name)
        self._attr_translation_key = "exhaust_temperature"
        self._attr_unique_id = f"{stove_name}_exhaust_temp"

    @property
    def native_value(self):
        if self.coordinator.data is None:
            return None
        return self.coordinator.data["exhaust_temp"]


class RoomTemperatureSensor(FourHeatLiteEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 1

    def __init__(self, coordinator, stove_name):
        super().__init__(coordinator, stove_name)
        self._attr_translation_key = "room_temperature"
        self._attr_unique_id = f"{stove_name}_room_temp"

    @property
    def native_value(self):
        if self.coordinator.data is None:
            return None
        return self.coordinator.data["room_temp"]


class TargetTemperatureSensor(FourHeatLiteEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_suggested_display_precision = 1
    _attr_icon = "mdi:thermometer-check"

    def __init__(self, coordinator, stove_name):
        super().__init__(coordinator, stove_name)
        self._attr_translation_key = "target_temperature"
        self._attr_unique_id = f"{stove_name}_target_temp"

    @property
    def native_value(self):
        if self.coordinator.data is None:
            return None
        key = THERMOSTAT_TARGET_KEYS.get(self.coordinator.data.get("thermostat"))
        if key is None:
            return None
        return self.coordinator.data.get(key)


class PowerLevelSensor(FourHeatLiteEntity, SensorEntity):
    _attr_icon = "mdi:speedometer"

    def __init__(self, coordinator, stove_name):
        super().__init__(coordinator, stove_name)
        self._attr_translation_key = "power_level"
        self._attr_unique_id = f"{stove_name}_power_level"

    @property
    def native_value(self):
        if self.coordinator.data is None:
            return None
        live = self.coordinator.data.get("live_power")
        if live is None:
            return None
        limits = self.coordinator.api.power_levels()
        setpoint = self.coordinator.data.get("power")
        if limits is not None and limits.auto_value is not None and setpoint == limits.auto_value:
            return f"{live}A"
        return live


class HeatingLevelSensor(FourHeatLiteEntity, SensorEntity):
    _attr_icon = "mdi:radiator"

    def __init__(self, coordinator, stove_name):
        super().__init__(coordinator, stove_name)
        self._attr_translation_key = "heating_level"
        self._attr_unique_id = f"{stove_name}_live_heating"
        self._extinguishing = "Ext"

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        translations = await async_get_translations(
            self.hass, self.hass.config.language, "common", {DOMAIN}
        )
        self._extinguishing = translations.get(
            f"component.{DOMAIN}.common.extinguishing", self._extinguishing
        )

    @property
    def native_value(self):
        if self.coordinator.data is None:
            return None
        live = self.coordinator.data.get("live_heating")
        if live is None:
            return None
        api = self.coordinator.api
        limits = api.heating_levels()
        # While shutting down the stove reports its Auto slot instead of a level.
        if limits is not None and live > limits.manual_high:
            if live != limits.auto_value:
                return None
            return f"{live}{self._extinguishing}"
        setting = self.coordinator.data.get("live_heating_setting")
        if api.automatic_heating or (
            limits is not None and limits.auto_value is not None and setting == limits.auto_value
        ):
            return f"{live}A"
        return live


REGISTER_SENSOR_DEFS = [
    {
        "key": "remote_room_temp",
        "device_class": SensorDeviceClass.TEMPERATURE,
        "unit": UnitOfTemperature.CELSIUS,
        "state_class": SensorStateClass.MEASUREMENT,
        "precision": 1,
        "zero_means_absent": True,
        "enabled_default": False,
    },
    {
        "key": "remote_room_temp_2",
        "device_class": SensorDeviceClass.TEMPERATURE,
        "unit": UnitOfTemperature.CELSIUS,
        "state_class": SensorStateClass.MEASUREMENT,
        "precision": 1,
        "zero_means_absent": True,
        "enabled_default": False,
    },
    {
        "key": "airflow",
        "icon": "mdi:fan",
        "state_class": SensorStateClass.MEASUREMENT,
    },
    {
        "key": "heating_fan_power",
        "icon": "mdi:fan",
        "state_class": SensorStateClass.MEASUREMENT,
        "enabled_default": False,
    },
    {
        "key": "ducted_fan_1",
        "icon": "mdi:fan",
        "state_class": SensorStateClass.MEASUREMENT,
        "enabled_default": False,
        "zero_means_absent": True,
    },
    {
        "key": "ducted_fan_2",
        "icon": "mdi:fan",
        "state_class": SensorStateClass.MEASUREMENT,
        "enabled_default": False,
        "zero_means_absent": True,
    },
    {
        "key": "cleaning_counter",
        "icon": "mdi:broom",
        "state_class": SensorStateClass.TOTAL_INCREASING,
        "entity_category": EntityCategory.DIAGNOSTIC,
    },
    {
        "key": "service_counter",
        "icon": "mdi:wrench",
        "state_class": SensorStateClass.TOTAL_INCREASING,
        "entity_category": EntityCategory.DIAGNOSTIC,
        "enabled_default": False,
    },
]

HYDRO_SENSOR_DEFS = [
    {
        "key": "boiler_temp",
        "device_class": SensorDeviceClass.TEMPERATURE,
        "unit": UnitOfTemperature.CELSIUS,
        "state_class": SensorStateClass.MEASUREMENT,
        "precision": 1,
        "enabled_default": False,
    },
    {
        "key": "flow_temp_1",
        "device_class": SensorDeviceClass.TEMPERATURE,
        "unit": UnitOfTemperature.CELSIUS,
        "state_class": SensorStateClass.MEASUREMENT,
        "precision": 1,
        "enabled_default": False,
    },
    {
        "key": "dhw_temp",
        "device_class": SensorDeviceClass.TEMPERATURE,
        "unit": UnitOfTemperature.CELSIUS,
        "state_class": SensorStateClass.MEASUREMENT,
        "precision": 1,
        "enabled_default": False,
    },
    {
        "key": "water_pressure",
        "device_class": SensorDeviceClass.PRESSURE,
        "unit": UnitOfPressure.BAR,
        "state_class": SensorStateClass.MEASUREMENT,
        "precision": 2,
        "enabled_default": False,
    },
    {
        "key": "buffer_temp",
        "device_class": SensorDeviceClass.TEMPERATURE,
        "unit": UnitOfTemperature.CELSIUS,
        "state_class": SensorStateClass.MEASUREMENT,
        "precision": 1,
        "enabled_default": False,
    },
    {
        "key": "bottom_buffer_temp",
        "device_class": SensorDeviceClass.TEMPERATURE,
        "unit": UnitOfTemperature.CELSIUS,
        "state_class": SensorStateClass.MEASUREMENT,
        "precision": 1,
        "enabled_default": False,
    },
    {
        "key": "collector_temp",
        "device_class": SensorDeviceClass.TEMPERATURE,
        "unit": UnitOfTemperature.CELSIUS,
        "state_class": SensorStateClass.MEASUREMENT,
        "precision": 1,
        "enabled_default": False,
    },
    {
        "key": "external_temp",
        "device_class": SensorDeviceClass.TEMPERATURE,
        "unit": UnitOfTemperature.CELSIUS,
        "state_class": SensorStateClass.MEASUREMENT,
        "precision": 1,
        "enabled_default": False,
    },
]


class RegisterSensor(FourHeatLiteEntity, SensorEntity):
    """Generic sensor driven by a register definition."""

    def __init__(self, coordinator, stove_name, definition):
        super().__init__(coordinator, stove_name)
        self._data_key = definition["key"]
        self._zero_means_absent = definition.get("zero_means_absent", False)
        self._attr_translation_key = definition["key"]
        self._attr_unique_id = f"{stove_name}_{definition['key']}"
        if definition.get("device_class"):
            self._attr_device_class = definition["device_class"]
        if definition.get("unit"):
            self._attr_native_unit_of_measurement = definition["unit"]
        if definition.get("state_class"):
            self._attr_state_class = definition["state_class"]
        if definition.get("precision") is not None:
            self._attr_suggested_display_precision = definition["precision"]
        if definition.get("icon"):
            self._attr_icon = definition["icon"]
        if definition.get("entity_category"):
            self._attr_entity_category = definition["entity_category"]
        if not definition.get("enabled_default", True):
            self._attr_entity_registry_enabled_default = False
        if definition["key"] in coordinator.api.info_defaults:
            self._attr_entity_registry_enabled_default = coordinator.api.info_defaults[definition["key"]]

    @property
    def native_value(self):
        if self.coordinator.data is None:
            return None
        return self.coordinator.data.get(self._data_key)

    @property
    def available(self) -> bool:
        if not super().available:
            return False
        if self._zero_means_absent:
            val = self.coordinator.data.get(self._data_key) if self.coordinator.data else None
            if val is not None and val == 0:
                return False
        return True
