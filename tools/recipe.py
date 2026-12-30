#!/usr/bin/env python3
"""Read combustion recipes 1-4 from the stove module."""
import argparse
import os
import sys
import time

import read_registers
from read_registers import fields, pause_if_busy, read_register

RECIPES = (1, 2, 3, 4)
BLOCK = 0x10  # per-recipe stride for codes stored in a block
SINGLE = 1  # per-recipe stride for codes stored one register per recipe
ATTEMPTS = 3  # reads per register; timeouts are expected
SLEEP = 0.5  # seconds before each query, to avoid blocking the module

# (code, recipe-1 register address, stride, verified, note)
RECIPE_CODES = [
    ("C01", 0x180A, BLOCK, True, "Ignition power"),
    ("C02", 0x180B, BLOCK, True, "Stabilization power"),
    ("C03", 0x180C, BLOCK, True, "Power 1"),
    ("C04", 0x180D, BLOCK, True, "Power 2"),
    ("C05", 0x180E, BLOCK, True, "Power 3"),
    ("C06", 0x180F, BLOCK, True, "Power 4"),
    ("C07", 0x1810, BLOCK, True, "Power 5"),
    ("C08", 0x1811, BLOCK, True, "Power 6"),
    ("C10", 0x1813, BLOCK, True, "Second ignition power"),
    ("C11", 0x1814, BLOCK, True, "Modulation power"),
    ("V01", 0x184A, BLOCK, True, "Ignition fan speed"),
    ("V02", 0x184B, BLOCK, True, "Stabilization fan speed"),
    ("V03", 0x184C, BLOCK, True, "Power 1 fan speed"),
    ("V04", 0x184D, BLOCK, True, "Power 2 fan speed"),
    ("V05", 0x184E, BLOCK, True, "Power 3 fan speed"),
    ("V06", 0x184F, BLOCK, True, "Power 4 fan speed"),
    ("V07", 0x1850, BLOCK, True, "Power 5 fan speed"),
    ("V08", 0x1851, BLOCK, True, "Power 6 fan speed"),
    ("V09", 0x1852, BLOCK, True, "Extinction fan speed"),
    ("V10", 0x1853, BLOCK, True, "Second ignition fan speed"),
    ("V11", 0x1854, BLOCK, True, "Modulation fan speed"),
    ("V24", 0x1855, BLOCK, True, "Ignition pre-heat fan speed"),
    ("P57", 0x04D1, SINGLE, True, "Max auger on time"),
    ("P192", 0x04D5, SINGLE, True, "Combustion fan change in periodic cleaning"),
    ("P193", 0x04D9, SINGLE, True, "Auger change in periodic cleaning (signed)"),
    ("T84", 0x0461, SINGLE, True, "Working time before automatic extinction"),
    ("T87", 0x0429, SINGLE, True, "Cleaning motor pause"),
    ("T201", 0x1ACA, BLOCK, True, "Periodic cleaning start delay"),
    ("T202", 0x1AD2, BLOCK, True, "Periodic cleaning repeat interval"),
    ("T203", 0x1ACB, BLOCK, False, "Periodic cleaning duration power 1; not verified on panel"),
    ("T204", 0x1ACC, BLOCK, False, "Periodic cleaning duration power 2; not verified on panel"),
    ("T205", 0x1ACD, BLOCK, False, "Periodic cleaning duration power 3; not verified on panel"),
    ("T206", 0x1ACE, BLOCK, False, "Periodic cleaning duration power 4; not verified on panel"),
    ("T207", 0x1ACF, BLOCK, False, "Periodic cleaning duration power 5; not verified on panel"),
    ("T208", 0x1AD0, BLOCK, False, "Periodic cleaning duration power 6; not verified on panel"),
    ("T211", 0x1AD1, BLOCK, False, "Periodic cleaning duration modulation; not verified on panel"),
]


