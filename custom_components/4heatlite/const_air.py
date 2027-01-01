"""Air stove constants: combustion, heating and fan registers (filemap 0e/0c groups)."""

# state_info: byte 3 is the running power level as an ASCII digit (liv_pot).
# 0e/016c stays at the max on Lasian, so it is the set point only.
QUERY_MODULE_INFO = '["2WC","1","030c81"]'
REGISTER_MODULE_INFO = "0c81"
# Fan levels the 4HEAT filemap declares, polled over TCP: data key -> 0e register.
# The panel's fan setting is not among them (see DEFAULT_FAN_REGISTER).
FAN_REGISTERS = {
    "ducted_fan_1": "0e0266",
    "ducted_fan_2": "0e027e",
}
# The register the panel's fan setting lives in: 0e038c (-7..+7) on Ferlux and
# Lasian stoves. The number entity is created on it.
DEFAULT_FAN_REGISTER = "0e038c"

REGISTER_POWER = "0e016c"
REGISTER_HEATING = "0e023f"
# Mirror of the heating setting whose last 2 bytes are the heating level in use.
REGISTER_LIVE_HEATING = "0e4e22"
# Thermostat in use (0e/02a2): 0 off, 1 local, 2 remote1, 3 remote2.
REGISTER_THERMOSTAT = "0e02a2"
# Remote zones: set point register and probe register. The set point is written
# only with the zone selected as thermostat in use.
REMOTE_ZONE_REGISTERS = {
    "remote1": ("120058", "12ffe0"),
    "remote2": ("120059", "12ffe8"),
}
# Set point register of each remote thermostat selector (2 remote1, 3 remote2).
REMOTE_SETPOINT_REGISTERS = {2: "120058", 3: "120059"}
# Data key of the set point of each thermostat in use (selector value); off (0) has none.
THERMOSTAT_TARGET_KEYS = {1: "target_temp", 2: "remote1_target", 3: "remote2_target"}
# Data key of each remote probe, shared with the Remote Room Temperature sensors.
REMOTE_PROBE_KEYS = {"remote1": "remote_room_temp", "remote2": "remote_room_temp_2"}
# P03: manual combustion steps. The Auto slot is one above it.
REGISTER_STEPS = "0e0171"
# A04: 1 = heating is automatic only (the heating menu is hidden on the panel).
REGISTER_AUTOMATIC_HEATING = "0e023c"
