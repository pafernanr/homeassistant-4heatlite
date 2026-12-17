#!/usr/bin/env python3
"""Generate candidate registers for docs/REGISTERS.csv.

A candidate is a register whose record min/max (secrets/fix-registers snapshots)
exactly matches the manual min/max of a code. Registers already assigned to a
code in docs/REGISTERS.csv are excluded.

Writes:
  docs/REGISTERS_CANDIDATES.csv  one row per (code, candidate)
  docs/REGISTERS.csv             candidates column set to the candidate count
"""
import csv
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "secrets" / "fix-registers"
REGISTERS = ROOT / "docs" / "REGISTERS.csv"
SIDECAR = ROOT / "docs" / "REGISTERS_CANDIDATES.csv"


def load_records():
    records = {}
    for name, prefix in (("registers-group-0e.csv", "0e"), ("registers-group-12.csv", "12")):
        with open(FIX / name, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                if row["min_dec"] == "" or row["register"] in ("0e0000", "120000"):
                    continue
                reg = prefix + row["register"][2:]
                records[reg] = (row["min_dec"], row["max_dec"])
    return records


def main():
    records = load_records()
    with open(REGISTERS, newline="", encoding="utf-8") as f:
        reader = list(csv.reader(f))
    header, body = reader[0], reader[1:]
    assigned = {row[6] for row in body if row[6]}

    by_range = {}
    for reg, rng in sorted(records.items()):
        if rng == ("0", "0") or reg in assigned:
            continue
        by_range.setdefault(rng, []).append(reg)

    sidecar_rows = []
    for row in body:
        if row[6]:
            row[8] = ""
            continue
        rng = (row[3], row[4])
        cands = by_range.get(rng, [])
        row[8] = str(len(cands)) if cands else ""
        sidecar_rows.extend((row[1], reg) for reg in cands)

    with open(REGISTERS, "w", newline="", encoding="utf-8") as f:
        csv.writer(f, lineterminator="\n").writerows([header] + body)
    with open(SIDECAR, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["code", "candidate"])
        w.writerows(sidecar_rows)
    print(f"candidates rows: {len(sidecar_rows)}")


if __name__ == "__main__":
    main()
