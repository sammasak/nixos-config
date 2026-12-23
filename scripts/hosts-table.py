#!/usr/bin/env python3
"""Read the hosts table (flake-modules/hosts.nix) as text, without Nix.

Its callers are the Justfile's HOST recipes and scripts/ssh-known-hosts-verify.sh. An entry is a `    <name> = {`
line; its host directory is the first `hostDir = "..."` on that line, else the name (hosts-option.nix's default).
scripts/test-ssh-known-hosts.py holds the names to the evaluated deploy nodes and the directories to their hostNames.

  hosts-table.py nodes        the entry names, one per line
  hosts-table.py hostnames    the host directories (= hostNames), one per line
  hosts-table.py check NAME   exit 0 if NAME is an entry, else 1 naming the entries

Exit 2 when no entry can be read, before the arguments are looked at. HOSTS_TABLE overrides the file (the test's seeds).
"""

import os
import re
import sys
from pathlib import Path

ENTRY = re.compile(r"    ([A-Za-z0-9][A-Za-z0-9-]*) = \{")
HOST_DIR = re.compile(r'hostDir = "([^"]+)"')


def read_entries(table: str) -> list[tuple[str, str]]:
    try:
        with open(table, "rb") as f:
            text = f.read().decode("utf-8", "surrogateescape")
    except FileNotFoundError:
        return []
    except OSError as e:
        print(f"hosts-table: {table}: {e.strerror}", file=sys.stderr)
        return []
    entries = []
    for line in text.split("\n"):
        if entry := ENTRY.match(line):
            dir_match = HOST_DIR.search(line)
            entries.append((entry.group(1), dir_match.group(1) if dir_match else entry.group(1)))
    return entries


def main(argv: list[str]) -> int:
    table = os.environ.get("HOSTS_TABLE") or str(Path(__file__).resolve().parent.parent / "flake-modules/hosts.nix")
    entries = read_entries(table)
    if not entries:
        print(f"hosts-table: no entry read from {table}", file=sys.stderr)
        return 2
    names = [n for n, _ in entries]
    command = argv[0] if argv else ""
    if command in ("nodes", "hostnames"):
        column = 0 if command == "nodes" else 1
        sys.stdout.buffer.write("".join(f"{e[column]}\n" for e in entries).encode("utf-8", "surrogateescape"))
        return 0
    if command == "check" and len(argv) == 2:
        if argv[1] in names:
            return 0
        print(f"unknown host '{argv[1]}': not an entry of flake-modules/hosts.nix ({' '.join(names)})", file=sys.stderr)
        return 1
    print("usage: hosts-table.py nodes|hostnames|check NAME", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
