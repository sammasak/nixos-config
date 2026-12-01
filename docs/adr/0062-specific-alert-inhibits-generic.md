# 0062: The specific alert inhibits the generic one

## Context

Some faults raise two alerts.

## Decision

GpuTelemetryDown, the per-host page for a dead GPU exporter, inhibits its TargetDown. UnitOOMKilled (Loki's ruler)
names the unit NodeOOMKill only counts and inhibits it; NodeOOMKill's `for:` gives the journal line time to arrive, so
it still pages when the journal path is down.

## Consequence

One page per fault, the more specific one.
