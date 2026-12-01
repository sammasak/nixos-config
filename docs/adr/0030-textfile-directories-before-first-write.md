# 0030: Textfile directories exist before their first write

## Context

node-exporter's textfile collector counts a missing directory as a scrape error, and a metrics unit's first run can
come minutes after node-exporter starts.

## Decision

Every textfile directory a module adds to node-exporter is created by tmpfiles, not by the unit that writes it.

## Consequence

A host has no scrape error between a switch and a metrics unit's first run.