SETTINGS = [
    ("visible_recipes", "0e0172", "P04 Number of recipes visible to the user", True),
    ("current_recipe", "0e0169", "P08 Active combustion recipe", True),
]
HEATING_FAN = {n: f"0e0{0x243 + n - 1:03x}" for n in range(1, 7)}  # F01-F06, heating fan speed per power
# air flow per level: FL19 (ignition), 0e194a (stabilization, 400 in /tmp/recipe), FL22-FL27 (power 1-6)
AIR_FLOW = {"ignition": "0e0320", "stabilization": "0e194a", "modulation": "0e1954"}
AIR_FLOW.update({f"power{n}": f"0e{0x194b + n:04x}" for n in range(1, 7)})
AIR_FLOW_CODE = {"ignition": "FL19", "power1": "FL22", "power2": "FL23", "power3": "FL24", "power4": "FL25",
                 "power5": "FL26", "power6": "FL27", "modulation": "FL30"}
# (level, power code, combustion fan code); power codes are None where the level has no auger setting
LEVELS = [
    ("ignition", "C01", "V01"),
    ("stabilization", "C02", "V02"),
    ("power1", "C03", "V03"),
    ("power2", "C04", "V04"),
    ("power3", "C05", "V05"),
    ("power4", "C06", "V06"),
    ("power5", "C07", "V07"),
    ("power6", "C08", "V08"),
    ("second_ignition", "C10", "V10"),
    ("modulation", "C11", "V11"),
    ("extinction", None, "V09"),
    ("preheat", None, "V24"),
]
PERIODIC_CLEANING = [  # (path under periodic_cleaning, code, description)
    (("max_auger_on_time",), "P57", "Max auger on time; 0 = P05 is used"),
    (("cleaning_fan_change",), "P192", "Combustion fan change during periodic cleaning (%, per recipe)"),
    (("cleaning_auger_change",), "P193", "Auger change during periodic cleaning (%, per recipe)"),
    (("start_delay",), "T201", "Delay before first periodic cleaning (A62=1)"),
    (("interval",), "T202", "Repeat interval of periodic cleaning (A62=1)"),
    *[(("duration", f"power{n}"), f"T{202 + n}", None) for n in range(1, 7)],
    (("duration", "modulation"), "T211", None),
]
PERIODIC_DURATION_NOTE = "Duration of periodic cleaning per power, seconds (A62=1)"
LEVEL_CODES = {name: (power, fan) for name, power, fan in LEVELS}
TIMERS = [  # (path under timers, code, description)
    (("working_time_before_extinction",), "T84", "Working time before automatic extinction"),
    (("cleaning_motor_pause",), "T87", "Pause of the cleaning motor between runs"),
]
LEGEND = """# Legend (one line per field):
#   field: <code> <register> <status>  unit
#   power          = auger power (C code), s in time mode / RPM in encoder mode
#   combustion_fan = combustion fan speed (V code), V / RPM
#   air_flow       = air flow target (FL code), nr; same for every recipe
#   heating_fan    = heating fan voltage (F code), V; same for every recipe
#   status: unverified = register mapping not confirmed in docs/REGISTERS.csv; value may be read from the wrong address
#   Register addresses are per recipe block (base + stride * (recipe - 1)).
"""


def recipe_address(entry, recipe):
    """Register label (0e + 4 hex digits) for a code in a recipe."""
    _, base, step, _, _ = entry
    return f"0e{base + step * (recipe - 1):04x}"


def signed(value):
    return value - 0x10000 if value >= 0x8000 else value


def read_with_retries(register):
    """Return (record, reason). An ERR reply (module busy) waits BUSY_WAIT and is not retried at once."""
    record, reason = None, "no_reply"
    for _ in range(ATTEMPTS):
        time.sleep(SLEEP)
        record, reason = read_register(register)
        if record:
            return record, None
        pause_if_busy(reason)
        if reason == "err_reply":
            break
    return None, reason or "no_reply"


def read_code(entry, recipe):
    """Return a dict with the code's register, value (None on failure) and flags."""
    code, _, _, verified, note = entry
    register = recipe_address(entry, recipe)
    record, reason = read_with_retries(register)
    print(f"recipe{recipe} {register} {code}: {'ok' if record else reason}", file=sys.stderr, flush=True)
    value = fields(record)[0] if record else None
    if value is not None:
        value = signed(value)
    return {
        "code": code,
        "register": register,
        "value": value,
        "verified": verified,
        "note": note,
        "reason": None if value is not None else (reason or "no_reply"),
    }


