# 0053: Prometheus receives remote write and OTLP

## Context

Alloy on acer pushes OTLP metrics, and Loki's ruler here writes its recordings.

## Decision

The OTLP and remote-write receivers are on, open to what the Prometheus listener admits. OTLP names keep their
remote-write form (UnderscoreEscapingWithSuffixes, e.g. claude_code_cost_usage_USD_total), and a 1 minute out-of-order
window keeps a replayed in-flight request that lands behind newer ones.

## Consequence

Pushed series and scraped series share names and dashboards; the listener's firewall rule is the only gate on writes.
