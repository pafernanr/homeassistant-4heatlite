#!/usr/bin/env python3
"""Read values from tools/config.ini. Usage: config.py SECTION KEY"""
import configparser
import os
import sys

PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.ini")


def get(section, key):
    if not os.path.isfile(PATH):
        sys.exit(f"ERROR: {PATH} not found. Copy tools/config.ini.dist to tools/config.ini and fill it in.")
    parser = configparser.ConfigParser(interpolation=None)
    parser.read(PATH)
    value = parser.get(section, key, fallback="").strip()
    if not value:
        sys.exit(f"ERROR: [{section}] {key} is not set in {PATH}")
    return value


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("usage: config.py SECTION KEY")
    print(get(sys.argv[1], sys.argv[2]))
