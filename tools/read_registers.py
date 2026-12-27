#!/usr/bin/env python3
"""Read-only 4HEAT Lite register reader (TCP, host and port from tools/config.ini).

Usage:
  python3 read_registers.py --group 0c --from 0000 --to 00ff # snapshot 0c/0000..0c/00ff (module address 0c00..0cff, last byte sent)
  python3 read_registers.py                      # snapshot of the configured group and range -> snap-<timestamp>.csv
  python3 read_registers.py 0c81 0e016c 0e038c   # print specific registers
  python3 read_registers.py --diff snap-A.csv snap-B.csv  # registers whose value changed

Frame: ["2WC","1","03<register>"]. Reply: ["2WC","1","<record>"].
Record: register (hex) then value bytes; value is bytes 3-4 (chars 6..10).
0c81: byte 3 is an ASCII digit (liv_pot).
Only reads. Does not write to the stove.
"""
import argparse
import csv
import json
import math
import os
import socket
import sys
import time

from config import get as cfg
from rich.console import Console
from rich.progress import (
    BarColumn,
    MofNCompleteColumn,
    Progress,
    SpinnerColumn,
    TaskProgressColumn,
    TextColumn,
    TimeRemainingColumn,
)

# all posible values is --from 0000 --to ffff. 65536 registers. Would take around 22h.

HOST = cfg("stove", "host")
PORT = int(cfg("stove", "port"))
TIMEOUT = 3
SLEEP = 1  # seconds between requests, to avoid blocking the module
KNOWN_GROUPS = ("0c", "0e", "12")  # confirmed register groups
GROUP_ADDRESS_BYTES = {"0c": 1, "0e": 2, "12": 2}  # 0c addresses are 1 byte (0c81), 0e/12 are 2 bytes (0e016c, 12005a)
DEFAULT_GROUP = "0e"
FIRST_REGISTER = "0000"  # default snapshot range within the group; overridden by --from
LAST_REGISTER = "03ff"  # default snapshot range within the group; overridden by --to


def wire_address(register):
    """Address sent to the module: 0c uses its last byte (0c0081 -> 0c81), other groups use all 4 hex digits.

    A 4-digit address (already in module form, e.g. 0c81) is returned unchanged.
    """
    if len(register) != 6:
        return register
    group = register[:2]
    return group + register[6 - 2 * GROUP_ADDRESS_BYTES[group]:]


def default_range(group):
    if GROUP_ADDRESS_BYTES[group] == 1:
        return "0000", "00ff"
    return FIRST_REGISTER, LAST_REGISTER

BUSY_WAIT = 60  # seconds the script waits after an ERR reply before the next register (--busy-wait)
CSV_HEADER = ["timestamp", "register", "record", "val1_dec", "val2_dec", "val3_dec", "human1", "human2", "human3"]
# rows with these records are kept by --output, not retried
NO_RETRY_RECORDS = {"REQUEST_FAILED: err_reply", "REQUEST_FAILED: empty_reply"}
# older headers accepted by --output and migrated to CSV_HEADER
LEGACY_CSV_HEADERS = [
    ["timestamp", "register", "record", "value_hex", "value_dec", "min_dec", "max_dec", "scaled", "human"],
    ["timestamp", "register", "record", "value_hex", "value_dec", "scaled", "human"],
]
TEMP_REGISTERS = {"12005a", "120058", "120059", "12fff7", "12ffe0", "12ffe8"}  # temperatures stored in tenths of a degree


class ErrReply(Exception):
    """The module answered ["ERR",...], e.g. busy (N = 4)."""

    def __init__(self, reply):
        super().__init__(reply)
        self.reply = reply


