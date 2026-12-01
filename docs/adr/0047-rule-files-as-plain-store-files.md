# 0047: Rule files are plain store files

## Context

The gate probe evaluates black-pi's configuration on x86 hosts, and promtool must read the rule files at build.

## Decision

Generated rule files use builtins.toFile, not writeText, so they are plain store files like
modules/homelab/monitoring/rules/*.yaml and evaluating them never builds an aarch64 derivation. rule_files lists them
interpolated, not through toString, so the store copies are promtool's inputs.

## Consequence

black-pi's configuration evaluates on any host; a rule file that needs a build step does not fit this shape.
