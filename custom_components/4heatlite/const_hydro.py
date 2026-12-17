"""Hydro stove constants: the info registers the stove filemap declares for hydro sensors."""

# Hydro info registers, as declared in the stove filemap (comandi_log).
# Key: sensor key. Value: (query, record prefix, kind).
# kind "temp" uses the stove's temperature divisor; "mbar" is raw mbar, converted to bar.
HYDRO_REGISTERS = {
    "boiler_temp": ('["2WC","1","0312fffc"]', "12fffc", "temp"),
    "room_temp": ('["2WC","1","0312fff7"]', "12fff7", "temp"),
    "flow_temp_1": ('["2WC","1","0312ffe4"]', "12ffe4", "temp"),
    "dhw_temp": ('["2WC","1","0312ffe2"]', "12ffe2", "temp"),
    "water_pressure": ('["2WC","1","0312fffb"]', "12fffb", "mbar"),
    "buffer_temp": ('["2WC","1","0312fffa"]', "12fffa", "temp"),
    "bottom_buffer_temp": ('["2WC","1","0312fff8"]', "12fff8", "temp"),
    "collector_temp": ('["2WC","1","0312fff9"]', "12fff9", "temp"),
    "external_temp": ('["2WC","1","0312fff6"]', "12fff6", "temp"),
}