def read_recipe(recipe):
    return [read_code(entry, recipe) for entry in RECIPE_CODES]


def read_value(register):
    """Read one 0e register with retries. Returns (value, reason); value None on failure."""
    record, reason = read_with_retries(register)
    print(f"{register}: {'ok' if record else reason}", file=sys.stderr, flush=True)
    if not record:
        return None, reason
    return signed(fields(record)[0]), None


def read_settings():
    """Read visible_recipes (P04) and current_recipe (P08)."""
    out = {}
    for code, register, note, _ in SETTINGS:
        value, reason = read_value(register)
        out[code] = {"register": register, "value": value, "note": note, "reason": reason}
    return out


def read_fans():
    """Read heating fan (F, per power) and air flow (FL, per level). Not recipe-dependent."""
    heating = {n: read_value(HEATING_FAN[n])[0] for n in HEATING_FAN}
    air = {level: read_value(register)[0] for level, register in AIR_FLOW.items()}
    return heating, air


def recipe_document(rows, heating, air):
    """Levels and periodic cleaning for one recipe. rows is the read_recipe() list keyed by code."""
    by_code = {row["code"]: row for row in rows}
    levels = {}
    for name, power, fan in LEVELS:
        entry = {}
        if power:
            entry["power"] = by_code[power]["value"]
        entry["combustion_fan"] = by_code[fan]["value"]
        if name in air:
            entry["air_flow"] = air[name]
        if name.startswith("power"):
            entry["heating_fan"] = heating[int(name[len("power"):])]
        levels[name] = entry
    return {
        "levels": levels,
        "periodic_cleaning": nested_values(PERIODIC_CLEANING, by_code),
        "timers": nested_values(TIMERS, by_code),
    }


def nested_values(mapping, by_code):
    out = {}
    for path, code, _ in mapping:
        target = out
        for key in path[:-1]:
            target = target.setdefault(key, {})
        target[path[-1]] = by_code[code]["value"]
    return out


def backup_data(recipes):
    data = {"timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"), "settings": {}, "recipes": {}}
    for code, info in read_settings().items():
        data["settings"][code] = info["value"]
    heating, air = read_fans()
    for recipe in recipes:
        data["recipes"][recipe] = recipe_document(read_recipe(recipe), heating, air)
    return data


def format_value(value):
    return "null" if value is None else str(value)


def unverified_suffix(verified):
    return "" if verified else " unverified"


def code_label(code, recipe):
    """'<code> <register>' for a recipe-dependent code in the given recipe block, plus 'unverified' when not confirmed."""
    entry = next(e for e in RECIPE_CODES if e[0] == code)
    return f"{code} {recipe_address(entry, recipe)}{unverified_suffix(entry[3])}"


def level_comment(name, recipe):
    power, fan = LEVEL_CODES[name]
    parts = [code_label(power, recipe)] if power else []
    parts.append(code_label(fan, recipe))
    if name in AIR_FLOW:
        parts.append(f"{AIR_FLOW_CODE.get(name, '')} {AIR_FLOW[name]}".strip())
    if name.startswith("power"):
        n = int(name[len("power"):])
        parts.append(f"F0{n} {HEATING_FAN[n]}")
    return ", ".join(parts)


def setting_label(code):
    _, register, note, verified = next(s for s in SETTINGS if s[0] == code)
    return f"{note} | {register}{unverified_suffix(verified)}"


def render_levels(levels, recipe):
    """One flow-style line per level with inline codes. Values are right-aligned per field; a missing power is blank-padded."""
    fields_order = ("power", "combustion_fan", "air_flow", "heating_fan")
    widths = {f: max((len(format_value(lv[f])) for lv in levels.values() if f in lv), default=1) for f in fields_order}
    name_width = max(len(name) for name in levels) + 2
    lines = []
    for name, entry in levels.items():
        parts = []
        for f in fields_order[1:]:
            if f in entry:
                parts.append(f"{f}: {format_value(entry[f]):>{widths[f]}}")
        body = ", ".join(parts)
        if "power" in entry:
            body = f"power: {format_value(entry['power']):>{widths['power']}}, {body}"
        else:
            body = " " * (len("power: ") + widths["power"] + 2) + body
        lines.append(f"      {name + ':':<{name_width}}{{ {body} }} # {level_comment(name, recipe)}")
    return lines