def query(register):
    """Return (record, failure_reason). record is None on failure, reason is None on success."""
    time.sleep(SLEEP)
    s = socket.socket()
    s.settimeout(TIMEOUT)
    try:
        s.connect((HOST, PORT))
        s.send(json.dumps(["2WC", "1", "03" + register], separators=(",", ":")).encode())
        raw = b""
        while chunk := s.recv(65536):
            raw += chunk
            try:
                reply = json.loads(raw.decode())
            except ValueError:
                continue
            if isinstance(reply, list) and len(reply) > 2:
                if reply[0] == "ERR":
                    raise ErrReply(reply)
                if not reply[2]:
                    return None, "empty_reply"
                return reply[2], None
            return None, f"unexpected_reply: {raw.decode(errors='replace')}"
        if not raw:
            return None, "no_reply"
        return None, f"invalid_json: {raw.decode(errors='replace')}"
    except socket.timeout:
        return None, "timeout"
    except OSError as exc:
        return None, f"connection_error: {exc}"
    finally:
        s.close()


def fields(record):
    """Return the three 16-bit fields after the register address as ints: val1 (bytes 3-4), val2 (5-6), val3 (7-8). None when absent."""
    out = []
    for start in (6, 10, 14):
        if not record or len(record) < start + 4:
            out.append(None)
            continue
        try:
            out.append(int(record[start:start + 4], 16))
        except ValueError:
            out.append(None)
    return out


def label_for(register):
    """CSV register label (group + 4 hex digits) for a positional register, e.g. 0c81 -> 0c0081."""
    return register if len(register) == 6 else register[:2] + "00" + register[2:]


def now():
    """Timestamp for a CSV row, taken when the register is requested."""
    return time.strftime("%Y%m%d-%H%M%S")


def show(register, out):
    """Read one register and write its CSV row to out."""
    stamp = now()
    record, reason = read_register(wire_address(register))
    out.writerow(make_row(stamp, label_for(register), record, reason))
    pause_if_busy(reason)


def read_register(register):
    """Return (record, failure_reason) for register. record is None when the register has no record.

    A timeout, an empty reply or an ERR reply (module busy) is a failure. Call pause_if_busy()
    after the row is written, so an ERR waits BUSY_WAIT seconds before the next register.
    """
    try:
        record, reason = query(register)
    except ErrReply:
        return None, "err_reply"
    if record:
        return record, None
    return None, reason or "empty_reply"


def pause_if_busy(reason, progress=None, task=None):
    """After an ERR reply, wait BUSY_WAIT seconds. With a progress bar, its description shows the countdown.

    Call after the register's row is written.
    """
    if reason != "err_reply":
        return
    if progress is None:
        time.sleep(BUSY_WAIT)
        return
    label = progress.tasks[task].description
    remaining = BUSY_WAIT
    while remaining > 0:
        progress.update(task, description=f"ERR, busy wait {math.ceil(remaining)}s")
        step = min(1, remaining)
        time.sleep(step)
        remaining -= step
    progress.update(task, description=label)


def snapshot(group=DEFAULT_GROUP, start=None, end=None, out_dir="/tmp"):
    """Read every <group> record in start..end and write snap-<timestamp>.csv."""
    start, end = start or default_range(group)[0], end or default_range(group)[1]
    stamp = time.strftime("%Y%m%d-%H%M%S")
    path = os.path.abspath(os.path.join(out_dir, f"snap-{stamp}.csv"))
    print(f"writing snapshot to: {path}", flush=True)
    with open(path, "w", newline="") as f:
        out = csv.writer(f)
        out.writerow(CSV_HEADER)
        total = int(end, 16) - int(start, 16) + 1
        columns = [
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            BarColumn(),
            TaskProgressColumn(),
            MofNCompleteColumn(),
            TimeRemainingColumn(),
        ]
        with Progress(*columns, console=Console(stderr=True)) as progress:
            task = progress.add_task(f"{group}/{start}-{end}", total=total)
            for a in range(int(start, 16), int(end, 16) + 1):
                reg = f"{group}{a:04x}"
                stamp = now()
                record, reason = read_register(wire_address(reg))
                out.writerow(make_row(stamp, reg, record, reason))
                f.flush()
                progress.advance(task)
                pause_if_busy(reason, progress, task)
    print(f"snapshot written: {path}", flush=True)
    return path


