"""TCP client for 4HEAT Lite module (2WC protocol)."""

import json
import logging
import socket
import threading
import time
from dataclasses import dataclass

from .const import (
    SCHEDULE_TYPE_OFF,
    TEMPERATURE_NAMES,
    CCS_PERIODS,
    CCS_SLOTS_PER_GROUP,
    CCS_WEEKDAYS,
    CCS_WEEKEND_DAYS,
    DAY_NAMES,
    DAY_OFFSETS,
    MINUTES_PER_DAY,
    PROTOCOL_CCS,
    PROTOCOL_H24,
    QUERY_CONFIG,
    QUERY_EXHAUST,
    QUERY_RETRIES,
    QUERY_RETRY_DELAY,
    QUERY_SCHEDULE,
    QUERY_SENSORS,
    REGISTER_AIRFLOW,
    REGISTER_CLEANING_COUNTER,
    REGISTER_EXHAUST,
    REGISTER_SENSORS,
    REGISTER_SERVICE_COUNTER,
    SCHEDULE_PROTOCOLS,
    SOCKET_BUFFER,
    SOCKET_TIMEOUT,
    STOVE_AIR,
    STOVE_AIR_HYDRO,
    STOVE_HYDRO,
    TCP_PORT,
    TEMP_MAX_RAW,
    TEMP_MIN_RAW,
    TEMP_SCALE,
    TEMP_WRITE_SUFFIX,
    WRITE_FUNCTION,
)
from .const_hydro import HYDRO_REGISTERS
from .const_air import (
    FAN_REGISTERS,
    QUERY_MODULE_INFO,
    REGISTER_AUTOMATIC_HEATING,
    REGISTER_HEATING,
    REGISTER_LIVE_HEATING,
    REGISTER_MODULE_INFO,
    REGISTER_POWER,
    REGISTER_STEPS,
    REGISTER_THERMOSTAT,
    REMOTE_PROBE_KEYS,
    REMOTE_SETPOINT_REGISTERS,
    REMOTE_ZONE_REGISTERS,
    THERMOSTAT_TARGET_KEYS,
)

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class LevelLimits:
    """Levels a stove register accepts: manual steps, plus Auto when it is enabled."""

    low: int
    manual_high: int
    auto_value: int | None

    def auto_label(self, live: int | None) -> str:
        """"Auto (N)" with the level in use, plain "Auto" when it is unknown or 0."""
        if live and 0 < live <= self.manual_high:
            return f"Auto ({live})"
        return "Auto"

    @property
    def manual_levels(self) -> range:
        return range(self.low, self.manual_high + 1)

    @property
    def top(self) -> int:
        return self.auto_value if self.auto_value is not None else self.manual_high

    def clamp(self, value: int) -> int:
        return max(self.low, min(self.top, value))


