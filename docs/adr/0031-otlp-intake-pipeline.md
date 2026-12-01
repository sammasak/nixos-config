# 0031: The harnesses' OTLP intake pipeline

## Context

Codex and Claude Code post OTLP metrics and logs to `otlp.sammasak.dev`, which acer's Caddy (`modules/homelab/edge.nix`)
proxies to the loopback receiver of `modules/homelab/monitoring/alloy-otlp.alloy`, a fragment of acer's one Alloy
(`modules/homelab/alloy.nix`). Concurrent sessions report cumulative counters, and the sanitizer folds them into one
series per sanitized label set. Prometheus keeps the first of several samples of one series within a millisecond, and
its remote-write WAL watcher skipped samples written before an Alloy restart.

## Decision

The components run in this order, each for the reason given.

- `otelcol.processor.attributes.native_worker_stamp`: a host relay stamps `X-Otel-Worker` on a guest's requests; the
  stamp, never the guest's own `worker.name`, names the worker on its lines and metric points.
- `otelcol.processor.cumulativetodelta.native`: turns each session's cumulative counters into deltas while
  `session.id` still separates them; `deltatocumulative` sums them again after the sanitizer. `initial_value = "auto"`
  drops the first point of a stream that started before the collector, so a restart does not add live totals twice:
  after a start no metric leaves until each session's second export (Claude Code exports every 60 s), and increases
  before that first export are not counted. Sessions started after the collector pass their first point.
  `max_staleness = "24h"` outlasts a session's longest silent gap (a laptop suspended overnight); a stream expired
  earlier and seen again is added again in full, an overcount, and a longer value only holds ended sessions' streams
  in memory longer.
- `otelcol.processor.transform.native_sanitize`: keeps only the allowlisted attributes and folds every free value to
  `other`. The durable queue persists whole OTLP messages, so every free-form field (scope, description, metadata) is
  cleared before it; units are fixed per family because the unit becomes part of the Prometheus series name. The last
  resource block runs after the datapoint context copied host, harness, observer and worker onto each point: any other
  resource attribute would become a `target_info` series. In the log path the final resource block runs after the log
  context, so `worker.name` reaches a line once, as `worker`. The repeated patterns (worker name, VCS names, tool
  names, free labels, fleet hosts) are written once in `alloy-otlp.nix` and filled in as `@worker@`, `@vcs@`,
  `@tools@`, `@label@` and `@hosts@`. Exemplars are not cleared: `set(datapoint.exemplars, nil)` is a no-op on
  Alloy 1.17.1, measured; homelab-gitops#203 pinned 1.20.1 for it.
- `otelcol.processor.batch.native_serialize` and `otelcol.processor.transform.native_restamp`: `deltatocumulative`
  drops a point that is not newer than its series' last, so sessions reporting at one timestamp would lose all but
  one. Every point is restamped with its arrival time after one batch goroutine has serialized the requests; stamped
  concurrently, they could reach `deltatocumulative` out of order.
- `otelcol.processor.deltatocumulative.native`: sums the sessions' deltas per sanitized series. `max_stale = "24h"`
  keeps an idle night's total instead of resetting it; `max_streams = 2000` is headroom over the sanitized series
  count, and a new series over it is dropped (`error="limit"`).
- `otelcol.processor.interval.native_last`: one batch can hold several sums of one series within a millisecond, and
  Prometheus keeps the first. Only each series' last value is forwarded; `interval = "1s"`, the shortest tick, is how
  long points wait before the durable queue.
- `otelcol.exporter.otlphttp.native` with `otelcol.storage.file.native`: a durable, fsynced queue under Alloy's storage
  path, replacing `prometheus.remote_write` (homelab-gitops#119). The queue is bounded in serialized bytes; a full
  queue answers the client 503 instead of growing. One consumer keeps delivery close to arrival order. Retries have no
  elapsed-time limit, so a long Prometheus outage keeps its backlog; only connection errors and HTTP 429, 502, 503 and
  504 are retried, and any other status (400 out of order, 404 receiver off, 500) drops the request.

`modules/homelab/monitoring/alloy-otlp.nix` binds Alloy's HTTP server to `0.0.0.0`: acer's fleet address would fail
to bind while its Wi-Fi lease is missing, and the firewall admits black-pi alone. It sets the stability level to
`experimental` for `deltatocumulative` and `interval`. Host names go into the `@hosts@` alternation lower-cased, as
Claude Code reports them, and unescaped, which its assertion holds to `[a-z0-9-]+`.

## Consequence

Every delivery drop is counted and alerted on black-pi: a refused post (OtlpWritesRejected), a status the
exporter does not retry (OtlpMetricsDropped), a session sum point (OtlpSessionSumDropped) and a harness log line
(OtlpLogsDropped). The intended drops are not alerted: the allowlist filter, the sanitizer's folds to `other` and
the first point after a restart. `docs/alert-runbooks.md` holds the four alerts' first steps.

The first minute of metrics after an Alloy restart is not counted, and a session silent for over 24 hours is counted
again in full when it reports.
