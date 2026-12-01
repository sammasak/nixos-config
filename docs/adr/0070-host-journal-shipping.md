# 0070: Host journal shipping and what it never ships

## Context

`modules/homelab/journal-collector.nix` ships each host's own journal to black-pi's Loki as a fragment of the host's
one Alloy (`modules/homelab/alloy.nix`). Loki admits only the fleet's addresses (`sam.fleet.listeners.loki.from`) and
is unauthenticated to them, so any line that reaches it is readable by every Grafana user.

## Decision

- Delivery: the writer retries forever (`max_backoff_retries = 0`) and its queue blocks the reader, so while Loki is
  away the journal holds the backlog. `loki.source.journal` reads it back up to `max_age = "72h"`: it spans msi's
  weekend power-off, equals Loki's retention and stays under Loki's 168 h `reject_old_samples_max_age`. With no path,
  sdjournal opens the journal `SD_JOURNAL_LOCAL_ONLY`, so only the host's own journal is read.
- Never shipped: `authentik.service` and `authentik-worker.service` (request lines carry OAuth code and state query
  strings), `user@<uid>.service` (every user unit's lines: agent output), login session scopes (sudo's `COMMAND=`
  lines), and any line naming `ak`'s command (its `shell -c` code: PID 1's Started lines, polkit's and sudo's lines,
  sudo's continuations, any unit). The other Authentik units ship: `authentik-backup` (a `pg_dump` to a file and a
  restore check: counts and errors), `authentik-migrate` (Django schema steps at start) and `authentik-offhost`
  (lenovo pulls the dump over ssh into a file; only errors reach the journal). Neither list naming a new
  `authentik*` unit fails evaluation, since its lines may carry OAuth codes.
- Dropped for volume: `dev-env-egress.service`'s info-level 2xx and 3xx Caddy access lines (72% of msi's volume, one
  per proxied request); its 4xx, 5xx and non-access lines are kept, and those carry request headers: the
  `X-Claude-Code-Session-Id` and user agent in clear, `Authorization` as `REDACTED`. `loki.service`'s info-level
  per-query lines (caller `metrics.go`, `engine.go` or `roundtrip.go` with a `query=` field), most of black-pi's volume
  since every dashboard refresh logs itself; a failed query's own stats line is info and goes too. Its info-level
  table-manager lookups with `found=true`; creation paths and warn and error lines stay.
- ntfy, only where it runs: each publish line (its TRACE `Received message`) is cut to a receipt of time, level, topic,
  title, priority and tags, and kept only for the alert topics (`homelab.journalCollector.alertTopics`); no message
  body, click or attachment URL ships. The receipt matches the top-level `"message":"Received message"` only: the
  escaped copy inside `message_body` has a space after its colon. A body ntfy cut at 5000 bytes is not JSON, so its
  receipt carries a null title, priority and tags. Every other ntfy line naming `message_body` is dropped
  (`ntfy_body_unparsed`): a line the receipt missed after a format change, or a receipt whose title names it, is
  counted and never shipped.
- Memory: Alloy's `MemoryMax` is `homelab.alloy.memoryMiB`. On a host with a memory budget (`sam.memory.ram`, lenovo)
  `modules/homelab/alloy.nix` adds Alloy to `sam.memory.caps` with `MemorySwapMax` a quarter of it, as the budget's
  other caps: zram is charged to no cgroup, and the budget's own assertion holds the quarter.

## Consequence

Residual gaps:

- Alloy stopping or restarting while Loki is away drops its in-memory queue after the 15 s drain timeout (about
  12 MiB: the 10 MiB send queue plus a batch), since the reader saves its cursor before the send.
- A crash loop with fewer than 5 start attempts per 600 s never reaches failed, so it pages only once an absence alert
  exists.
- After a start-limit hit the unit stays failed; recover with `systemctl reset-failed alloy` and a start.