def human_fields(reg, record):
    """Return (human1, human2, human3): each field as text, with the register's label rule applied to val1."""
    vals = fields(record)
    out = []
    for v in vals:
        if v is None:
            out.append("")
        else:
            if reg == "0e038c" and v >= 0x8000:
                v -= 0x10000
            out.append(str(v))
    if vals[0] is None:
        return out
    if reg == "0c0081":
        digit = int(record[6:8], 16)
        out[0] = str(digit - 0x30) if 0x30 <= digit <= 0x39 else ""
    elif reg in ("0e016c", "0e023f"):
        out[0] = "Auto" if vals[0] == vals[2] else str(vals[0])
    elif reg in TEMP_REGISTERS:
        out[0] = f"{vals[0] / 10:.1f} ºC"
    return out


def row_from_record(stamp, reg, record):
    """Build a CSV row (timestamp, register, record, val1..3, human1..3) from a record."""
    values = ["" if v is None else v for v in fields(record)]
    return [stamp, reg, record, *values, *human_fields(reg, record)]


def make_row(stamp, reg, record, reason):
    """Build a CSV row for register reg from read_register() output."""
    if record is None:
        return [stamp, reg, f"REQUEST_FAILED: {reason}"] + [""] * 6
    return row_from_record(stamp, reg, record)


def to_current(row, header):
    """Rebuild a row from an older header. The record is the source of truth."""
    cells = dict(zip(header, row))
    record = cells["record"]
    if record.startswith("REQUEST_FAILED"):
        return [cells["timestamp"], cells["register"], record] + [""] * 6
    return row_from_record(cells["timestamp"], cells["register"], record)


def save_csv(path, rows):
    """Rewrite path with the header and rows, via a temp file so a crash keeps the old file."""
    tmp = path + ".tmp"
    with open(tmp, "w", newline="") as f:
        out = csv.writer(f)
        out.writerow(CSV_HEADER)
        out.writerows(rows)
    os.replace(tmp, path)


def complete(path, group, start, end):
    """Retry rows with no value, then read registers in start..end missing from path.

    Rows with an empty val1_dec are re-read in place. Missing registers are
    appended at the end. The file is saved after each register.
    """
    if not os.path.isfile(path):
        save_csv(path, [])
    with open(path, newline="") as f:
        reader = csv.reader(f)
        header = next(reader, None)
        if header not in [CSV_HEADER] + LEGACY_CSV_HEADERS:
            sys.exit(f"{path}: header is {header}, expected {CSV_HEADER}")
        rows = [row for row in reader]
    if header != CSV_HEADER:
        rows = [to_current(row, header) for row in rows]
        save_csv(path, rows)
    rows = [row + [""] * (len(CSV_HEADER) - len(row)) for row in rows]
    present = {row[1] for row in rows}
    registers = [f"{group}{a:04x}" for a in range(int(start, 16), int(end, 16) + 1)]
    in_range = set(registers)
    missing = [reg for reg in registers if reg not in present]
    failed = [
        i for i, row in enumerate(rows)
        if row[3] == "" and row[1] in in_range and row[2] not in NO_RETRY_RECORDS
    ]
    print(f"completing: {path}  retry={len(failed)}  missing={len(missing)}", flush=True)

    columns = [
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        TaskProgressColumn(),
        MofNCompleteColumn(),
        TimeRemainingColumn(),
    ]
    with Progress(*columns, console=Console(stderr=True)) as progress:
        task = progress.add_task(f"complete {path}", total=len(failed) + len(missing))
        for i in failed:
            reg = rows[i][1]
            stamp = now()
            record, reason = read_register(wire_address(reg))
            rows[i] = make_row(stamp, reg, record, reason)
            save_csv(path, rows)
            progress.advance(task)
            pause_if_busy(reason, progress, task)
        for reg in missing:
            stamp = now()
            record, reason = read_register(wire_address(reg))
            row = make_row(stamp, reg, record, reason)
            rows.append(row)
            with open(path, "a", newline="") as f:
                csv.writer(f).writerow(row)
            progress.advance(task)
            pause_if_busy(reason, progress, task)
    print(f"completed: {path}", flush=True)
    return path


