# 0110: The assistant queries Prometheus through two fixed webhook hooks, not a proxy

## Status

Accepted (30 December 2026), nixos-config#2570, epic #2150.

## Context

The owner asked for a chat that reads metrics. The fleet's Prometheus on black-pi (`sam.fleet.listeners.prometheus`,
port 9090, acer already a caller) serves the read API next to write paths: `--web.enable-remote-write-receiver` and
`--web.enable-otlp-receiver` (`modules/homelab/monitoring/prometheus.nix`), which acer's alloy-otlp pushes to. A tool
server whose URL were Prometheus itself would hand the model those paths, and `modules/homelab/assistant-port.nix`
would then admit only root and the assistant user to black-pi:9090 on acer, cutting alloy's push.

## Decision

Two more hooks on the fleet tool's `webhook` (`modules/homelab/assistant-prometheus.nix`), on loopback behind the same
port rule: `prometheus-query?query=` and `prometheus-range?query=&range=&step=`, GET only, each running one fixed
`curl` to `/api/v1/query` on black-pi. The request reaches curl only as environment variables that curl's
`--variable %NAME` reads and `--expand-url-query` URL-encodes into the one `query` parameter, so no part of it becomes
a path, a method or an argument. A range is the subquery `(<query>)[<range>:<step>]`, evaluated now, with range one of
15m, 1h, 6h, 24h and step one of 1m, 5m, 15m, 1h (webhook trigger rules, 400 otherwise): at most 1440 steps. The
query itself may hold only range selectors of at most `[1h]` and no subquery or other bracket (a trigger rule), so it
cannot widen the subquery's range or step, and a series contributes at most an hour of raw samples to each step
(`offset` still moves that hour back); a label matcher whose regex has a bracket
is refused with it. The samples one query loads are bounded only by Prometheus's own `--query.max-samples` (the
default) and `timeout=15s`, under black-pi's MemoryMax.
Prometheus's own `limit=100` bounds the series, `timeout=15s` the evaluation, curl's `--max-filesize 65536` and
`--max-time 20` the answer; a cut or failed answer returns 500 with what curl got. The webhook unit may reach black-pi's
address and nothing else off-host.

## Consequences

The model cannot reach Prometheus's write, OTLP or admin paths through the tool, and the assistant host stays the only
caller (`tests/assistant-prometheus-vm.nix`). A query needing an absolute time range, a step outside the list or a
range selector over 1h is not expressible; Grafana stays the place for that. An expensive query over every series is
still possible within 15 s; webhook caps no concurrency, so lowering `--query.max-samples` on black-pi is the next
step if a reading shows Prometheus near its MemoryMax.
