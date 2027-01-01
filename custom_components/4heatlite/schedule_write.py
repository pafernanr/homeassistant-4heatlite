"""Write the stove schedule over TCP."""

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .api import FourHeatLiteApi
from .const import DATA_COORDINATOR, DOMAIN, PROTOCOL_CCS, PROXY_STATE


def entry_command(protocol: str, entry: dict, index: int) -> list:
    """Command that activates one schedule entry of the given protocol."""
    if protocol == PROTOCOL_CCS:
        return FourHeatLiteApi.build_ccs_command(entry)
    return FourHeatLiteApi.build_schedule_command(entry, index)


def disable_command(schedules: dict) -> list:
    """Disable command. Same as the app: CCS period 0 with the stored slots kept."""
    ccs_entries = [
        e
        for e in schedules.get(PROTOCOL_CCS) or []
        if isinstance(e, dict) and FourHeatLiteApi.validate_ccs_schedule(e) is None
    ]
    return FourHeatLiteApi.build_disable_ccs_command(ccs_entries[0] if ccs_entries else None)


async def deliver_command(hass: HomeAssistant, entry: ConfigEntry, cmd: list) -> str:
    """Send command via TCP.

    Returns "ok", "rejected" (the stove answered ERR) or "failed".
    """
    entry_data = hass.data.get(DOMAIN, {}).get(entry.entry_id, {})
    coordinator = entry_data.get(DATA_COORDINATOR)
    if not coordinator:
        return "failed"
    result = await hass.async_add_executor_job(coordinator.api.send_command, cmd)
    if FourHeatLiteApi.is_command_rejected(result):
        return "rejected"
    if result and len(result) >= 3 and str(result[2]) == "OK":
        return "ok"
    return "failed"


def update_proxy_schedule(hass: HomeAssistant, entry: ConfigEntry, schedule_data: dict) -> None:
    """Sync proxy cache."""
    proxy_state = hass.data.get(DOMAIN, {}).get(PROXY_STATE, {})
    for dev in proxy_state.get("devices", {}).values():
        if dev.get("entry_id") == entry.entry_id:
            dev["last_schedule"] = schedule_data
            break
