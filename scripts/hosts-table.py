#!/usr/bin/env python3
"""The hosts table (flake-modules/hosts.nix) read as text, without Nix, for the Justfile's HOST recipes and
scripts/ssh-known-hosts-verify.sh: an entry is a `    <name> = {` line; its host directory is the first
`hostDir = "..."` on that line, else the name (hosts-option.nix's default). scripts/test-ssh-known-hosts.py holds the
names to the evaluated deploy nodes and the directories to their hostNames.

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


def rows(table: Path) -> list[tuple[str, str]]:
    try:
        text = table.read_bytes().decode("utf-8", "surrogateescape")
    except OSError:
        return []
    found = []
    for line in text.split("\n"):
        if m := ENTRY.match(line):
            d = HOST_DIR.search(line)
            found.append((m.group(1), d.group(1) if d else m.group(1)))
    return found


def main(argv: list[str]) -> int:
    table = Path(os.environ.get("HOSTS_TABLE") or Path(__file__).resolve().parent.parent / "flake-modules/hosts.nix")
    entries = rows(table)
    if not entries:
        print(f"hosts-table: no entry read from {table}", file=sys.stderr)
        return 2
    names = [n for n, _ in entries]
    command = argv[0] if argv else ""
    if command in ("nodes", "hostnames"):
        lines = "".join(f"{n if command == 'nodes' else d}\n" for n, d in entries)
        sys.stdout.buffer.write(lines.encode("utf-8", "surrogateescape"))
        return 0
    if command == "check":
        if len(argv) != 2:
            print("usage: hosts-table.py check NAME", file=sys.stderr)
            return 2
        if argv[1] in names:
            return 0
        print(f"unknown host '{argv[1]}': not an entry of flake-modules/hosts.nix ({' '.join(names)})", file=sys.stderr)
        return 1
    print("usage: hosts-table.py nodes|hostnames|check NAME", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
