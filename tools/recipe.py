#!/usr/bin/env python3
"""Read combustion recipes 1-4 from the stove module."""
import argparse
import os
import sys
import time

import yaml

from read_registers import fields, read_register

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
    ("T203", 0x1ACB, BLOCK, False, "Periodic cleaning duration power 1; T203/T211 both 10 in recipe 1, order by pattern"),
    ("T204", 0x1ACC, BLOCK, True, "Periodic cleaning duration power 2"),
    ("T205", 0x1ACD, BLOCK, True, "Periodic cleaning duration power 3"),
    ("T206", 0x1ACE, BLOCK, True, "Periodic cleaning duration power 4"),
    ("T207", 0x1ACF, BLOCK, True, "Periodic cleaning duration power 5"),
    ("T208", 0x1AD0, BLOCK, True, "Periodic cleaning duration power 6"),
    ("T211", 0x1AD1, BLOCK, False, "Periodic cleaning duration modulation; T203/T211 both 10 in recipe 1, order by pattern"),
]


SETTINGS = [
    ("visible_recipes", "0e0172", "P04 Number of recipes visible to the user"),
    ("current_recipe", "0e0169", "P08 Active combustion recipe"),
]
HEATING_FAN = {n: f"0e0{0x243 + n - 1:03x}" for n in range(1, 7)}  # F01-F06, heating fan speed per power
# air flow per level: FL19 (ignition), 0e194a (stabilization, 400 in /tmp/recipe), FL22-FL27 (power 1-6)
AIR_FLOW = {"ignition": "0e0320", "stabilization": "0e194a", "modulation": "0e1954"}
AIR_FLOW.update({f"power{n}": f"0e{0x194b + n:04x}" for n in range(1, 7)})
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
PERIODIC_CLEANING = {"P57": "max_auger_on_time", "P192": "cleaning_fan_change", "P193": "cleaning_auger_change"}
TIMERS = {"T84": "working_time_before_extinction", "T87": "cleaning_motor_pause"}


def recipe_address(entry, recipe):
    """Register label (0e + 4 hex digits) for a code in a recipe."""
    _, base, step, _, _ = entry
    return f"0e{base + step * (recipe - 1):04x}"


def signed(value):
    return value - 0x10000 if value >= 0x8000 else value


def read_code(entry, recipe):
    """Return a dict with the code's register, value (None on failure) and flags."""
    code, _, _, verified, note = entry
    register = recipe_address(entry, recipe)
    for _ in range(ATTEMPTS):
        time.sleep(SLEEP)
        record, reason = read_register(register)
        if record:
            break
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
    record, reason = None, "no_reply"
    for _ in range(ATTEMPTS):
        time.sleep(SLEEP)
        record, reason = read_register(register)
        if record:
            break
    if not record:
        return None, reason or "no_reply"
    return signed(fields(record)[0]), None


def read_settings():
    """Read visible_recipes (P04) and current_recipe (P08)."""
    out = {}
    for code, register, note in SETTINGS:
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
        "periodic_cleaning": {name: by_code[code]["value"] for code, name in PERIODIC_CLEANING.items()},
        "timers": {name: by_code[code]["value"] for code, name in TIMERS.items()},
    }


def backup_data(recipes):
    data = {"timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"), "settings": {}, "recipes": {}}
    for code, info in read_settings().items():
        data["settings"][code] = info["value"]
    heating, air = read_fans()
    for recipe in recipes:
        data["recipes"][recipe] = recipe_document(read_recipe(recipe), heating, air)
    return data


def render_backup(recipes):
    return yaml.safe_dump(backup_data(recipes), sort_keys=False, allow_unicode=True)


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
    args = parser.parse_args()
    selected = list(RECIPES) if args.recipe == "all" else [int(args.recipe)]

    if args.output:
        confirm_overwrite(args.output)
        save_output(args.output, render_backup(selected))
    else:
        print(render_backup(selected), end="")


if __name__ == "__main__":
    main()
