"""Product filemap: cached download and the Auto support per power level."""

import json
import logging
from pathlib import Path

import aiohttp

from .const import AZURE_HTTPS_BASE, APP_USER_AGENT, DOMAIN, STOVE_AIR, STOVE_AIR_HYDRO, STOVE_HYDRO

_LOGGER = logging.getLogger(__name__)

COMM = "2ways"
# gest_potenze lett_pot values for the two levels the integration controls
POWER_REGISTERS = {"combustion": "030E016C", "heating": "030E023F"}
DOWNLOAD_TIMEOUT = aiohttp.ClientTimeout(total=20)


def filemap_name(product_code: str, product_version: str) -> str:
    return f"{COMM}_{product_code}_{product_version}.json"


def filemap_path(hass, product_code: str, product_version: str) -> Path:
    """Stored under www/ so Home Assistant serves it at /local/4heatlite/<name>."""
    return Path(hass.config.path("www", DOMAIN, filemap_name(product_code, product_version)))


def _unwrap(data):
    """The LastVersion reply wraps the filemap as a JSON string in JsonMap."""
    if isinstance(data, dict) and isinstance(data.get("JsonMap"), str):
        try:
            return json.loads(data["JsonMap"])
        except ValueError:
            return None
    return data


def _read(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


class FilemapError(Exception):
    """The filemap could not be downloaded or is not usable; the message says why."""


async def async_load_filemap(hass, product_code: str, product_version: str) -> dict:
    """Return the cached filemap, or download and cache it. Raises FilemapError."""
    path = filemap_path(hass, product_code, product_version)
    cached = await hass.async_add_executor_job(_read, path)
    if cached is not None:
        return cached
    url = f"{AZURE_HTTPS_BASE}/api/DeviceTypes/LastVersion"
    params = {"id": f"{COMM}|{product_code}|{product_version}"}
    try:
        async with aiohttp.ClientSession(
            timeout=DOWNLOAD_TIMEOUT, headers={"User-Agent": APP_USER_AGENT}
        ) as session:
            async with session.get(url, params=params) as resp:
                resp.raise_for_status()
                data = await resp.json(content_type=None)
    except (aiohttp.ClientError, TimeoutError, ValueError) as err:
        raise FilemapError(f"Filemap download failed: {err}") from err
    data = _unwrap(data)
    if not isinstance(data, dict) or "gest_potenze" not in data:
        keys = sorted(data)[:8] if isinstance(data, dict) else type(data).__name__
        raise FilemapError(f"The downloaded filemap has no gest_potenze (got {keys})")
    await hass.async_add_executor_job(_write, path, data)
    return data


def read_auto_support(filemap: dict) -> tuple[dict[str, bool], dict[str, str]]:
    """Auto support and comando_auto per level, from gest_potenze.

    auto "1": Auto is the top value of the range (supported).
    auto "0": Auto depends on the comando_auto register; supported when one is set.
    Anything else, or a missing level: not supported.
    """
    support = {"combustion": False, "heating": False}
    comando: dict[str, str] = {}
    for entry in filemap.get("gest_potenze", []):
        level = next(
            (name for name, reg in POWER_REGISTERS.items()
             if str(entry.get("lett_pot", "")).upper() == reg),
            None,
        )
        if level is None:
            continue
        auto = str(entry.get("auto", ""))
        comando[level] = entry.get("comando_auto", "") or ""
        support[level] = auto == "1" or (auto == "0" and bool(comando[level]))
    return support, comando


def read_log_registers(filemap: dict) -> set[str]:
    """Record prefixes (e.g. "12fffc") of the info registers the filemap declares in comandi_log."""
    registers = set()
    for entry in filemap.get("comandi_log", []):
        command = str(entry.get("comando", "")).lower()
        if len(command) == 8 and command.startswith("03"):
            registers.add(command[2:])
    return registers


def read_info_defaults(filemap: dict, sensor_records: dict[str, str]) -> dict[str, bool]:
    """Default on/off per sensor key, from visible_info of its info register (sensor_records: key -> record prefix).

    The app shows an info register by default only when its visible_info is true. A missing value counts as shown.
    A sensor whose register the filemap does not declare keeps its static default.
    """
    visible = {}
    for entry in filemap.get("comandi_log", []):
        command = str(entry.get("comando", "")).lower()
        if entry.get("flag_info") and len(command) == 8 and command.startswith("03"):
            visible[command[2:]] = entry.get("visible_info", True) is True
    return {key: visible[record] for key, record in sensor_records.items() if record in visible}


# Heating setting and its companion register, declared by the Air filemaps seen so far.
AIR_MARKERS = {"0e023f", "0e0231"}


def read_main_thermostat(filemap: dict) -> tuple[str, bool] | None:
    """Main thermostat record prefix (e.g. "12005a") and whether it is a boiler.

    The register is comandi_term_princ.comando, which the app writes to. None when it is missing.
    """
    command = str(filemap.get("comandi_term_princ", {}).get("comando", "")).lower()
    if len(command) != 8 or not command.startswith("03"):
        return None
    register = command[2:]
    is_boiler = any(
        str(entry.get("lett_term", "")).lower() == command
        and str(entry.get("descrizione_en", "")).lower() == "boiler"
        for entry in filemap.get("gest_termostati", [])
    )
    return register, is_boiler


def read_room_thermostat(filemap: dict) -> str | None:
    """Room thermostat record prefix (e.g. "12005a") from gest_termostati, or None.

    On a boiler stove this is the room set point, used as the local target.
    """
    for entry in filemap.get("gest_termostati", []):
        command = str(entry.get("lett_term", "")).lower()
        if str(entry.get("descrizione_en", "")).lower() == "room" and len(command) == 8 and command.startswith("0312"):
            return command[2:]
    return None


def has_boiler_thermostat(filemap: dict) -> bool:
    """A boiler thermostat anywhere in gest_termostati: the stove is Hydro."""
    return any(
        str(entry.get("descrizione_en", "")).lower() == "boiler"
        for entry in filemap.get("gest_termostati", [])
    )


def read_stove_type(filemap: dict) -> str | None:
    """Stove type: Hydro when the filemap has a boiler thermostat, Air when it has the heating setting.

    None when neither is present.
    """
    air = bool(read_log_registers(filemap) & AIR_MARKERS)
    hydro = has_boiler_thermostat(filemap)
    if air and hydro:
        return STOVE_AIR_HYDRO
    if hydro:
        return STOVE_HYDRO
    if air:
        return STOVE_AIR
    return None


REMOTE_ZONE_COMMANDS = {"03120058": "remote1", "03120059": "remote2"}


def read_remote_visible(filemap: dict) -> dict[str, bool]:
    """Whether the panel shows each remote zone, from its comandi_menu entry.

    A missing `visible` counts as shown, as the app does. A zone with no entry is not shown.
    """
    visible = {zone: False for zone in REMOTE_ZONE_COMMANDS.values()}
    for entry in filemap.get("comandi_menu", []):
        zone = REMOTE_ZONE_COMMANDS.get(str(entry.get("comando", "")).upper())
        if zone:
            visible[zone] = entry.get("visible", True) is True
    return visible
