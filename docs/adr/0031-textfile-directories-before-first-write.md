# 0031: Textfile directories exist before their first write

## Context

node-exporter's textfile collector counts a missing directory as a scrape error, and a metrics unit's first run can
come minutes after node-exporter starts.

## Decision

A textfile directory a module adds to node-exporter is created by tmpfiles, not by the unit that writes it: the
exec-pool queue, the legacy-sessions cleanup and the workers modules do so. shipping-metrics.nix is the exception
today: its directory is a StateDirectory, so it is missing until that unit's first run.

## Consequence

Those hosts have no scrape error between a switch and a metrics unit's first run; a new metrics unit follows this
rule.