def render_mapping(values, comments, indent, prefix=()):
    """Block-style mapping; a path with a comment gets it on the same line (leaf value or nested header)."""
    pad = " " * indent
    leaves = [f"{key}: {format_value(value)}" for key, value in values.items() if not isinstance(value, dict)]
    width = indent + max((len(text) for text in leaves), default=0) + 2
    lines = []
    for key, value in values.items():
        path = prefix + (key,)
        if isinstance(value, dict):
            header = f"{pad}{key}:"
            if path in comments:
                header = f"{header} # {comments[path]}"
            lines.append(header)
            lines += render_mapping(value, comments, indent + 2, path)
            continue
        text = f"{pad}{key}: {format_value(value)}"
        if path in comments:
            text = f"{text:<{width}}# {comments[path]}"
        lines.append(text)
    return lines


def render_document(data):
    lines = [LEGEND.rstrip("\n"), f"timestamp: '{data['timestamp']}'", "settings:"]
    for code, value in data["settings"].items():
        lines.append(f"  {code}: {format_value(value)}  # {setting_label(code)}")
    lines.append("recipes:")
    for number, recipe in data["recipes"].items():
        lines.append(f"  {number}:")
        lines.append("    levels:")
        lines += render_levels(recipe["levels"], number)
        lines.append("    periodic_cleaning:")
        comments = {path: " ".join(filter(None, [code_label(code, number), desc])) for path, code, desc in PERIODIC_CLEANING}
        comments[("duration",)] = PERIODIC_DURATION_NOTE
        lines += render_mapping(recipe["periodic_cleaning"], comments, indent=6)
        lines.append("    timers:")
        comments = {path: " ".join(filter(None, [code_label(code, number), desc])) for path, code, desc in TIMERS}
        lines += render_mapping(recipe["timers"], comments, indent=6)
    return "\n".join(lines) + "\n"


def render_backup(recipes):
    return render_document(backup_data(recipes))


def confirm_overwrite(path):
    """Ask before replacing an existing file. Stops without changes when not confirmed."""
    if not os.path.exists(path):
        return
    if not sys.stdin.isatty():
        sys.exit(f"ERROR: {path} exists; run interactively to confirm overwrite")
    answer = input(f"{path} exists. Overwrite? [y/N] ")
    if answer.strip().lower() not in ("y", "yes"):
        sys.exit("aborted, file not changed")


def save_output(path, text):
    with open(path, "w") as f:
        f.write(text)
    print(f"written: {path}")


class HelpOnErrorParser(argparse.ArgumentParser):
    """Print the full help on usage errors, then the error line."""

    def error(self, message):
        self.print_help(sys.stderr)
        self.exit(2, f"\n{self.prog}: error: {message}\n")


EPILOG = """Usage:
  python3 tools/recipe.py --read --recipe 2                       # print settings and recipe 2 as YAML
  python3 tools/recipe.py --read --recipe all --output out.yaml   # save all recipes as YAML (asks before overwrite)
"""


def main():
    parser = HelpOnErrorParser(description=__doc__, epilog=EPILOG, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--read", action="store_true", required=True,
                        help="read recipes from the stove and print or save them as YAML")
    parser.add_argument("--recipe", required=True, choices=["1", "2", "3", "4", "all"],
                        help="recipe to read: 1-4, or all")
    parser.add_argument("--output", metavar="PATH", help="save YAML to PATH instead of printing it")
    parser.add_argument("--busy-wait", type=float, default=read_registers.BUSY_WAIT,
                        help=f"seconds to wait after an ERR reply before the next register (default {read_registers.BUSY_WAIT})")
    args = parser.parse_args()
    read_registers.BUSY_WAIT = args.busy_wait
    selected = list(RECIPES) if args.recipe == "all" else [int(args.recipe)]

    if args.output:
        confirm_overwrite(args.output)
        save_output(args.output, render_backup(selected))
    else:
        print(render_backup(selected), end="")


if __name__ == "__main__":
    main()
