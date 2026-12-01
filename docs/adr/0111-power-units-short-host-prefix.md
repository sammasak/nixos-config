# 0111: Power units keep the short host prefix

## Context

The wake and shutdown units of a power-window host were named before the fleet fact existed, from the first word of
the host name (msi-ms7758 -> msi), and tests and gaming.nix refer to them by those names (msi-wake,
msi-scheduled-shutdown).

## Decision

modules/core/power-schedule.nix names `<prefix>-wake` and `<prefix>-scheduled-shutdown` from the host name's first
word, not the full name.

## Consequence

An assertion fails evaluation when two power-window hosts share a prefix, as their units would collide.
