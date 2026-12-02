# 0070: A retired guest's collector file stays silent until tmpfiles ages it out

## Context

When a guest is retired, its last `shunt-guest-<worker>.prom` stays in the guest textfile directory, frozen, and
ShuntCollectorStale fired on it until tmpfiles' `m:2d` age removed it. An activation script deleted those files at
every switch and boot to keep the alert quiet.

## Decision

ShuntCollectorStale's stale and failed clauses fire only while that worker's `shunt-metrics` unit is loaded, read from
node-exporter's `node_systemd_unit_state`. A retired guest has no unit, so its frozen file fires nothing, and the
existing tmpfiles age removes it. The activation script is gone.

## Consequence

For up to 2 days a retired guest's series stay in Prometheus and the Shunt panels; no alert fires on them. A live
worker whose unit node-exporter does not report would not fire on a stale file either.