def diff(a_path, b_path):
    """Print registers whose val1_dec differs between two snapshot CSVs."""
    def load(p):
        with open(p, newline="") as f:
            return {row["register"]: row["val1_dec"] for row in csv.DictReader(f)}
    a, b = load(a_path), load(b_path)
    for reg in sorted(set(a) | set(b)):
        if a.get(reg) != b.get(reg):
            print(f"{reg}  {a.get(reg)} -> {b.get(reg)}")


def main(argv):
    global HOST, PORT, TIMEOUT, SLEEP, BUSY_WAIT
    parser = argparse.ArgumentParser(description="Read-only 4HEAT Lite register reader.")
    parser.add_argument("registers", nargs="*", help="print these 0e/0c registers, e.g. 0c81 0e016c")
    parser.add_argument("--group", default=DEFAULT_GROUP, choices=KNOWN_GROUPS, help=f"register group of the snapshot (default {DEFAULT_GROUP})")
    parser.add_argument("--from", dest="start", default=None, help="first address of the snapshot within the group (default 00 for 0c, else 0000)")
    parser.add_argument("--to", dest="end", default=None, help="last address of the snapshot within the group (default ff for 0c, else 03ff)")
    parser.add_argument("--diff", nargs=2, metavar=("A", "B"), help="registers whose value changed between two snapshots")
    parser.add_argument("--host", default=HOST, help=f"module host (default {HOST})")
    parser.add_argument("--port", type=int, default=PORT, help=f"module TCP port (default {PORT})")
    parser.add_argument("--timeout", type=float, default=TIMEOUT, help=f"seconds per connection (default {TIMEOUT})")
    parser.add_argument("--sleep", type=float, default=SLEEP, help=f"seconds before each request (default {SLEEP})")
    parser.add_argument("--busy-wait", type=float, default=BUSY_WAIT, help=f"seconds to wait after an ERR reply before the next register (default {BUSY_WAIT})")
    parser.add_argument("--output", dest="complete", metavar="CSV", help="snapshot CSV to create or complete: retry rows with no value and add registers in --from..--to missing from it; creates CSV if missing; rewrites CSV. Conflicts with --diff and positional registers")
    args = parser.parse_args(argv)
    HOST, PORT, TIMEOUT, SLEEP, BUSY_WAIT = args.host, args.port, args.timeout, args.sleep, args.busy_wait
    out_dir = "/tmp"
    if args.start is None:
        args.start = default_range(args.group)[0]
    if args.end is None:
        args.end = default_range(args.group)[1]

    if not args.diff and not args.registers:
        max_address = 0xFF if GROUP_ADDRESS_BYTES[args.group] == 1 else 0xFFFF
        for name, value in (("--from", args.start), ("--to", args.end)):
            if len(value) != 4 or not all(c in "0123456789abcdefABCDEF" for c in value):
                parser.error(f"{name} must be 4 hex digits, e.g. 0899 (got {value!r})")
            if int(value, 16) > max_address:
                parser.error(f"{name} {value} is above {max_address:04x} for group {args.group}")
        if int(args.start, 16) > int(args.end, 16):
            parser.error(f"--from {args.start} is after --to {args.end}")

    if args.complete:
        if args.diff or args.registers:
            parser.error("--output only applies to snapshot mode")

    if args.diff:
        diff(*args.diff)
    elif args.registers:
        out = csv.writer(sys.stdout)
        out.writerow(CSV_HEADER)
        for reg in args.registers:
            show(reg, out)
    elif args.complete:
        if os.path.isfile(args.complete):
            if not sys.stdin.isatty():
                sys.exit(f"{args.complete} exists; run interactively to choose complete or overwrite")
            answer = input(f"{args.complete} exists. [c]omplete or [o]verwrite? ").strip().lower()
            if answer == "o":
                os.remove(args.complete)
            elif answer != "c":
                sys.exit("aborted")
        complete(args.complete, args.group, args.start, args.end)
    else:
        snapshot(args.group, args.start, args.end, out_dir=out_dir)


if __name__ == "__main__":
    main(sys.argv[1:])