class FourHeatLiteApi:
    """Communicate with a 4HEAT Lite module over TCP:80."""

    def __init__(self, host: str) -> None:
        self._host = host
        # The module serves one TCP exchange at a time: polls, commands and
        # schedule reads come from different executor threads.
        self._lock = threading.Lock()
        # 10 = temperatures in 0.1 °C (Lasian), 1 = whole °C (Jollymec).
        # Detected from the target register's range on each config read.
        self.temp_divisor = 10
        self.temp_range: tuple[int, int] | None = None
        # Scale of the local set point and of the Hydro room probe, from the set point's own range
        # (100-400 = 0.1 °C, 10-40 = whole °C). Can differ from temp_divisor on a Hydro stove.
        self.setpoint_divisor = 10
        self.power_range: tuple[int, int] | None = None
        # Remote zones the filemap shows on the panel (03120058 remote1, 03120059 remote2).
        self.remote_visible: dict[str, bool] = {"remote1": False, "remote2": False}
        # data key -> (min, max) of each fan register the stove answers for
        self.fan_ranges: dict[str, tuple[int, int]] = {}
        # the panel's fan setting, when configured (DEFAULT_FAN_REGISTER); signed
        self.fan_register: str | None = None
        self.fan_setting_range: tuple[int, int] | None = None
        # heating setting (0e/023f): OFF..7, 7 = Auto
        self.heating_setting_range: tuple[int, int] | None = None
        # Read at setup (see __init__.async_setup_entry)
        self.power_steps: int | None = None
        self.heating_steps: int | None = None
        self.combustion_auto = False
        self.heating_auto = False
        self.automatic_heating = False
        self.comando_auto: dict[str, str] = {}
        # Info register prefixes the stove filemap declares (hydro reads only these).
        self.log_registers: set[str] = set()
        # Default on/off of each info sensor, from the filemap visible_info (see read_info_defaults).
        self.info_defaults: dict[str, bool] = {}
        # Set from the stove type chosen at setup (see set_stove_type).
        self.has_air: bool = True
        self.has_water: bool = False
        # Local set point record: the filemap main thermostat, or the room thermostat on a boiler stove.
        # The boiler temperature is a separate sensor.
        self.temp_register: str | None = None
        # last record read per register: on whole-degree stoves a write must send
        # the record back whole, or the module keeps it and the board never sees it
        self._records: dict[str, str] = {}

    def _send(self, command: str) -> list:
        """Send a JSON command and return the parsed response.

        A reply can span several TCP segments (some modules answer with their
        whole register cache), so read until it parses as JSON.
        """
        with self._lock:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.settimeout(SOCKET_TIMEOUT)
            try:
                s.connect((self._host, TCP_PORT))
                s.send(command.encode())
                raw = b""
                while chunk := s.recv(SOCKET_BUFFER):
                    raw += chunk
                    try:
                        return json.loads(raw.decode())
                    except ValueError:
                        continue
            finally:
                s.close()
        return json.loads(raw.decode())

    def send_command(self, cmd: list) -> list | None:
        """Send a command via TCP and return the parsed response."""
        try:
            return self._send(json.dumps(cmd, separators=(",", ":")))
        except (OSError, ValueError, json.JSONDecodeError):
            _LOGGER.warning("TCP command failed: %s", cmd)
            return None

    def _query(
        self, command: str, min_hex_len: int = 4, register: str | None = None
    ) -> str | None:
        """Send a 2WC query and return hex payload, or None on failure.

        The module answers ["ERR","1","4"] now and then while busy, so the
        query is retried. With ``register``, the payload must start with it:
        some modules answer a single-register read with their whole cache,
        and the requested record is picked out of it.
        """
        for attempt in range(QUERY_RETRIES + 1):
            if attempt:
                time.sleep(QUERY_RETRY_DELAY)
            try:
                response = self._send(command)
            except (OSError, ValueError) as exc:
                _LOGGER.debug("Query %s failed: %s", command, exc)
                continue

            if not isinstance(response, list) or len(response) < 3:
                continue
            if response[0] == "ERR":
                _LOGGER.debug("Module returned error: %s", response)
                continue

            for hexdata in response[2:]:
                if not isinstance(hexdata, str) or len(hexdata) < min_hex_len:
                    continue
                if register is None or hexdata.startswith(register):
                    if register and len(register) == 6:
                        self._records[register] = hexdata
                    return hexdata
            _LOGGER.debug("Register %s not in response: %s", register, response)

        _LOGGER.warning(
            "Query %s failed after %d attempts", command, QUERY_RETRIES + 1
        )
        return None

    @staticmethod
    def _decode_register(hexdata: str) -> tuple[int, int, int]:
        """Split a 12/xxxx or 0e/xxxx record into (value, min, max).

        Layout: <group + address, 3 bytes> <value, 2> <min, 2> <max, 2> ...
        """
        vals = bytes.fromhex(hexdata[:18])
        return (
            int.from_bytes(vals[3:5], "big"),
            int.from_bytes(vals[5:7], "big"),
            int.from_bytes(vals[7:9], "big"),
        )

    @staticmethod
    def _decode_signed(hexdata: str) -> tuple[int, int, int]:
        """Like _decode_register, two's complement: fff9 = -7."""
        vals = bytes.fromhex(hexdata[:18])
        return (
            int.from_bytes(vals[3:5], "big", signed=True),
            int.from_bytes(vals[5:7], "big", signed=True),
            int.from_bytes(vals[7:9], "big", signed=True),
        )

    def query_sensors(self) -> dict | None:
        """Query main sensor block (0310) and decode into a dict."""
        hexdata = self._query(QUERY_SENSORS, min_hex_len=38, register=REGISTER_SENSORS)
        if hexdata is None:
            return None
        # Byte 18 of 0310 is the decimal position of every temperature: 0 whole degrees, 1 tenths.
        self.temp_divisor = 10 ** int(hexdata[36:38], 16)
        if self.temp_range is None:
            self.setpoint_divisor = self.temp_divisor
        data = self._decode_0310(hexdata, self.temp_divisor)
        if self.has_water and not self.has_air:
            # On Hydro, 0310 carries the boiler water temperature. The room comes from 12/fff7.
            data.pop("room_temp", None)

        # 0310 byte 4 stays 0 on some stoves (Jollymec); 12/ffff carries the
        # exhaust temperature on every stove seen so far, on two bytes.
        if self.has_air:
            hexdata = self._query(QUERY_EXHAUST, min_hex_len=18, register=REGISTER_EXHAUST)
            if hexdata:
                data["exhaust_temp"] = self._decode_register(hexdata)[0]
        return data

    def query_hydro(self, keys: tuple[str, ...]) -> dict | None:
        """Hydro info registers for the given keys (see HYDRO_REGISTERS).

        Only registers the stove filemap declares are requested. None when none answers.
        """
        values = {}
        for key in keys:
            query, record, kind = HYDRO_REGISTERS[key]
            if record not in self.log_registers:
                continue
            hexdata = self._query(query, min_hex_len=18, register=record)
            if not hexdata:
                continue
            raw = self._decode_register(hexdata)[0]
            if kind == "temp":
                divisor = self.setpoint_divisor if key == "room_temp" else self.temp_divisor
                values[key] = raw / divisor
            elif kind == "mbar":
                values[key] = raw / 1000
            else:
                values[key] = raw
        return values or None

    def query_target(self) -> dict | None:
        """Main set point: the record of the main thermostat (filemap). Its range gives the temperature unit."""
        if self.temp_register is None:
            return None
        hexdata = self._query(
            f'["2WC","1","03{self.temp_register}"]',
            min_hex_len=18,
            register=self.temp_register,
        )
        if not hexdata:
            return None
        value, low, high = self._decode_register(hexdata)
        if high:
            self.temp_range = (low, high)
            self.setpoint_divisor = 10 if high > 100 else 1
        return {"target_temp": value / self.setpoint_divisor}

    def query_power(self) -> dict | None:
        """Combustion setting (0e/016c). Air stoves only."""
        if not self.has_air:
            return None
        hexdata = self._query(
            QUERY_CONFIG["power"], min_hex_len=18, register=REGISTER_POWER
        )
        if not hexdata:
            return None
        value, low, high = self._decode_register(hexdata)
        if high:
            self.power_range = (low, high)
        return {"power": value}

    def _read_target(self, hexdata: str) -> float:
        """Decode a set point record in °C with the stove's temperature divisor (set by query_sensors)."""
        value, low, high = self._decode_register(hexdata)
        if high:
            self.temp_range = (low, high)
        return value / self.temp_divisor

    def query_fans(self) -> dict | None:
        """Query the fan level registers (ducted fans 1-2).

        Each is a 0e record with its own range. None if any did not answer.
        """
        result = {}
        if not self.has_air:
            return result
        for key, register in FAN_REGISTERS.items():
            hexdata = self._query(f'["2WC","1","03{register}"]', min_hex_len=18, register=register)
            if not hexdata:
                return None
            value, low, high = self._decode_register(hexdata)
            if high:
                self.fan_ranges[key] = (low, high)
            result[key] = value
        return result

    def query_live_power(self) -> dict | None:
        """Query the running power level from state_info (0c81), liv_pot.

        Byte 3 is an ASCII digit: 0x32 is power 2. None if the reply is missing
        or not a digit, or the stove has no air side.
        """
        if not self.has_air:
            return None
        hexdata = self._query(
            QUERY_MODULE_INFO, min_hex_len=8, register=REGISTER_MODULE_INFO
        )
        if not hexdata:
            return None
        digit = bytes.fromhex(hexdata[:8])[3]
        if not 0x30 <= digit <= 0x39:
            return None
        return {"live_power": digit - 0x30}

    def query_live_heating(self) -> dict | None:
        """Heating level in use (last 2 bytes of 0e/4e22) and the setting it mirrors (value).

        Read only when the filemap declares the heating setting; {} otherwise.
        """
        if not self.has_air or REGISTER_HEATING not in self.log_registers:
            return {}
        hexdata = self._query(
            f'["2WC","1","03{REGISTER_LIVE_HEATING}"]', min_hex_len=34, register=REGISTER_LIVE_HEATING
        )
        if not hexdata:
            return None
        setting, _, _ = self._decode_register(hexdata)
        return {"live_heating": int(hexdata[30:34], 16), "live_heating_setting": setting}

    def query_airflow(self) -> dict | None:
        """Air flow (12/ffed). Read only when the filemap declares it; {} otherwise."""
        if REGISTER_AIRFLOW not in self.log_registers:
            return {}
        value = self._query_value(REGISTER_AIRFLOW)
        return None if value is None else {"airflow": value}

    def query_counters(self) -> dict | None:
        """Cleaning and service counters (12/ffde, 12/ffdf). Each read only when the filemap declares it."""
        values = {}
        for key, register in (
            ("cleaning_counter", REGISTER_CLEANING_COUNTER),
            ("service_counter", REGISTER_SERVICE_COUNTER),
        ):
            if register not in self.log_registers:
                continue
            value = self._query_value(register)
            if value is None:
                return None
            values[key] = value
        return values

    def query_fan_setting(self) -> dict | None:
        """Query the panel's fan setting, if a register is configured.

        Signed, with the range the record carries (-7..+7 on a Ferlux).
        {} when no register is configured, None when the read failed.
        """
        if not self.has_air or not self.fan_register:
            return {}
        register = self.fan_register
        hexdata = self._query(f'["2WC","1","03{register}"]', min_hex_len=18, register=register)
        if not hexdata:
            return None
        value, low, high = self._decode_signed(hexdata)
        if low < high:
            self.fan_setting_range = (low, high)
        # the heating fan power sensor shows the panel's fan setting
        return {"fan_setting": value, "heating_fan_power": value}

    def query_heating_setting(self) -> dict | None:
        """Query the heating setting (0e/023f): unsigned, OFF..7, 7 = Auto. None on failure."""
        if not self.has_air:
            return None
        hexdata = self._query(
            f'["2WC","1","03{REGISTER_HEATING}"]', min_hex_len=18, register=REGISTER_HEATING
        )
        if not hexdata:
            return None
        value, low, high = self._decode_register(hexdata)
        if high:
            self.heating_setting_range = (low, high)
        return {"heating_setting": value}

    def test_connection(self) -> bool:
        """Test if the module responds to a 2WC query."""
        result = self.query_sensors()
        return result is not None

    def query_product_info(self) -> dict | None:
        """CF5 read: product code (index 2) and product version (index 3)."""
        reply = self.send_command(
            ["CF5", "3", "C10000000000000000", "E10001000000000000", "G10000000000000000"]
        )
        if not isinstance(reply, list) or len(reply) < 4 or reply[0] != "CF5":
            return None
        return {"product_code": reply[2], "product_version": reply[3]}

    def _query_range(self, register: str) -> tuple[int, int] | None:
        """Read a setting register and return its (min, max) from the record. None if no answer."""
        hexdata = self._query(
            f'["2WC","1","03{register}"]', min_hex_len=18, register=register
        )
        if not hexdata:
            return None
        _, low, high = self._decode_register(hexdata)
        if not high:
            return None
        return low, high

    def query_power_range(self) -> tuple[int, int] | None:
        """Combustion setting range (0e/016c). Stored in the config entry at setup."""
        self.power_range = self._query_range(REGISTER_POWER)
        return self.power_range

    def query_heating_range(self) -> tuple[int, int] | None:
        """Heating setting range (0e/023f). Stored in the config entry at setup."""
        self.heating_setting_range = self._query_range(REGISTER_HEATING)
        return self.heating_setting_range

    def _query_value(self, register: str) -> int | None:
        hexdata = self._query(
            f'["2WC","1","03{register}"]', min_hex_len=18, register=register
        )
        if not hexdata:
            return None
        value, _, _ = self._decode_register(hexdata)
        return value

    def query_thermostat(self) -> dict | None:
        """Thermostat in use (0e/02a2): 0 off, 1 local, 2 remote1, 3 remote2."""
        value = self._query_value(REGISTER_THERMOSTAT)
        if value is None:
            return None
        return {"thermostat": value}

    def query_zone_target(self, zone: str) -> dict | None:
        """Remote set point (12/0058 or 12/0059), read only, in °C."""
        set_point_reg, _ = REMOTE_ZONE_REGISTERS[zone]
        hexdata = self._query(
            f'["2WC","1","03{set_point_reg}"]', min_hex_len=18, register=set_point_reg
        )
        if not hexdata:
            return None
        return {f"{zone}_target": self._read_target(hexdata)}

    def query_remote_probe(self, zone: str) -> dict | None:
        """Remote probe temperature (12/ffe0 or 12/ffe8), in °C, read only."""
        _, probe_reg = REMOTE_ZONE_REGISTERS[zone]
        raw = self._query_value(probe_reg)
        if raw is None:
            return None
        return {REMOTE_PROBE_KEYS[zone]: raw / self.temp_divisor}

    def query_steps(self) -> int | None:
        """Manual combustion steps (P03, 0e/0171). Used for both combustion and heating."""
        steps = self._query_value(REGISTER_STEPS)
        if steps is None:
            return None
        self.power_steps = self.heating_steps = steps
        return steps

    def query_automatic_heating(self) -> bool | None:
        """A04 (0e/023c): True when heating is automatic only."""
        value = self._query_value(REGISTER_AUTOMATIC_HEATING)
        if value is None:
            return None
        self.automatic_heating = value == 1
        return self.automatic_heating

    def set_stove_type(self, stove_type: str) -> None:
        """Set which registers this stove uses. Only those are ever requested."""
        self.has_air = stove_type in (STOVE_AIR, STOVE_AIR_HYDRO)
        self.has_water = stove_type in (STOVE_HYDRO, STOVE_AIR_HYDRO)

    def set_main_thermostat(self, register: str, is_boiler: bool, room_register: str | None = None) -> None:
        """Set the local set point record from the filemap. A boiler has none in its main thermostat
        (its register is a selector), so the room set point is used instead."""
        self.temp_register = room_register if is_boiler else register

    @staticmethod
    def _decode_0310(hexdata: str, temp_divisor: int = 10) -> dict:
        """Decode the 0310 sensor response (19 bytes / 38 hex chars).

        Confirmed register map (Lasian Eriste air stove):
          Byte  0: header (0x10)
          Byte  1: error code (0=none)
          Byte  2: on/off flag (0=off, 1=on)
          Byte  4: exhaust temperature (°C, 1 byte; always 0 on Jollymec)
          Byte  5: operating state (0=OFF, 5=Run, 6=Modulation, etc.)
          Bytes 10-11: room temperature (big-endian, 0.1°C or whole °C)
        """
        vals = [int(hexdata[i : i + 2], 16) for i in range(0, len(hexdata), 2)]
        room_raw = (vals[10] << 8) | vals[11]

        return {
            "state": vals[5],
            "error": vals[1],
            "on_off": vals[2],
            "exhaust_temp": vals[4],
            "room_temp": room_raw / temp_divisor,
            "raw": vals,
        }

    def _record_frame(self, register: str, value: int) -> list | None:
        """Write frame = 05 + the record last read, with only the value replaced.

        On a whole-degree stove the short frame (value, min, max, 0000) is echoed
        by the module but does not always reach the board: verified on the panel,
        the target only changed with the whole record. 0.1 °C stoves keep the
        frames they were verified with.
        """
        if self.temp_divisor != 1:
            return None
        return self._whole_record(register, value)

    def _whole_record(self, register: str, value: int) -> list | None:
        """05 + the record last read with the value replaced, or None if unread."""
        record = self._records.get(register)
        if not record or len(record) < 18:
            return None
        return ["2WC", "1", f"{WRITE_FUNCTION}{record[:6]}{value & 0xFFFF:04x}{record[10:]}"]

    def build_temp_command(self, temp_c: float) -> list | None:
        """Build write command for the local set point register (filemap comandi_term_princ, or the
        room thermostat on a boiler stove).

        Whole-degree stoves get the frame verified on a Jollymec, with the
        range read back from the register; 0.1 °C stoves keep the Lasian frame.
        None when no set point register is known.
        """
        register = self.temp_register
        if register is None:
            return None
        if self.setpoint_divisor == 1 and self.temp_range:
            low, high = self.temp_range
            raw = max(low, min(high, int(round(temp_c))))
            frame = self._record_frame(register, raw)
            if frame:
                return frame
            data = f"{WRITE_FUNCTION}{register}{raw:04x}{low:04x}{high:04x}0000"
            return ["2WC", "1", data]

        raw = int(round(temp_c * 10))
        raw = max(TEMP_MIN_RAW, min(TEMP_MAX_RAW, raw))
        if self.temp_divisor == 1:
            # Whole-degree stove with a tenths set point (Hydro): send the record back with the value changed,
            # as verified on a Moretti Clessidra Idro.
            frame = self._whole_record(register, raw)
            if frame:
                return frame
        temp_hex = f"{raw:04x}"
        min_hex = f"{TEMP_MIN_RAW:04x}"
        max_hex = f"{TEMP_MAX_RAW:04x}"
        data = f"{WRITE_FUNCTION}{register}{temp_hex}{min_hex}{max_hex}{TEMP_WRITE_SUFFIX}"
        return ["2WC", "1", data]

    def build_setpoint_command(self, selector: int, temp_c: float) -> list | None:
        """Write the set point of the thermostat in use.

        Selector 1 (local) uses build_temp_command. Remote 1 and 2 send their
        set point record as read, with the value replaced and clamped to its
        range. None until that record has been read.
        """
        if selector == 1:
            return self.build_temp_command(temp_c)
        register = REMOTE_SETPOINT_REGISTERS.get(selector)
        if register is None:
            return None
        record = self._records.get(register)
        if not record:
            return None
        _, low, high = self._decode_register(record)
        raw = max(low, min(high, int(round(temp_c * self.temp_divisor))))
        return self._whole_record(register, raw)

    def build_power_command(self, level: int) -> list | None:
        """Build write command for combustion power level (register 0e/016c).

        The level is clamped to the levels the stove accepts (see power_levels).
        The record's max field keeps the stored range max, as the stove wrote it.
        None until the range is known.
        """
        limits = self.power_levels()
        if limits is None:
            return None
        level = limits.clamp(level)
        frame = self._record_frame(REGISTER_POWER, level)
        if frame:
            return frame
        stored_max = self.power_range[1]
        data = f"050e016c{level:04x}0001{stored_max:04x}00"
        return ["2WC", "1", data]

    def power_levels(self) -> LevelLimits | None:
        """Combustion levels: P03 manual steps, plus the range max as Auto when enabled."""
        return self._level_limits(self.power_range, self.power_steps, self.combustion_auto)

    def heating_levels(self) -> LevelLimits | None:
        """Heating levels: OFF (the range min) and P03 manual steps, plus Auto when enabled."""
        return self._level_limits(
            self.heating_setting_range, self.heating_steps, self.heating_auto
        )

    @staticmethod
    def _level_limits(rng, steps, auto_on: bool) -> LevelLimits | None:
        if rng is None:
            return None
        low, high = rng
        if steps is None:
            steps = high - 1 if auto_on else high
        return LevelLimits(
            low=low,
            manual_high=min(high, steps),
            auto_value=high if auto_on else None,
        )

    def build_fan_setting_command(self, value: int) -> list | None:
        """Write the panel's fan setting: the whole record, value replaced.

        0e038c exists on Ferlux and Lasian stoves. Write verified on a Ferlux:
        +5 -> +2 changed on the panel. None
        until the register has been read.
        """
        if not self.fan_register:
            return None
        if self.fan_setting_range:
            low, high = self.fan_setting_range
            value = max(low, min(high, value))
        return self._whole_record(self.fan_register, value)

    def build_ducted_fan_command(self, key: str, value: int) -> list | None:
        """Write a ducted fan level (0e/0266, 0e/027e): the whole record, value replaced.

        Clamped to the range read from the record. None until the register has been read.
        """
        if key not in self.fan_ranges:
            return None
        low, high = self.fan_ranges[key]
        value = max(low, min(high, value))
        return self._whole_record(FAN_REGISTERS[key], value)

    def build_thermostat_command(self, value: int) -> list | None:
        """Write the thermostat in use (0e/02a2): 0 off, 1 local, 2 remote 1, 3 remote 2.

        None until the register has been read.
        """
        value = max(0, min(3, value))
        return self._whole_record(REGISTER_THERMOSTAT, value)

    def build_heating_setting_command(self, value: int) -> list | None:
        """Write the heating setting (0e/023f): the whole record, value replaced.

        None until the register has been read.
        """
        limits = self.heating_levels()
        if limits is None:
            return None
        return self._whole_record(REGISTER_HEATING, limits.clamp(value))

    def decode_echo(self, records: list) -> dict:
        """Decode the register records a write reply carries.

        Covers the writable registers (target temperature, power, the fan
        setting) and the declared fans, should a reply carry them.
        """
        result = {}
        for hexdata in records:
            if not isinstance(hexdata, str) or len(hexdata) < 18:
                continue
            self._records[hexdata[:6]] = hexdata
            value = self._decode_register(hexdata)[0]
            if self.fan_register and hexdata.startswith(self.fan_register):
                result["fan_setting"] = self._decode_signed(hexdata)[0]
            elif self.temp_register and hexdata.startswith(self.temp_register):
                result["target_temp"] = value / self.setpoint_divisor
            elif hexdata.startswith(REGISTER_POWER):
                result["power"] = value
            else:
                for selector, register in REMOTE_SETPOINT_REGISTERS.items():
                    if hexdata.startswith(register):
                        result[THERMOSTAT_TARGET_KEYS[selector]] = value / self.temp_divisor
                for key, register in FAN_REGISTERS.items():
                    if hexdata.startswith(register):
                        result[key] = value
        return result

    @staticmethod
    def build_on_command() -> list:
        """Build ON command (accensione from FileMap)."""
        return ["2WC", "1", "05040000"]

    @staticmethod
    def build_off_command() -> list:
        """Build OFF command (spegnimento from FileMap)."""
        return ["2WC", "1", "05050000"]

    @staticmethod
    def is_command_rejected(result) -> bool:
        """True if the stove answered ERR (busy, code 4, is not a rejection)."""
        return (
            isinstance(result, list)
            and bool(result)
            and str(result[0]) == "ERR"
            and str(result[-1]) != "4"
        )

    def query_schedule(self) -> dict | None:
        """Query the module's schedule (CCG query) and parse H24 or CCS."""
        try:
            response = self._send(QUERY_SCHEDULE)
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            _LOGGER.debug("Schedule query failed: %s", exc)
            return None
        parsed = self.parse_schedule_response(response)
        if parsed is None:
            _LOGGER.warning(
                "Unsupported or malformed schedule response: %s", response
            )
        return parsed

    @staticmethod
    def parse_schedule_response(response) -> dict | None:
        """Parse an H24 or CCS/CCG schedule response; None if unsupported."""
        if not isinstance(response, list) or not response:
            return None
        token = str(response[0])
        if token == "H24":
            return FourHeatLiteApi.parse_h24_response(response)
        if token in ("CCS", "CCG"):
            return FourHeatLiteApi.parse_ccs_response(response)
        return None

    @staticmethod
    def _time_to_minutes(value) -> int | None:
        """Minutes since midnight for a strict HH:MM string, else None."""
        if not isinstance(value, str):
            return None
        parts = value.split(":")
        if len(parts) != 2:
            return None
        try:
            hour, minute = int(parts[0]), int(parts[1])
        except ValueError:
            return None
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            return None
        return hour * 60 + minute

    @staticmethod
    def parse_ccs_response(response: list) -> dict | None:
        """Parse a CCS/CCG response into a user-facing dict (period + slots)."""
        day_fields = 1 + CCS_SLOTS_PER_GROUP * 3
        if (
            not isinstance(response, list)
            or len(response) < 3 + len(DAY_NAMES) * day_fields
        ):
            return None
        try:
            period_raw = int(response[2])
        except (TypeError, ValueError):
            return None
        period = next((k for k, v in CCS_PERIODS.items() if v == period_raw), None)
        if period is None:
            return None

        days: dict[str, list] = {}
        for i, day in enumerate(DAY_NAMES):
            base = 3 + i * day_fields
            try:
                if int(response[base]) != i + 1:
                    return None
            except (TypeError, ValueError):
                return None
            slots = []
            for j in range(CCS_SLOTS_PER_GROUP):
                start, end, check = response[
                    base + 1 + j * 3: base + 4 + j * 3
                ]
                if (
                    FourHeatLiteApi._time_to_minutes(start) is None
                    or FourHeatLiteApi._time_to_minutes(end) is None
                ):
                    _LOGGER.warning(
                        "Skipping invalid CCS slot %s-%s on day %s from stove",
                        start, end, day,
                    )
                    continue
                active = str(check) == "1"
                if start == end == "00:00" and not active:
                    continue
                slots.append({"from": start, "to": end, "active": active})
            days[day] = slots

        result: dict = {"protocol": PROTOCOL_CCS, "period": period}
        if period == "weekly":
            result["weekly_slots"] = days["mon"]
        elif period == "weekend":
            result["workday_slots"] = days["mon"]
            result["weekend_slots"] = days["sat"]
        else:
            result["daily_slots"] = {d: s for d, s in days.items() if s}
        return result

    @staticmethod
    def ccs_slots_by_day(schedule: dict) -> dict:
        """Slot list per weekday for a CCS entry, by its period (daily, weekly, weekend)."""
        period = schedule.get("period", "off")
        per_day: dict[str, list] = {day: [] for day in DAY_NAMES}
        if period == "daily":
            for day, slots in (schedule.get("daily_slots") or {}).items():
                per_day[day] = list(slots or [])
        elif period == "weekly":
            for day in DAY_NAMES:
                per_day[day] = list(schedule.get("weekly_slots") or [])
        elif period == "weekend":
            for day in CCS_WEEKDAYS:
                per_day[day] = list(schedule.get("workday_slots") or [])
            for day in CCS_WEEKEND_DAYS:
                per_day[day] = list(schedule.get("weekend_slots") or [])
        return per_day

    @staticmethod
    def build_ccs_command(schedule: dict) -> list:
        """Encode a user-facing CCS schedule dict into a CCS command array."""
        period = schedule.get("period", "off")
        per_day = FourHeatLiteApi.ccs_slots_by_day(schedule)
        data = []
        for i, day in enumerate(DAY_NAMES):
            data.append(str(i + 1))
            slots = per_day[day]
            for j in range(CCS_SLOTS_PER_GROUP):
                if j < len(slots):
                    start = FourHeatLiteApi._time_to_minutes(slots[j]["from"])
                    end = FourHeatLiteApi._time_to_minutes(slots[j]["to"])
                    data.extend([
                        f"{start // 60:02d}:{start % 60:02d}",
                        f"{end // 60:02d}:{end % 60:02d}",
                        "1" if slots[j].get("active", True) else "0",
                    ])
                else:
                    data.extend(["00:00", "00:00", "0"])
        return ["CCS", str(len(data) + 1), str(CCS_PERIODS[period]), *data]

    @staticmethod
    def build_disable_ccs_command(schedule: dict | None = None) -> list:
        """CCS command with period 0 (disabled), as the app sends it.

        Keeps the day/slot data of `schedule` (stored CCS entry) and only
        sets the period to 0. Without a schedule, all slots are empty.
        """
        cmd = FourHeatLiteApi.build_ccs_command(schedule or {"period": "off"})
        cmd[2] = str(CCS_PERIODS["off"])
        return cmd

    @staticmethod
    def _where(where, text, err):
        """Prepend a location part (outermost first) and return the error key."""
        if where is not None:
            where.insert(0, text)
        return err

    @staticmethod
    def _validate_ccs_slots(slots, where=None) -> str | None:
        """Validate one list of CCS slots (a group). Returns error or None."""
        if slots is None:
            return None
        if not isinstance(slots, list):
            return "invalid_schedule"
        if len(slots) > CCS_SLOTS_PER_GROUP:
            return "too_many_slots"
        active_ranges = []
        for n, slot in enumerate(slots, 1):
            if not isinstance(slot, dict):
                return FourHeatLiteApi._where(where, f"slot {n}", "invalid_schedule")
            for req in ("from", "to"):
                if req not in slot:
                    if where is not None:
                        where.append(f'missing "{req}"')
                    return FourHeatLiteApi._where(where, f"slot {n}", "missing_key")
            start = FourHeatLiteApi._time_to_minutes(slot.get("from"))
            end = FourHeatLiteApi._time_to_minutes(slot.get("to"))
            if start is None or end is None or start >= end:
                return FourHeatLiteApi._where(where, f"slot {n}", "invalid_time")
            active = slot.get("active", True)
            if not isinstance(active, bool):
                return FourHeatLiteApi._where(where, f"slot {n}", "invalid_schedule")
            if active:
                active_ranges.append((start, end))
        active_ranges.sort()
        for i in range(len(active_ranges) - 1):
            if active_ranges[i][1] > active_ranges[i + 1][0]:
                return "overlapping_slots"
        return None

    @staticmethod
    def validate_ccs_schedule(data, where=None) -> str | None:
        """Validate a CCS schedule dict. Returns error string or None."""
        if not isinstance(data, dict):
            return "invalid_schedule"
        period = data.get("period")
        if period not in ("daily", "weekly", "weekend"):
            return "invalid_schedule"
        if period == "daily":
            daily = data.get("daily_slots")
            if daily is None:
                return None
            if not isinstance(daily, dict):
                return "invalid_schedule"
            for day, slots in daily.items():
                if day not in DAY_NAMES:
                    return "invalid_day"
                err = FourHeatLiteApi._validate_ccs_slots(slots, where)
                if err:
                    return FourHeatLiteApi._where(where, f"daily_slots {day}", err)
            return None
        keys = ("weekly_slots",) if period == "weekly" else (
            "workday_slots", "weekend_slots"
        )
        for key in keys:
            err = FourHeatLiteApi._validate_ccs_slots(data.get(key), where)
            if err:
                return FourHeatLiteApi._where(where, key, err)
        return None

    @staticmethod
    def default_schedule_entries(protocol: str) -> list[dict]:
        """Disabled example entries for a protocol."""

        def slot(start, end, active=True):
            return {"from": start, "to": end, "active": active}

        if protocol == PROTOCOL_CCS:
            return [
                {
                    "name": "Example weekly (same every day)",
                    "active": False,
                    "period": "weekly",
                    "weekly_slots": [
                        slot("08:00", "10:00"),
                        slot("13:00", "15:00", False),
                        slot("19:30", "21:30"),
                    ],
                },
                {
                    "name": "Example weekend (Mon-Fri / Sat-Sun)",
                    "active": False,
                    "period": "weekend",
                    "workday_slots": [
                        slot("06:30", "08:30"),
                        slot("18:00", "22:00"),
                    ],
                    "weekend_slots": [slot("08:00", "23:00")],
                },
                {
                    "name": "Example daily (per day)",
                    "active": False,
                    "period": "daily",
                    "daily_slots": {
                        "mon": [slot("06:30", "08:30")],
                        "sat": [slot("08:00", "23:00")],
                        "sun": [slot("08:00", "23:00")],
                    },
                },
            ]
        weekdays = ["mon", "tue", "wed", "thu", "fri"]
        return [
            {
                "name": "Example H24",
                "active": False,
                "temperatures": {"eco": 18, "normal": 21, "warm": 23},
                "slots": [
                    {
                        "days": weekdays,
                        "from": "06:30",
                        "to": "08:30",
                        "band": "normal",
                    },
                    {
                        "days": list(weekdays),
                        "from": "18:00",
                        "to": "22:00",
                        "band": "warm",
                    },
                    {
                        "days": ["sat", "sun"],
                        "from": "08:00",
                        "to": "23:00",
                        "band": "normal",
                    },
                ],
            }
        ]

    @staticmethod
    def schedules_from_stove(parsed: dict | None) -> dict:
        """Build the options structure, seeded from the stove's schedule.

        The detected protocol gets the stove's schedule; the other protocol
        gets a disabled starter entry. Nothing is written to the stove.
        """
        result = {
            "protocol": PROTOCOL_H24,
            PROTOCOL_H24: FourHeatLiteApi.default_schedule_entries(PROTOCOL_H24),
            PROTOCOL_CCS: FourHeatLiteApi.default_schedule_entries(PROTOCOL_CCS),
        }
        protocol = (parsed or {}).get("protocol")
        if protocol == PROTOCOL_H24:
            entry = {
                "name": "Stove",
                "active": bool(parsed["slots"]),
                "temperatures": parsed["temperatures"],
                "slots": parsed["slots"],
            }
            if entry["active"] and FourHeatLiteApi.validate_schedule(entry):
                entry["active"] = False
            result[PROTOCOL_H24] = [entry]
        elif protocol == PROTOCOL_CCS:
            entry = {
                k: v for k, v in parsed.items() if k not in ("protocol", "period")
            }
            off = parsed["period"] == "off"
            entry = {
                "name": "Stove",
                "active": not off,
                "period": "daily" if off else parsed["period"],
                **entry,
            }
            result[PROTOCOL_CCS] = [entry]
            result["protocol"] = PROTOCOL_CCS
        return result

    @staticmethod
    def _schedule_signature(entry: dict) -> str:
        """Comparable form of an entry, ignoring name, active and protocol."""

        def norm(value):
            if isinstance(value, bool):
                return value
            if isinstance(value, (int, float)):
                return float(value)
            if isinstance(value, dict):
                return {k: norm(v) for k, v in value.items()}
            if isinstance(value, list):
                return [norm(v) for v in value]
            return value

        data = {
            k: v
            for k, v in entry.items()
            if k not in ("name", "active", "protocol")
        }
        return json.dumps(norm(data), sort_keys=True)

    @staticmethod
    def merge_stove_schedule(config, parsed: dict | None) -> dict:
        """Merge the schedule read from the stove into the stored config.

        The stove is the source of truth. The entry matching the stove
        schedule becomes the only active one; if none matches, the stove
        schedule is inserted at the start of its protocol list. A disabled
        stove schedule leaves every entry inactive. Returns a new dict.
        """
        if not isinstance(config, dict):
            config = FourHeatLiteApi.schedules_from_stove(parsed)
            return config

        result = {"protocol": config.get("protocol", PROTOCOL_H24)}
        detected = (parsed or {}).get("protocol")
        for proto in SCHEDULE_PROTOCOLS:
            entries = config.get(proto)
            entries = entries if isinstance(entries, list) else []
            # The radio decides the protocol: only the detected list is touched.
            if detected not in SCHEDULE_PROTOCOLS or proto == detected:
                entries = [
                    {**e, "active": False} if isinstance(e, dict) else e
                    for e in entries
                ]
            result[proto] = entries
            if not result[proto]:
                result[proto] = FourHeatLiteApi.default_schedule_entries(proto)

        protocol = (parsed or {}).get("protocol")
        if protocol not in SCHEDULE_PROTOCOLS:
            return result

        result["protocol"] = protocol
        seeded = FourHeatLiteApi.schedules_from_stove(parsed)[protocol][0]
        if not seeded["active"]:
            return result

        signature = FourHeatLiteApi._schedule_signature(seeded)
        for entry in result[protocol]:
            if isinstance(entry, dict) and (
                FourHeatLiteApi._schedule_signature(entry) == signature
            ):
                entry["active"] = True
                return result

        names = {e.get("name") for e in result[protocol] if isinstance(e, dict)}
        name, n = "Stove", 2
        while name in names:
            name, n = f"Stove {n}", n + 1
        seeded["name"] = name
        # Drop untouched example entries so they do not pile up.
        defaults = {
            FourHeatLiteApi._schedule_signature(e)
            for e in FourHeatLiteApi.default_schedule_entries(protocol)
        }
        result[protocol] = [
            e
            for e in result[protocol]
            if not (
                isinstance(e, dict)
                and FourHeatLiteApi._schedule_signature(e) in defaults
            )
        ]
        result[protocol].insert(0, seeded)
        return result

    @staticmethod
    def get_active_schedule(config) -> tuple[str, int, dict] | None:
        """(protocol, index, entry) of the active schedule, or None."""
        if not isinstance(config, dict):
            return None
        protocol = config.get("protocol", PROTOCOL_H24)
        if protocol not in SCHEDULE_PROTOCOLS:
            return None
        for index, entry in enumerate(config.get(protocol) or []):
            if isinstance(entry, dict) and entry.get("active"):
                return protocol, index, entry
        return None

    SCHEDULE_KEYS = {
        PROTOCOL_H24: (
            {"name", "active", "temperatures", "slots"},
            {"days", "from", "to", "band"},
        ),
        PROTOCOL_CCS: (
            {"name", "active", "period", "daily_slots", "weekly_slots",
             "workday_slots", "weekend_slots"},
            {"from", "to", "active"},
        ),
    }

    @staticmethod
    def find_unexpected_key(entries, protocol) -> tuple[str, tuple] | None:
        """First unknown key in a protocol list as (key, path), or None."""
        if protocol not in FourHeatLiteApi.SCHEDULE_KEYS or not isinstance(entries, list):
            return None
        entry_keys, slot_keys = FourHeatLiteApi.SCHEDULE_KEYS[protocol]
        for i, entry in enumerate(entries):
            if not isinstance(entry, dict):
                continue
            for key in entry:
                if key not in entry_keys:
                    return key, (i, key)
            temps = entry.get("temperatures")
            if protocol == PROTOCOL_H24 and isinstance(temps, dict):
                for key in temps:
                    if key not in TEMPERATURE_NAMES:
                        return key, (i, "temperatures", key)
            groups = []
            if protocol == PROTOCOL_H24:
                groups.append(("slots", entry.get("slots")))
            else:
                for gk in ("weekly_slots", "workday_slots", "weekend_slots"):
                    groups.append((gk, entry.get(gk)))
                daily = entry.get("daily_slots")
                if isinstance(daily, dict):
                    for day, slots in daily.items():
                        groups.append(("daily_slots", slots, day))
            for group in groups:
                gk, slots = group[0], group[1]
                if not isinstance(slots, list):
                    continue
                for j, slot in enumerate(slots):
                    if not isinstance(slot, dict):
                        continue
                    for key in slot:
                        if key not in slot_keys:
                            path = (i, gk) + group[2:] + (j, key)
                            return key, path
        return None

    @staticmethod
    def yaml_line_of(data, target: tuple) -> int | None:
        """1-based line of `target` path in the editor YAML (insertion order)."""
        count = 0

        def walk(obj, path):
            nonlocal count
            if isinstance(obj, dict) and obj:
                for k in list(obj):
                    count_line(path + (k,))
                    if hit is not None:
                        return
                    walk(obj[k], path + (k,))
                    if hit is not None:
                        return
            elif isinstance(obj, list) and obj:
                for idx, item in enumerate(obj):
                    if isinstance(item, dict) and item:
                        keys = list(item)
                        # first key shares the "- " line
                        count_line(path + (idx, keys[0]))
                        if hit is not None:
                            return
                        walk(item[keys[0]], path + (idx, keys[0]))
                        if hit is not None:
                            return
                        for k in keys[1:]:
                            count_line(path + (idx, k))
                            if hit is not None:
                                return
                            walk(item[k], path + (idx, k))
                            if hit is not None:
                                return
                    else:
                        count_line(path + (idx,))
                        if hit is not None:
                            return
                        walk(item, path + (idx,))
                        if hit is not None:
                            return

        hit = None

        def count_line(path):
            nonlocal count, hit
            count += 1
            if path == target:
                hit = count

        walk(data, ())
        return hit

    @staticmethod
    def validate_schedules_config(data, where=None) -> str | None:
        """Validate the whole schedules option. Returns error string or None."""
        if not isinstance(data, dict):
            return "invalid_schedule"
        protocol = data.get("protocol", PROTOCOL_H24)
        if protocol not in SCHEDULE_PROTOCOLS:
            return "invalid_protocol"

        active = 0
        names: set = set()
        # The radio decides the protocol: the other list is not validated.
        for proto in (protocol,):
            entries = data.get(proto)
            if entries is None:
                continue
            if not isinstance(entries, list):
                return "invalid_schedule"
            for n, entry in enumerate(entries, 1):
                label = f'entry {n} "{entry.get("name", "")}"' if isinstance(entry, dict) else f"entry {n}"
                if not isinstance(entry, dict):
                    return FourHeatLiteApi._where(where, label, "invalid_schedule")
                if proto == PROTOCOL_H24:
                    err = (
                        FourHeatLiteApi.validate_schedule(entry, where)
                        if entry.get("slots") or entry.get("active")
                        else None
                    )
                else:
                    err = FourHeatLiteApi.validate_ccs_schedule(entry, where)
                if err:
                    return FourHeatLiteApi._where(where, label, err)
                name = entry.get("name")
                if name == SCHEDULE_TYPE_OFF:
                    return FourHeatLiteApi._where(where, label, "reserved_name")
                if name in names:
                    return FourHeatLiteApi._where(where, label, "duplicate_name")
                names.add(name)
                if entry.get("active"):
                    active += 1

        if active > 1:
            return "multiple_active"
        return None

    @staticmethod
    def parse_h24_response(response: list) -> dict | None:
        """Parse an H24 schedule response into a user-facing dict."""
        if not isinstance(response, list) or len(response) < 8:
            return None
        if str(response[0]) != "H24":
            return None

        offset = 1 if str(response[2]).startswith("#") else 0
        try:
            program_index = int(response[2 + offset])
            temp_eco_raw = int(response[3 + offset])
            temp_normal_raw = int(response[4 + offset])
            temp_warm_raw = int(response[5 + offset])
        except (ValueError, IndexError):
            return None

        name_map = {}
        if temp_eco_raw:
            name_map[temp_eco_raw] = "eco"
        if temp_normal_raw:
            name_map[temp_normal_raw] = "normal"
        if temp_warm_raw:
            name_map[temp_warm_raw] = "warm"

        transitions = []
        start_idx = 6 + offset
        for i in range(start_idx, len(response) - 1, 2):
            try:
                minute = int(response[i])
                temp = int(response[i + 1])
            except (ValueError, IndexError):
                break
            transitions.append((minute, temp))

        slots_raw = []
        current_name = None
        slot_start = None
        for minute, temp in transitions:
            tname = name_map.get(temp)
            if tname and current_name is None:
                current_name = tname
                slot_start = minute
            elif (tname is None or tname != current_name) and current_name is not None:
                slots_raw.append((slot_start, minute, current_name))
                if tname:
                    current_name = tname
                    slot_start = minute
                else:
                    current_name = None
                    slot_start = None
        if current_name is not None and slot_start is not None:
            slots_raw.append((slot_start, MINUTES_PER_DAY * 7, current_name))

        def _minute_to_day_time(m):
            day_idx = m // MINUTES_PER_DAY
            day_m = m % MINUTES_PER_DAY
            day = DAY_NAMES[day_idx] if day_idx < 7 else DAY_NAMES[6]
            return day, f"{day_m // 60:02d}:{day_m % 60:02d}"

        day_slots = {}
        for start_m, end_m, tname in slots_raw:
            day, start_t = _minute_to_day_time(start_m)
            _, end_t = _minute_to_day_time(end_m)
            key = (start_t, end_t, tname)
            day_slots.setdefault(key, []).append(day)

        slots = []
        for (start_t, end_t, tname), days in day_slots.items():
            ordered = [d for d in DAY_NAMES if d in days]
            slots.append({
                "days": ordered,
                "from": start_t,
                "to": end_t,
                "band": tname,
            })
        slots.sort(key=lambda s: (
            DAY_OFFSETS.get(s["days"][0], 0) if s["days"] else 0,
            s["from"],
        ))

        return {
            "protocol": PROTOCOL_H24,
            "program_index": program_index,
            "temperatures": {
                "eco": temp_eco_raw / TEMP_SCALE,
                "normal": temp_normal_raw / TEMP_SCALE,
                "warm": temp_warm_raw / TEMP_SCALE,
            },
            "slots": slots,
        }

    @staticmethod
    def build_schedule_command(schedule: dict, program_index: int = 0) -> list:
        """Encode a user-facing schedule dict into an H24 command array."""
        temps = schedule["temperatures"]
        temp_eco_raw = int(round(temps["eco"] * TEMP_SCALE))
        temp_normal_raw = int(round(temps["normal"] * TEMP_SCALE))
        temp_warm_raw = int(round(temps["warm"] * TEMP_SCALE))

        name_to_temp = {
            "off": 0,
            "eco": temp_eco_raw,
            "normal": temp_normal_raw,
            "warm": temp_warm_raw,
        }

        events = []
        for slot in schedule.get("slots", []):
            tname = slot["band"]
            temp = name_to_temp.get(tname, 0)
            start_parts = slot["from"].split(":")
            end_parts = slot["to"].split(":")
            start_offset = int(start_parts[0]) * 60 + int(start_parts[1])
            end_offset = int(end_parts[0]) * 60 + int(end_parts[1])

            for day in slot["days"]:
                base = DAY_OFFSETS[day]
                events.append((base + start_offset, temp))
                events.append((base + end_offset, 0))

        for day in DAY_NAMES:
            base = DAY_OFFSETS[day]
            events.append((base, 0))

        events.sort(key=lambda e: (e[0], -e[1]))

        deduped = []
        prev_temp = None
        seen_minutes = set()
        for minute, temp in events:
            if minute in seen_minutes:
                continue
            seen_minutes.add(minute)
            if temp != prev_temp:
                deduped.append((minute, temp))
                prev_temp = temp

        data = []
        for minute, temp in deduped:
            data.extend([str(minute), str(temp)])

        count = len(deduped) * 2 + 5
        return [
            "H24", str(count), "#13", str(program_index),
            str(temp_eco_raw), str(temp_normal_raw), str(temp_warm_raw),
            *data,
        ]

    @staticmethod
    def validate_schedule(data, where=None) -> str | None:
        """Validate a schedule dict. Returns error string or None."""
        if not isinstance(data, dict):
            return "invalid_schedule"

        temps = data.get("temperatures")
        if not isinstance(temps, dict):
            if temps is None:
                if where is not None:
                    where.append('missing "temperatures"')
                return "missing_key"
            return FourHeatLiteApi._where(where, "temperatures", "invalid_schedule")
        for key in TEMPERATURE_NAMES:
            val = temps.get(key)
            if val is None:
                if where is not None:
                    where.append(f'missing "{key}"')
                return FourHeatLiteApi._where(where, "temperatures", "missing_key")
            try:
                val = float(val)
            except (TypeError, ValueError):
                return FourHeatLiteApi._where(where, f"temperatures, {key}", "invalid_temperature")
            if not 10.0 <= val <= 40.0:
                return FourHeatLiteApi._where(where, f"temperatures, {key}", "invalid_temperature")

        slots = data.get("slots")
        if not isinstance(slots, list):
            return "invalid_schedule"

        day_intervals: dict[str, list[tuple[int, int]]] = {}
        for n, slot in enumerate(slots, 1):
            if not isinstance(slot, dict):
                return FourHeatLiteApi._where(where, f"slot {n}", "invalid_schedule")

            days = slot.get("days")
            if not isinstance(days, list) or not days:
                return FourHeatLiteApi._where(where, f"slot {n}", "invalid_day")
            for d in days:
                if d not in DAY_NAMES:
                    return FourHeatLiteApi._where(where, f"slot {n}", "invalid_day")

            for req in ("from", "to"):
                if req not in slot:
                    if where is not None:
                        where.append(f'missing "{req}"')
                    return FourHeatLiteApi._where(where, f"slot {n}", "missing_key")
            for field in ("from", "to"):
                val = slot.get(field, "")
                if not isinstance(val, str):
                    return FourHeatLiteApi._where(where, f"slot {n}", "invalid_time")
                parts = val.split(":")
                if len(parts) != 2:
                    return FourHeatLiteApi._where(where, f"slot {n}", "invalid_time")
                try:
                    h, m = int(parts[0]), int(parts[1])
                except ValueError:
                    return FourHeatLiteApi._where(where, f"slot {n}", "invalid_time")
                end_of_day = field == "to" and val == "24:00"
                if not end_of_day and not (0 <= h <= 23 and 0 <= m <= 59):
                    return FourHeatLiteApi._where(where, f"slot {n}", "invalid_time")

            start_m = int(slot["from"].split(":")[0]) * 60 + int(slot["from"].split(":")[1])
            end_m = int(slot["to"].split(":")[0]) * 60 + int(slot["to"].split(":")[1])
            if start_m >= end_m:
                return FourHeatLiteApi._where(where, f"slot {n}", "invalid_time")

            tname = slot.get("band")
            if tname is None:
                if where is not None:
                    where.append('missing "band"')
                return FourHeatLiteApi._where(where, f"slot {n}", "missing_key")
            if tname not in TEMPERATURE_NAMES:
                if where is not None:
                    where.append(f'band "{tname}"')
                return FourHeatLiteApi._where(where, f"slot {n}", "invalid_band")

            for d in days:
                day_intervals.setdefault(d, []).append((start_m, end_m))

        for d, intervals in day_intervals.items():
            intervals.sort()
            for i in range(len(intervals) - 1):
                if intervals[i][1] > intervals[i + 1][0]:
                    return "overlapping_slots"

        return None
