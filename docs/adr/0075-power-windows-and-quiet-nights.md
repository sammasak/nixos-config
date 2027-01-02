# 0075: Hosts sleep or run quiet through the fleet's night

## Context

Some hosts are needed only in working hours, and some have fans that stay on. The fleet has one night
(sam.fleet.night, modules/core/fleet.nix).

## Decision

A host with a power window (sam.fleet.hosts.<name>.power) is off outside it: an always-on waker sends its Wake-on-LAN
packet at `wake`, best-effort (a failed send leaves no failed unit), and the host arms Wake-on-LAN on its `interface`
and powers itself off at `off`. A window's wake lists its days: asus's is Mon-Fri, so it stays off from Friday to Monday; msi's adds Saturday and Sunday at 11:00 (#2676). A quiet
host (sam.fleet.hosts.<name>.quiet) runs throttled every night: the night-quiet units
(modules/core/power-schedule.nix) set intel_pstate from the clock at boot, at a deploy that changes the night or the
percentage, and at both edges. The Pis are fanless and have no intel_pstate, so neither applies to them.

The quiet percentage is 60: the measured start, taking acer from 90 to 71 C and lenovo from 74 to 59 C under a
gate.

## Consequence

Window hosts are off nights and outside their wake days; a quiet host is slower at night, weekends included.
