#!/usr/bin/env python3
"""One platform record (Grafana "Platform health"): a logfmt line to the journal under SYSLOG_IDENTIFIER
platform-<kind>, which the journal collector ships as Loki's {job="platform"} stream, kept 720h (loki.nix); only the
kinds in modules/homelab/journal-collector.nix's platformKinds are shipped.

Usage: platform-record KIND key=value...

The line is the arguments joined by one space, as given; callers put no path or secret in a value. A kind that is not
lower-case letters and dashes exits 2. A journal that refuses the line is reported on stderr and the caller still exits
0, since a record is evidence and never breaks a deploy, except under PLATFORM_RECORD_REQUIRE_JOURNAL=1 (deploy-due,
whose record marks a host current), where it exits 1 (scripts/test-platform-records.py)."""

import os
import re
import subprocess
import sys


def main(argv: list[str]) -> int:
    if not argv or not re.fullmatch(r"[a-z][a-z-]*", argv[0]):
        print("platform-record: usage: platform-record KIND key=value...", file=sys.stderr)
        return 2
    try:
        ok = subprocess.run(["systemd-cat", f"--identifier=platform-{argv[0]}", "--level-prefix=false"],
                            input=" ".join(argv[1:]) + "\n", text=True, capture_output=True, timeout=5).returncode == 0
    except (OSError, subprocess.SubprocessError):
        ok = False
    if not ok:
        print(f"platform-record: the journal did not take the {argv[0]} record", file=sys.stderr)
    return int(not ok and os.environ.get("PLATFORM_RECORD_REQUIRE_JOURNAL") == "1")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
