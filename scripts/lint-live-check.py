#!/usr/bin/env python3
"""Fail a PR body that changes a host and names no live check (#1972).

  lint-live-check.py BODY_FILE [--base REF]

The changed paths are `git diff --name-only REF...HEAD` (REF defaults to origin/main). A path under hosts/, modules/,
pkgs/ or lib/, or flake.nix, flake.lock or flake-modules/hosts.nix, changes a host; such a PR needs a whole line
`Live-check: <name>`, or `<name>.` and prose after it. Exit 1 naming the first such path when it has none, 2 on a usage or git failure."""

import re
import subprocess
import sys

LINE = re.compile(r"^Live-check:[ \t]*([a-z0-9][a-z0-9-]*)(?:\.(?:[ \t].*)?)?[ \t\r]*$", re.M)
FILES = ("flake.nix", "flake.lock", "flake-modules/hosts.nix")
DIRS = ("hosts/", "modules/", "pkgs/", "lib/")


def main(argv):
    if len(argv) not in (1, 3) or (len(argv) == 3 and argv[1] != "--base"):
        print("usage: lint-live-check.py BODY_FILE [--base REF]", file=sys.stderr)
        return 2
    base = argv[2] if len(argv) == 3 else "origin/main"
    try:
        body = open(argv[0], encoding="utf-8").read()
        diff = subprocess.run(["git", "diff", "--name-only", f"{base}...HEAD"], capture_output=True, text=True, check=True)
    except (OSError, UnicodeDecodeError, subprocess.CalledProcessError) as e:
        print(f"lint-live-check: {getattr(e, 'stderr', None) or e}".rstrip(), file=sys.stderr)
        return 2
    host = next((p for p in diff.stdout.splitlines() if p in FILES or p.startswith(DIRS)), None)
    if host and not LINE.search(body):
        print(f"lint-live-check: {host} changes a host; the PR body needs a line `Live-check: <name>`", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
