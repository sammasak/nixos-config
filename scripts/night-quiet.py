#!/usr/bin/env python3
"""Set this host's CPU for the time of day: night-quiet.py START END PCT.

From START to END (the fleet's night, sam.fleet.night; it may wrap midnight) intel_pstate runs with turbo off and
max_perf_pct at PCT, otherwise turbo on and 100. The state comes from the clock now, not from which edge fired last,
so a boot or deploy at any hour lands right. Fails, naming the path, if intel_pstate is not there. QUIET_NOW (HH:MM)
and QUIET_SYSFS override the clock and the sysfs directory; an empty value counts as unset.
"""

import os
import re
import sys
import time

HHMM = re.compile(r"([01][0-9]|2[0-3]):([0-5][0-9])", re.ASCII)
FILES = ("no_turbo", "max_perf_pct")


def minutes(value: str) -> int:
    match = HHMM.fullmatch(value)
    if match is None:
        print(f"night-quiet: not HH:MM: {value}", file=sys.stderr)
        sys.exit(2)
    return int(match[1]) * 60 + int(match[2])


def write(path: str, value: str) -> None:
    with open(path, "w") as f:
        f.write(value + "\n")


def read(path: str) -> str:
    with open(path) as f:
        return f.read().rstrip("\n")


def main() -> int:
    if len(sys.argv) < 4:
        print("usage: night-quiet.py START END PCT", file=sys.stderr)
        return 1
    start, end, pct = sys.argv[1:4]
    sysfs = os.environ.get("QUIET_SYSFS") or "/sys/devices/system/cpu/intel_pstate"
    now = os.environ.get("QUIET_NOW") or time.strftime("%H:%M")
    n, s, e = minutes(now), minutes(start), minutes(end)
    if s == e:
        print(f"night-quiet: the night starts and ends at {start}", file=sys.stderr)
        return 2
    night = s <= n < e if s < e else n >= s or n < e
    no_turbo, max_perf_pct = (f"{sysfs}/{f}" for f in FILES)
    for path in (no_turbo, max_perf_pct):
        if not os.access(path, os.W_OK):
            print(f"night-quiet: {path} is not writable: no intel_pstate here", file=sys.stderr)
            return 1
    if night:
        write(no_turbo, "1")
        write(max_perf_pct, pct)
        state = "quiet"
    else:
        write(max_perf_pct, "100")
        write(no_turbo, "0")
        state = "day"
    print(f"night-quiet: {state} at {now} (night {start}-{end}): "
          f"no_turbo={read(no_turbo)} max_perf_pct={read(max_perf_pct)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
