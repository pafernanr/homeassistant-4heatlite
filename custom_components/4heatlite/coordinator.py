"""DataUpdateCoordinator for 4HEAT Lite."""

import logging
from datetime import timedelta

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import FourHeatLiteApi
from .const import DOMAIN, MAX_STALE_POLLS, SCAN_INTERVAL

_LOGGER = logging.getLogger(__name__)

# Thermostat selector value -> remote zone it points to (1 is the local thermostat).
REMOTE_ZONE_BY_SELECTOR = {2: "remote1", 3: "remote2"}
REMOTE_PROBE_BY_ZONE = {"remote1": "remote1_probe", "remote2": "remote2_probe"}


class FourHeatLiteCoordinator(DataUpdateCoordinator):
    """Fetch sensor data from the 4HEAT Lite module."""

    def __init__(self, hass: HomeAssistant, host: str) -> None:
        self.api = FourHeatLiteApi(host)
        self._failed_polls = 0
        self._group_last: dict[str, dict] = {}
        self._group_fails: dict[str, int] = {}
        # Register groups that have an enabled entity. None = poll every group.
        self.wanted_groups: set[str] | None = None
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            update_interval=timedelta(seconds=SCAN_INTERVAL),
        )

    def publish_values(self, data: dict) -> None:
        """Merge values into the current data and publish them now (used for write echoes)."""
        if self.data:
            merged = dict(self.data)
            merged.update(data)
        else:
            merged = data
        self.async_set_updated_data(merged)

    def apply_echo(self, response: list | None) -> bool:
        """Publish the value a write command's reply carries, right away.

        The module answers a write with the updated register; without this
        the entity showed the old value until the debounced refresh, and a
        second change made meanwhile looked like it bounced back.
        """
        if not response or not isinstance(response, list) or len(response) < 3:
            return False
        # a reply carrying the whole cache holds the old value of the register
        # just written: only a single-record reply is the echo of the write
        if len(response) != 3:
            return False
        data = self.api.decode_echo(response[2:])
        if not data:
            return False
        self.publish_values(data)
        return True

    async def async_write(self, cmd: list | None) -> None:
        """Send one register write, publish its echo, or raise if the stove did not accept it."""
        if cmd is None:
            raise HomeAssistantError(translation_domain=DOMAIN, translation_key="register_not_read")
        result = await self.hass.async_add_executor_job(self.api.send_command, cmd)
        if result is None:
            raise HomeAssistantError(translation_domain=DOMAIN, translation_key="cannot_connect")
        if isinstance(result, list) and result and str(result[0]) == "ERR":
            raise HomeAssistantError(translation_domain=DOMAIN, translation_key="command_rejected")
        if not self.apply_echo(result):
            await self.async_request_refresh()

    async def _fetch(self, group: str, query) -> dict | None:
        """Run one query group. On failure, reuse its last values for MAX_STALE_POLLS polls.

        After that the group's keys are dropped, so their entities show Unknown.
        """
        result = await self.hass.async_add_executor_job(query)
        if result is None:
            self._group_fails[group] = self._group_fails.get(group, 0) + 1
            if self._group_fails[group] <= MAX_STALE_POLLS:
                return self._group_last.get(group)
            self._group_last.pop(group, None)
            _LOGGER.debug("%s unanswered for %d polls, showing unknown", group, self._group_fails[group])
            return None
        self._group_fails[group] = 0
        self._group_last[group] = result
        return result

    def _wants(self, group: str) -> bool:
        return self.wanted_groups is None or group in self.wanted_groups

    async def _async_update_data(self) -> dict:
        # Every query below runs only when an enabled entity needs it.
        # Data is polled per group; the selector is read only while its select is enabled.
        # Without it the local thermostat (1) is in use.
        data: dict = {}
        selector = 1
        if self.api.has_air and self._wants("thermostat"):
            selector = None
            thermostat = await self._fetch("thermostat", self.api.query_thermostat)
            if thermostat:
                data.update(thermostat)
                selector = thermostat["thermostat"]
        else:
            data["thermostat"] = selector

        # Local set point. Also gives the temperature unit that decodes the
        # sensor block, so it is read when a temperature entity is enabled.
        if self._wants("unit") or (selector == 1 and self._wants("target")):
            target = await self._fetch("target", self.api.query_target)
            if target:
                data.update(target)

        zone = REMOTE_ZONE_BY_SELECTOR.get(selector)
        if zone and self._wants("target") and self.api.remote_visible.get(zone):
            zone_target = await self._fetch(
                f"{zone}_target", lambda: self.api.query_zone_target(zone)
            )
            if zone_target:
                data.update(zone_target)

        if self._wants("sensors"):
            sensors = await self.hass.async_add_executor_job(self.api.query_sensors)
            if sensors is None:
                self._failed_polls += 1
                if self.data and self._failed_polls <= MAX_STALE_POLLS:
                    _LOGGER.debug(
                        "Poll failed (%d in a row), keeping last data", self._failed_polls
                    )
                    return self.data
                raise UpdateFailed("Failed to query 4HEAT Lite module")
            self._failed_polls = 0
            data.update(sensors)

        if self.api.has_air:
            if self._wants("power"):
                values = await self._fetch("power", self.api.query_power)
                if values:
                    data.update(values)
            for group, query in (
                ("fans", self.api.query_fans),
                ("fan_setting", self.api.query_fan_setting),
                ("heating_setting", self.api.query_heating_setting),
                ("live_power", self.api.query_live_power),
                ("live_heating", self.api.query_live_heating),
            ):
                if not self._wants(group):
                    continue
                values = await self._fetch(group, query)
                if values:
                    data.update(values)
            for zone, probe_group in REMOTE_PROBE_BY_ZONE.items():
                if not self.api.remote_visible.get(zone):
                    continue
                # Climate shows the probe of the zone the selector points to.
                climate_shows_probe = self._wants("climate") and zone == REMOTE_ZONE_BY_SELECTOR.get(selector)
                if self._wants(probe_group) or climate_shows_probe:
                    values = await self._fetch(
                        probe_group, lambda zone=zone: self.api.query_remote_probe(zone)
                    )
                    if values:
                        data.update(values)
        if self.api.has_water and self._wants("sensors") and not self.api.has_air:
            values = await self._fetch("hydro_room", lambda: self.api.query_hydro(("room_temp",)))
            if values:
                data.update(values)
        if self.api.has_water and self._wants("hydro"):
            values = await self._fetch(
                "hydro",
                lambda: self.api.query_hydro(("boiler_temp", "flow_temp_1", "water_pressure")),
            )
            if values:
                data.update(values)
        if self.api.has_water and self._wants("dhw"):
            values = await self._fetch("dhw", lambda: self.api.query_hydro(("dhw_temp",)))
            if values:
                data.update(values)
        if self.api.has_water and self._wants("buffer"):
            keys = ("buffer_temp", "bottom_buffer_temp", "collector_temp", "external_temp")
            values = await self._fetch("buffer", lambda: self.api.query_hydro(keys))
            if values:
                data.update(values)
        for group, query in (
            ("airflow", self.api.query_airflow),
            ("counters", self.api.query_counters),
        ):
            if not self._wants(group):
                continue
            values = await self._fetch(group, query)
            if values:
                data.update(values)
        return data
