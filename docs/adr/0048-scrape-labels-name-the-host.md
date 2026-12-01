# 0048: Scrape labels name the host

## Context

The upstream mixin rules and the dashboards key on `instance` and `node`, and some hosts are off by design at times.

## Decision

Every node scrape sets `instance` and `node` to the host name, as the chart's relabelling did, and a `sleeps` label
marks a host the fleet expects off, which modules/homelab/monitoring/rules/homelab.nix keys on.

## Consequence

Dashboards and alerts read host names, never addresses; a sleeping host's silence is told apart from an outage.
