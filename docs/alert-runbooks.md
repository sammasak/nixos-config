# Alert runbooks

One section per alert in `modules/homelab/monitoring/rules/homelab.yaml`, `modules/homelab/monitoring/rules/shunt.yaml`,
`modules/homelab/monitoring/rules/exec-pool.yaml`, `modules/homelab/monitoring/rules/alert-investigations.yaml`,
`modules/homelab/monitoring/rules/llm-gateway.yaml` and Loki's ruler
rules, `modules/homelab/monitoring/loki-rules/fake/homelab.yaml`; each alert's `runbook_url` points at its heading here.
The shipping alerts point at [shipping.md](shipping.md#alerts). The kube-prometheus-stack rules (`modules/homelab/monitoring/rules/upstream/`) keep upstream's runbook,
`https://runbooks.prometheus-operator.dev/runbooks/<area>/<alert in lower case>`, their `query` is their `expr` and their `description` ends with this fleet's first command;
TargetDown, the one of them that fires with every outage, has its own section here.

Every alert in a rule file black-pi's Prometheus loads, and every Loki-ruler alert, carries the same annotations, held
by the `monitoring-alert-annotations` check (`flake-modules/monitoring-check.nix`, `scripts/check-alert-annotations.py`):

| annotation | holds |
|---|---|
| `summary` | one line: the symptom and the component |
| `description` | the observed condition, its threshold and duration, the affected host or service, the first safe step |
| `query` | the first diagnostic PromQL, runnable as is in Prometheus on black-pi (`{{ $labels.* }}` are filled in by Prometheus); the `grafana-dashboards` check parses it and holds its metric names and jobs. A Loki-ruler alert's is LogQL, for Grafana's Explore on the Loki data source, and that check does not read it |
| `runbook_url` | a heading in a tracked doc of this repo, on `main`; for a kube-prometheus-stack rule, upstream's page for that alert |

The ntfy page (Alertmanager's webhook payload, `modules/homelab/monitoring/alertmanager.nix`) carries `summary`,
`description` and `Query: <query>`, and a tap opens `runbook_url`; all four also show in Prometheus's alert view. Run a PromQL query at `http://prometheus.fleet.sammasak.dev:9090/graph`.

## HostExpectedOff

Fires: a sleeping host's node-exporter does not answer inside its planned power-off. Null route, never notifies; it
feeds the inhibit rules in `modules/homelab/monitoring/alertmanager.nix`. TargetDown leaves out the targets of such a
host through the same record, `homelab:node:off_as_planned`, so a planned power-off does not count as a target down.
First: nothing to do. If the host should be on, check its power window in `modules/core/fleet.nix`.

## TargetDown

Fires: over 10 % of a job's scrape targets have not answered black-pi's Prometheus for 10 minutes, leaving out the
targets of a host off as planned (`homelab:node:off_as_planned`). One page per job; a host down outside its plan also
fires NodeChronicNotReady, which names it.
First: the `query` lists the down targets; `http://prometheus.fleet.sammasak.dev:9090/targets?search=<job>` shows each one's scrape
error. A refused connection is the exporter's unit on that host (`systemctl status` it there), a timeout the host or
the LAN.

## NodeChronicNotReady

Fires: `up{job="node-exporter"}` is 0 for 15 minutes outside the host's planned power-off.
First: `ping` the host and `ssh` to it; on it, `systemctl status prometheus-node-exporter`.
Do not: mark the host `sleeps` to silence it.

## GpuTelemetryDown

Fires: the host's node-exporter answers but its nvidia-gpu exporter has not for 5 minutes.
First: on the host, `systemctl status prometheus-nvidia-gpu-exporter` and `nvidia-smi`; `journalctl -k | grep NVRM`.

## NodeOOMKill

Fires: `node_vmstat_oom_kill` increased in the last 15 minutes, for 2 minutes. Inhibited while UnitOOMKilled fires
for the same host, which names the unit; so it pages alone only for a kill whose journal line did not reach Loki.
First: on the host, `journalctl -k --since -1h | grep -i 'killed process'` names the process and its cgroup.
Do not: raise a `MemoryMax` before the journal shows which unit hit it.

## UnitOOMKilled

Fires: systemd logged "A process of this unit has been killed by the OOM killer" for a system unit in the last 15
minutes (Loki's ruler on black-pi; `run-*`, `session-*` and `systemd-coredump@*` fold as the journal collector folds them). It
names the unit that NodeOOMKill only counts, and inhibits NodeOOMKill on the same host, so one kill pages once. Its `query` is LogQL, for Grafana's Explore.
Not matched: kills by systemd-oomd, and user units (their journal is not shipped).
First: on the host, `journalctl -u <unit> -b` and `systemctl show <unit> -p MemoryMax -p MemoryPeak`.
Do not: raise the unit's `MemoryMax` before its journal shows what grew.

## NodeSystemdUnitFailed

Fires: a service, socket, timer, target or path unit is in the failed state for 15 minutes.
First: on the host, `systemctl status <unit>` and `journalctl -u <unit> -b`. `systemctl reset-failed <unit>` once
the cause is fixed.

## NodeSystemdCollectorFailed

Fires: the host's node-exporter answers but `node_scrape_collector_success{collector="systemd"}` is 0 for 10
minutes. A host that is down or asleep serves no series and is TargetDown's or HostExpectedOff's, not this one's.
Blind while it fires: every `node_systemd_unit_state` series of that host, so NodeSystemdUnitFailed, ShuntCollectorStale's
failed-unit leg and StoreUploadStale (which picks its senders by `store-upload.path`) cannot fire for it.
First: on the host, `journalctl -u prometheus-node-exporter --since -30m | grep systemd` for the collector's error,
then `systemctl status dbus` and `busctl --system list` to see whether D-Bus answers.
Fix: what the error names, then `systemctl restart prometheus-node-exporter`. If D-Bus itself does not answer,
reboot the host in a quiet moment; do not restart dbus in place, which drops every client on the bus. The alert
resolves at the next scrape that succeeds.

## NodeTemperatureHigh

Fires: black-pi's `cpu-thermal` zone reads 85 °C or more for 15 minutes.
First: the Hosts dashboard's temperature panel; check the Pi's fan and airflow.

## NodeHwmonTemperatureHigh

Fires: a host's hottest hwmon sensor above 92 °C for 10 minutes, leaving out a sensor whose own critical mark is
105 °C or more (msi's, which reads about 102 °C through a gate; NodeCpuThrottlingHigh still covers it).
First: the Hosts dashboard's heat row, temperature beside the running slots; `machinectl list` on the host.
On acer with pool4 running: goals.md "Hosts and slots" says when to drop pool4.

## NodeCpuThrottlingHigh

Fires: a host's summed core throttle rate (`homelab:node:cpu_core_throttles:rate5m`) above twice its 7 day mean plus
10/s for 15 minutes.
First: `grep . /sys/devices/system/cpu/cpu*/thermal_throttle/core_throttle_count` and `machinectl list` on the
host; the Hosts dashboard's throttle panel against its slot count.

## NodeFanStuck

Fires: every fan sensor of a host reads 0 rpm (65535, the thinkpad sensor's read error, left out) while its hottest
sensor is above 80 °C, for 5 minutes. Only lenovo and msi expose a fan.
First: `grep . /sys/class/hwmon/hwmon*/fan*_input` on the host (lenovo: `cat /proc/acpi/ibm/fan`); check the fan
before work lands on it.

## GpuThermalThrottling

Fires: the GPU reports hardware thermal slowdown for 10 minutes.
First: the GPU dashboard's temperature, fan and power panels; `nvidia-smi -q -d TEMPERATURE,PERFORMANCE` on the host.

## DnsDown

Fires: `homelab_dns_up` is 0 for 5 minutes: AdGuard on the DNS host does not answer its control API.
First: on the DNS host, `systemctl status adguardhome` and `journalctl -u adguardhome -b`.

## DnsStatsStale

Fires: `adguard.prom` has not been rewritten for over 5 minutes, for 10 minutes, so DnsDown is blind.
First: on the DNS host, `systemctl list-timers adguard-textfile` and `journalctl -u adguard-textfile`.

## InsideNamePublic

Fires: black-pi's blackbox probe asked a public resolver (1.1.1.1) for an inside name (`prometheus.fleet.sammasak.dev`)
and got records for 15 minutes. The inside names carry no Authentik, so only lenovo's AdGuard may answer them.
First: `dig @1.1.1.1 prometheus.fleet.sammasak.dev`, then the sammasak.dev zone at Cloudflare for a record or wildcard
under `fleet.sammasak.dev`; delete it.

## RootFilesystemLow

Fires: under 3 GiB free on `/` for 15 minutes.
First: on the host, `df -h /` and `du -xsh /var/lib/* /nix/store 2>/dev/null | sort -h | tail`. On black-pi,
Prometheus is capped at 1500MB; check `/var/lib/loki`.
Do not: delete Loki or Prometheus data by hand; `nix-collect-garbage` only with the owner.

## LokiIngesterDown

Fires: Loki on black-pi exports no ingester metric, or its scrape target is down, for 5 minutes. New logs are not
persisted.
First: on black-pi, `systemctl status loki` and `journalctl -u loki -b`.

## JournalEntriesDropped

Fires: `homelab_journal_writer_dropped_entries_total` rose in the last 15 minutes on a host whose node-exporter
answers, for 5 minutes. Those journal lines are not in Loki. `reason` is Alloy's own (`rate_limited`,
`queue_is_full`, `ingester_error`, `line_too_long`, `stream_limited`, else `other`).
First: on the host, `journalctl -u alloy --since -30m`; on black-pi, `journalctl -u loki --since -30m` for the
rejection's side of a `rate_limited` or `ingester_error`.
Do not: raise Loki's limits before the journal shows which stream hit them.

## JournalMetricsStale

Fires: the host's last journal-metrics collection failed (`homelab_journal_metrics_collection_success` 0), is over
180 seconds old, or the host is up with no `journal.prom` at all, for 10 minutes, so JournalEntriesDropped is blind
there. A host that is off has no series and does not fire.
First: on the host, `systemctl status journal-metrics.timer journal-metrics alloy` and `journalctl -u journal-metrics -n 20`.

## GuestRecordsNotShipping

Fires: a worker's guest has platform record lines waiting (`homelab_guest_records_waiting_lines` above 0) and
`dev-env-records` has not got through that worker for over 30 minutes
(`homelab_guest_records_shipped_timestamp_seconds`, 0 if it never has), for 10 minutes. The timer runs every 5
minutes and a run that ships its 500 lines counts, so a large backlog draining does not fire. Those lines are in the
guest's spool, not in Loki, so that worker's gate and coverage records are missing there. The textfile
is `/run/dev-env-records-metrics/guest-records.prom` on the host; a worker refused for a link or FIFO on its spool
has no series and fails the unit instead (NodeSystemdUnitFailed). A run killed at its 2 minute timeout writes
nothing: root republishes the last file from the unit's state, and its shipped timestamp keeps ageing. With no file in
the state yet (a first run that died early) the publish step fails the unit too.
First: on the host, `journalctl -u dev-env-records -n 20`: `Loki unreachable` or `Loki answered 5xx` is Loki's
side (black-pi, `systemctl status loki`); a timeout is a slow run.
Do not: delete the worker's spool or its progress under `/var/lib/private/dev-env-records`; the next run that
reaches Loki ships what waits.

## StoreUploadStuck

Fires: a sleeping store cache (msi-ms7758, asus-b460m) has built paths queued for acer-swift
(`store_upload_queue_paths` above 0) and no batch taken for over an hour
(`store_upload_last_success_timestamp_seconds`, 0 if never), for 30 minutes while the sender and acer-swift are
both up. A successful send zeroes the queue, so a nonzero one means the last try failed. Those paths are only in the
sender's store and leave the cache at its next power-off. An asleep sender has no series; acer down does not fire.
The gauges are written after each try, so a pull still running shows the last failed try's values.
First: on the sender, `systemctl status store-upload.path store-upload.timer store-upload` (`active (running)` is a
transfer in progress) and `journalctl -u store-upload -n 20`: `store-upload: acer-swift did not take N paths` is the
ssh to `store-upload@acer-swift` refused or timed out, or acer unable to reach the sender's cache at
`http://<sender>:5000` (nix's error from `nix store info` precedes it; check the sender's harmonia). A
`copied N, failed M` line is a send that succeeded: paths acer could not pull are dropped, counted in acer's
`store_upload_received_paths_total{result="failed"}`, not in this alert.
StoreUploadStale: the sender's `store-upload.prom` is over 30 minutes old or missing, so its tries fail before the
write and the gauges above are stale; run `df -h /var` on the sender (a full /var fails the queue and state writes).
A sender is a host with `store-upload.path` loaded (node-exporter's systemd collector), so it counts from boot
however long it was off.
Do not: delete `/var/lib/store-upload/queue.sending` on the sender; the next try sends it. Issue #835.

## BackupStale

Fires: `time() - homelab_backup_last_success_timestamp_seconds` is over 36 hours for 10 minutes. Every job is a daily
timer, so one run has failed, been skipped or not run. The timestamp exists only after a recorded success, and
`backup.prom` is on tmpfs: a backup with no record is BackupNeverRecorded, a stale or missing collector
BackupCollectorStale.
First: on the host, `systemctl list-timers <backup>`, `systemctl status <backup>` and `journalctl -u <backup> -n 50`.
Do not: start a production backup by hand only to clear the alert; let the timer run once the cause is fixed.

## BackupNeverRecorded

Fires: `homelab_backup_metadata_available` is 0 for 36 hours: the collector finds no valid `success.json` for that
backup. The job has not completed since it was instrumented, or its post-success record step (an `ExecStartPost` whose
failure systemd ignores) did not write.
First: on the host, `journalctl -u <backup> -n 50` for the run and the `backup-metrics record` line after it;
`ls -l /var/lib/backup-metrics/<backup>/`.
Do not: write `success.json` by hand.

## BackupCollectorStale

Fires: the backup-metrics collector's last completed scan is over 900 seconds old, or acer or lenovo is up with no
`backup.prom` at all (it is on tmpfs, so a collector that never ran since boot leaves nothing), for 15 minutes.
First: on the host, `systemctl status backup-metrics.timer backup-metrics` and `journalctl -u backup-metrics -n 20`.

### Drill: a blind collector

A live fire and resolve of a monitoring-blindness alert through the real rule, Alertmanager and ntfy, with nothing
real made blind: black-pi runs no backup, so a synthetic collector series there fires BackupCollectorStale for
`node="black-pi"` alone, and no other rule reads that metric. The `backup.yaml` rule test runs these steps in promtool;
the `alert-fire-resolve` VM check proves the page's format. Run it in the daytime and say so first: it pages once.

1. As root on black-pi, write the series an hour stale (node-exporter reads only `*.prom`):
   `ssh -t black-pi 'printf "homelab_backup_collector_last_success_timestamp_seconds %d\n" $(( $(date +%s) - 3600 )) | sudo tee /run/node-exporter-textfile/synthetic.tmp >/dev/null && sudo mv /run/node-exporter-textfile/synthetic.tmp /run/node-exporter-textfile/synthetic.prom'`
2. Within a minute, `time() - homelab_backup_collector_last_success_timestamp_seconds{node="black-pi"}` reads about
   3600 at `http://prometheus.fleet.sammasak.dev:9090/graph`, and `http://prometheus.fleet.sammasak.dev:9090/alerts` shows BackupCollectorStale
   pending for black-pi.
3. After 15 minutes it fires: `http://alertmanager.fleet.sammasak.dev:9093` lists one BackupCollectorStale, `node="black-pi"`,
   `severity="warning"`, `team="homelab"`, and within the 30 s group wait ntfy's `homelab-alerts` gets one
   `[WARNING]` page at priority 3: the summary "The backup-metrics collector on black-pi is stale or missing", its
   description, `Query: time() - homelab_backup_collector_last_success_timestamp_seconds{job="node-exporter",node="black-pi"}`
   and a tap to this runbook. Note both times.
4. Remove it: `ssh -t black-pi sudo rm /run/node-exporter-textfile/synthetic.prom`. At the next scrape the series is
   stale, the alert resolves and ntfy gets its resolved message at priority 1 within one group interval (5 minutes).
   Note the time; no second firing page may arrive.

If step 4 is missed the page repeats every 12 hours until black-pi reboots (`/run` is tmpfs). The edge dashboard's
collector-age panel shows a black-pi line for the drill.

## OtlpWritesRejected

Fires: acer's alloy-otlp receiver (`otelcol.receiver.otlp.native`, behind `otlp.sammasak.dev`) answered OTLP POSTs
with a 4xx or 5xx in each 5-minute window for 10 minutes, per status. The writes are lost though every scrape is green.
The counter is otelhttp's `http.server.request.duration_seconds_count`, as Prometheus stores it (Alloy is scraped with
`allow-utf-8`, so names and labels keep their dots: `"http.response.status_code"`, `"http.request.method"`). The
receiver's own `otelcol_receiver_refused_*`/`_failed_*` counters stay 0 on a 401 or an oversized 400. The sender is not
in the series.
Read the status of a POST: 401 is a bearer token that does not match acer's (a relay's `native_otlp_auth`), 400 an
oversized (over 1 MiB) or malformed body, 429 or 503 Alloy's memory limiter or full sending queue. The blackbox probe's
GET of `/v1/logs` carries no token and is answered 401 about twice a minute all day: expected, and excluded by the
`"http.request.method"="POST"` matcher; the token reading applies to POSTs only.
Blind spot: a host relay (`native-otel-relay`) refusing a post itself (413 over `client_max_body_size 1m`, 429 from
`limit_req`) never reaches acer and has no metric; only that host's nginx line in its journal shows it. A relay that
fails at start with an nginx parse error in `auth.conf` has a malformed `native_otlp_auth` (a `"` or `;` in it, or usually a `$`).
First: on acer, `journalctl -u alloy --since -30m`; for a 401 or 413, on the sending hosts,
`journalctl -u native-otel-relay --since -30m`.
Do not: raise `max_request_body_size` or the relay's body limit before the journal names the sender.

## OtlpMetricsDropped

Fires: acer's `otelcol.exporter.otlphttp.native` counted permanently dropped metric points
(`otelcol_exporter_send_failed_metric_points_total{error_permanent="true"}`) in the last 15 minutes, for 5 minutes,
per `error_type`. The exporter retries connection errors and HTTP 429/502/503/504 without limit, and an export cut
short by a restart stays in the durable queue, so a permanent failure is a status it does not retry: 400 (out of
order, a bad point), 404 (Prometheus's OTLP receiver off) or 500. Those points are gone.
First: on acer, `journalctl -u alloy --since -30m` for the exporter's error; on black-pi, `journalctl -u prometheus
--since -30m`, and check Prometheus still runs with `--web.enable-otlp-receiver`.
Do not: raise `out_of_order_time_window` before the journal shows an out-of-order refusal.

## OtlpSessionSumDropped

Fires: acer's `otelcol.processor.deltatocumulative.native` counted points it dropped
(`otelcol_deltatocumulative_datapoints_total` with an `error` label) in the last 15 minutes, for 5 minutes, per
`error`. `limit` is a new series over `max_streams` (2000); for any other value, read acer's Alloy journal.
The summed harness counters in Prometheus miss that increase.
First: for `limit`, on black-pi count the harness series (`count({observer="harness"})`) against 2000 and look for a
label the sanitizer no longer folds to `other`; otherwise, on acer, `journalctl -u alloy --since -30m`.
Do not: raise `max_streams` before finding which label grew.

## OtlpLogsDropped

Fires: acer's `loki.write.native`, the harness logs' writer, counted dropped entries
(`loki_write_dropped_entries_total`) in the last 15 minutes, for 5 minutes, per `reason` (`rate_limited`,
`queue_is_full`, `ingester_error`, `line_too_long`, `stream_limited`). Those lines are not in Loki. acer's own journal
writer, `loki.write.loki`, is JournalEntriesDropped's.
First: on acer, `journalctl -u alloy --since -30m`; on black-pi, `journalctl -u loki --since -30m` for the refusal.
Do not: raise Loki's limits before the journal shows which stream hit them.

## ClaudeCompactionLoop

Fires: Claude Code on one host or worker auto-compacted more than 5 times in the last hour, read from
`host_worker:claude_code_auto_compactions:count1m`, which Loki's ruler records from the sanitized compaction events
(`modules/homelab/monitoring/loki-rules/fake/homelab.yaml`). An empty `worker` is a session on the host itself. One session compacting again and
again is a loop: its context refills right after each compaction and the goal it started with gets lost. It resolves
once the hour holds 5 or fewer. The count is a lower bound, so a real loop may fire a few minutes late.
First: in Grafana's Explore on Loki, the events of that worker by session (ids are line fields, never labels):
`sum by (attributes_session_id) (count_over_time({observer="harness", service_name="claude-code", event_name="compaction", host_name="<host>"} | json | attributes_trigger="auto" | attributes_worker="<worker>" [1h]))`.
For an empty worker, filter `attributes_worker=""`. One session with most of them is the loop: stop it there. Many sessions each compacting a few times is load, not a
loop.
Rollback: for a worker with `sam.claude.autoCompactWindow` set, remove it from its host's guest module (an
approved deploy); a session keeps the window it started with until restarted.
Do not: raise the threshold before the events show which session it was.

## EdgeSocketDown

Fires: nothing listens on Caddy's upstream socket on acer, or the edge check stopped writing, for 2 minutes. Signed-in
users get a 502.
First: on acer, `systemctl status open-webui-edge-check.timer`; then `systemctl restart open-webui-proxy-rebind`
(it stops the proxy first, or the socket refuses to start).

## AppDown

Fires: black-pi's HTTPS probe of a public name through Caddy fails for 5 minutes.
First: `http://prometheus.fleet.sammasak.dev:9090/targets?search=blackbox` for the probe's error; `curl -sv https://<name>` from the
LAN; on acer, `journalctl -u caddy --since -10m`.

## CertificateExpiringSoon

Fires: the certificate a public name serves expires in under 14 days, for an hour.
First: on acer, `journalctl -u caddy | grep -i acme` for the renewal's error.

## ShuntCollectorStale

Fires: on a host that enables `homelab.shuntMetrics` (lenovo, acer), `shunt-metrics.service` has not read the hook
log successfully for over 45 minutes, its runs kept failing for 20 minutes, or its unit exists but has never written
`/var/lib/shunt-metrics/shunt.prom`; with a worker label, the same for that guest's
`shunt-metrics-guest-<worker>.service`. A sleeping or disabled host never fires: the alert reads the collector's own
series and unit. A retired guest's last textfile, frozen until tmpfiles ages it out after 2 days, does not fire: its unit
is gone. The Shunt panels on Agent harnesses and ShuntDelegationFailing are blind while it fires.
First: on the host, `systemctl status shunt-metrics.timer shunt-metrics.service` and `journalctl -u shunt-metrics.service`
(for a worker, `shunt-metrics-guest-<worker>`);
the script names a failed scan's exception type there. `ls -l ~/.local/state/claude-hooks/` shows whether the hook log exists.
Do not: delete the textfile to silence it; a missing file fires as well.
Rollback: `homelab.shuntMetrics.enable = false` in the host's configuration and deploy; Shunt itself keeps working.

## ExecPoolQueueDown

Fires: on a host that runs the execution pool queue (`modules/homelab/exec-pool.nix`, acer), `exec-pool-metrics` has
written `exec_pool_queue_up 0` for 10 minutes (PostgreSQL or the `exec_pool` database did not answer), or has not
rewritten `/var/lib/exec-pool-metrics/exec-pool.prom` for over 10 minutes. An empty queue is up 1 with zero counts and
never fires; a sleeping host never does. A failing collector unit also fires SystemdUnitFailed.
First: on the host, `systemctl status postgresql.service exec-pool-migrate.service exec-pool-metrics.timer
exec-pool-metrics.service` and `journalctl -u exec-pool-metrics.service -u exec-pool-migrate.service`; the CLI names the
error there (exit 75: the database is unavailable). Authentik's database is on the same server (`modules/homelab/postgresql.nix`), so its health is the same check.
Do not: delete the textfile or write `exec_pool_queue_up 1` by hand; nothing dispatches from the queue yet, so there
is no task to rescue.
Rollback: drop the `exec-pool.nix` import from acer's configuration and deploy; the `exec_pool` database stays until
dropped by hand.

## ExecPoolLeaseOverdue

Fires: for a slot host (`host`, though acer's queue renders it), `exec_pool_lease_overdue` has been above zero for 10 minutes: an attempt is leased,
running or checkpointing past its lease deadline and no `reconcile` has expired it. Its runner died or stopped
heartbeating, or no runner reconciles at all yet (nothing runs `reconcile` on a timer on main), so the task neither
runs nor goes back to the queue; its slot counts as busy.
First: on the host, the overdue attempts:
`sudo -u exec_pool psql -h /run/postgresql exec_pool -c "SELECT id, status, lease_epoch, slot, lease_deadline FROM
attempts WHERE status IN ('leased', 'running', 'checkpointing') AND lease_deadline <= now()"`; where a runner is
deployed (#652), `journalctl -u 'exec-pool-runner*'` holds its last `state_change` line and why it stopped. Once no
runner is working that attempt, `sudo -u exec_pool env EXEC_POOL_DB='host=/run/postgresql dbname=exec_pool user=exec_pool' exec-pool-queue reconcile`: a lease that never started goes back to queued, a
started one to `needs_review` (ExecPoolNeedsReview).
Do not: edit `lease_deadline` or `status` in the database; the fence refuses a stale writer only if the epochs move.
Rollback: stop the runner; the queue keeps the attempt for the reconcile.

## ExecPoolNeedsReview

Fires: an attempt (a session's included) last run on `host` has been in `needs_review` for 30 minutes in the pool
host's queue: it started and then lost its lease, or settled there, so whether its effects (a push, a PR, a comment)
happened is unknown. Nothing resolves it automatically.
First: its id and epoch: `sudo -u exec_pool psql -h /run/postgresql exec_pool -c "SELECT id, task_id, lease_epoch,
slot FROM attempts WHERE status = 'needs_review'"` (where a runner is deployed, its `state_change` lines in
`journalctl -u 'exec-pool-runner*'` say how it got there). Check its effects in the task's repository, then
`sudo -u exec_pool env EXEC_POOL_DB='host=/run/postgresql dbname=exec_pool user=exec_pool' exec-pool-queue resolve --attempt ID --epoch N --to succeeded|failed|queued` (queued only if the effects did not
happen). A session goes on with `exec-pool send ID --prompt TEXT` once its last turn's effects are checked.
Do not: resolve to queued without checking the effects; a replay can push or comment twice.
Rollback: none; the alert clears when no attempt is left in needs_review.

## ExecPoolSlotQuarantined

Fires: a slot on `host` has been in the pool host's `quarantined_slots` for 5 minutes (acer's queue holds acer's and
msi's slots; `host` is the slot's, not the scrape's `node`): its runner's `dev-env-reset@<slot>` refused three times (an agent running in the guest, or unpushed work
outside `~/attempts` and `~/.cache`, though `~/.cache/wt` is still checked), so the runner wrote `/var/lib/exec-pool-runner/<slot>.quarantined`, cleared the reset unit's
failed state (an agent refusal, exit 75, leaves none; the runner reads the 75 from `/run/dev-env-reset/<slot>.status`), and keeps running without claiming for that slot. Its other slots and the queue are unaffected.
First: which slot and why: `sudo -u exec_pool psql -h /run/postgresql exec_pool -c "SELECT host, slot, reason, since
FROM quarantined_slots"`; on that host, `journalctl -u exec-pool-runner-<slot> -u dev-env-reset@<slot>` has the
refusal. Stop the agent or push (or deliberately discard) the work in the guest, then on that host
`sudo rm /var/lib/exec-pool-runner/<slot>.quarantined`: the runner's next pass resets the slot and deletes the row, and
the alert clears.
A slot quarantined for a session turn's work left in its dock (the reason names `dock-busy`, and why its push did not
land; the runner starts no reset while the mark stands): once nothing of the turn runs, push that work from
`<stateDir>/.sessions/dock/<slot>/cur/work` to the task's branch or snapshot ref (or archive it), then remove
`/var/lib/exec-pool-exec/<slot>/dock-busy` and the quarantine marker; the reason names both paths.
Do not: delete the row alone while the slot exists; the runner rewrites it while its marker stands. A slot no longer
declared (fewer slots, a renamed host) has no runner to clear it: delete its row with
`DELETE FROM quarantined_slots WHERE host = '<host>' AND slot = '<slot>'` as `exec_pool`.
Rollback: none; a slot that resets clears itself.

## ExecPoolQueuedWithIdleSlot

Fires: the oldest queued attempt whose agent and capabilities an idle slot offers (`exec_pool_queued_claimable_oldest_seconds`: a slot
that claimed in the last two minutes, holds no lease and is not quarantined) has waited over 15 minutes, for 5 minutes.
An idle slot claims every ten seconds, so its claim keeps passing this task over: a resource class no idle slot has, a
session pinned to the host it last ran on (a turn that never parked), or a claim that errors.
First: `exec-pool list` and `exec-pool status ID` for the task; on the idle slots' hosts,
`journalctl -u 'exec-pool-runner-*' --since -30min` for claim errors; `exec_pool_slots{state="idle"}` by `host` says
which hosts are idle. A session pinned to a sleeping or drained host waits for it by design: wake the host or cancel.
Do not: lower the task's requirements in the database; resubmit it instead.
Rollback: none; the alert clears once the task is claimed or cancelled.

## ExecPoolParkPushFailing

Fires: at least two tries to push a parked session turn's work from `node` failed within an hour, for 5 minutes
(`exec_pool_park_push_failures_total`, each slot's exec helper's textfile). The helper keeps trying for 30 minutes (a
cancelled turn: one more try after the cancel); a park that never got its push through goes to `needs_review`, a
cancelled turn's too, and its uncommitted work stays in the slot's dock
(`/var/lib/workers/.sessions/dock/<slot>/cur/work`), marked, with the slot quarantined.
First: on `node`, `journalctl -u 'exec-pool-exec@*' --since -1h | grep -i 'park push'` for the git error; check the
GitHub sidecar (`dev-env-egress` on acer, its token) and that the repository is still listed for the slots.
Do not: `exec-pool send` the session before its dock's work is pushed: its next turn clones the remote on any host and
would not see it.
Rollback: none; push the dock's work by hand (or archive it), remove the dock's `dock-busy` mark and the slot's
quarantine marker, then send the session; for a session its owner cancelled, `exec-pool cancel ID` instead settles it
as `cancelled` (migration 0026 cancels a `needs_review` attempt), its transcript kept 14 days.

## ExecPoolPushesRefused

Fires: the push filter refused three or more git pushes from one `slot` on `node` within an hour
(`exec_pool_push_filter_pushes_total{slot,result="refused"}`, the filter's textfile under
`/run/exec-pool-push-filter-metrics`). With `homelab.execPool.ownRefsOnly` a slot pushes only `pool/<task id>` and
`refs/pool-wip/<task id>`; a single refusal is the filter working and does not fire. A slot that keeps trying is an
agent pushing to main or another task's branch, or a slot whose runner manifest is missing (every push refused).
First: on `node`, `journalctl -u exec-pool-push-filter --since -1h | grep refused` for the refs and the reason, and
`exec-pool list` for the task in `slot`. A wrong ref is the task's: tell the session to push its own branch, or
cancel it. `no task in` means the manifest under `/run/exec-pool-runner/<slot>/` is gone: read the runner's journal.
Do not: turn `ownRefsOnly` off to let the push through.
Rollback: none; the increase ages out of the hour once the refusals stop.

## ExecPoolSlotMemoryKills

Fires: the kernel's OOM killer killed two or more processes in the execution pool slots on `node` within 2 hours
(`exec_pool_memory_kills_total{slot}`, each slot's exec helper's textfile, from the slot's `memory.events`). The slots
share one limit, the `environments.slice` MemoryMax (`homelab.execPool` hosts' `services.devEnvironments.pool.memory`),
and the kernel kills the largest process in the slice, often a nix eval or build of a host toplevel at 2 to 3 GiB.
The task unit runs with `OOMPolicy=continue`, so only that process dies and the agent sees its command killed; a turn
that still ends in an error parks as `turn_memory_kill`, and its continue names what was killed.
First: on `node`, `journalctl -k -g oom-kill --since -2h`: `task=` is the process, `task_memcg` its slot. `exec-pool
list` shows the sessions parked `turn_memory_kill`. From a slot with `homelab.execPool.monitoring` (an alert
investigation), read only, the same kernel lines with the task dump that names every process in the slice:
`curl -sG "$LOKI_ADDR/loki/api/v1/query_range" --data-urlencode 'query={host="<node>"} |~ "oom-kill|invoked oom|^\\[ *[0-9]+\\] +1000 "' --data-urlencode start=<kill time - 30 s> --data-urlencode end=<kill time + 30 s> | jq -r '.data.result[].values[][1]'`;
each slot's memory before it is `homelab_guest_memory_bytes{worker}` (and `_peak_bytes`, since the slot started), the
slice's `homelab_guest_slice_memory_bytes` against `homelab_guest_slice_memory_max_bytes`, every minute.
Too many heavy jobs at once (four sessions each evaluating a host) is the usual cause: tell those sessions to run it
one at a time, or wait for the others. On 25 Nov both kills were a push hook's `nix flake show` (light lock) beside
another slot's `pool-merge-check` host evaluation (heavy lock); the merge check now takes the light lock as well.
On 2 Dec a push hook's flake show alone reached 7.5 GiB in one process; it now runs its checks 8 to a process under a 3G
heap cap, 3.65 GiB at most measured on 2 Dec (#1161), while `pool-merge-check`'s flake show of a merge is still one process.
Do not: give a slot its own MemoryMax or MemoryHigh: below the slice it kills or stalls a build the pool had room for
(modules/workers/core.nix, the slice's settings).
Rollback: none; the increase ages out of the 2 hours once the kills stop.

## ExecPoolPrepareFailing

Fires: three or more runs on `node` failed before their agent started at the same `step` within an hour, for 5
minutes (`exec_pool_prepare_failures_total{step}`: a prepare step's unit, such as `exec-pool-clone` or
`exec-pool-checkout`, or `admit`, `attach`, `manifest`, `turn` outside one). Each requeues its task and spends a try,
so repeated ones end as `attempts_exhausted` with nothing run. The first failure of a step after a host boots creates
the series, so it counts from the second.
First: `exec-pool result ID` for one of them: its output reads `prepare failed at <step> (exit N):` and the step's
stderr tail (git exit 128 is usually the repository URL, the credential proxy or a missing rev). On `node`,
`journalctl -u 'exec-pool-runner-*'` has each run's `failed_step` and `stderr_tail`.
Do not: raise the task's max attempts to get past it; the cause repeats.
Rollback: none; the increase ages out of the hour once prepares succeed.

## ExecPoolSessionStalled

Fires: the session `task`, last run on `host`, has waited for 5 minutes after a turn that parked as `reason`
(`turn_error`, `turn_memory_kill` or `turn_timeout`) with no automatic continue left and nothing in its inbox but input
held past the backoff (`exec_pool_session_stalled`, one series per session, the queue's textfile on acer; so a second
stall on the same host and reason pages on its own). A turn whose input never reached the agent (its pane or prompt
failed) counts as an error turn, its input held until the next continue is due. A turn that ends in an error gets up to three continues in a row, due 10, 30 and 90 minutes after
it (a rate limit is not met again at once); one stopped at its time limit up to two at once, the third waits. Each
continue is a new turn told what happened, never a replay of its last action. Errors and timeouts mixed share one
run, at most four turns. A message starts the count again.
Finished work does not page: a session whose `exec_pool_session_open_age_seconds` row has `ship="merged"` or
`ship="done"` (its PR merged, its issue closed) is left out. A session the shipper does not track (`ship=""`) still
pages, and so does one in `exception`, where the shipper puts a PR closed unmerged for a person to decide.
First: the alert names it (`task`); `exec-pool status ID` has its turns and
`exec-pool logs ID` (`--turn N` for an older one) what the agent printed: a rate limit or expired login, a broken
slot (`exec-pool result ID`), or a task too big for one turn. Fix that, then
`exec-pool send ID --prompt TEXT` saying what happened and what to do next.
Do not: send it "continue" while the cause stands; it fails the same way and stalls again after three more turns.
Rollback: none; the alert clears when the session is woken or cancelled (`exec-pool cancel ID`).

## ExecPoolReviewWaitLong

Fires: the oldest shipped session in `review_queued` on the queue's host (`node`) has remained unresolved for over 20
minutes, for 5 minutes (`exec_pool_ship_oldest_seconds{state="review_queued"}`, the time since it entered that state
in the shipper's ledger, migration 0032). The reviewer may still be queued or running.
First: `exec-pool ship events --exceptions` on the queue's host, then `exec-pool list` for the reviewer task's state and
unblock it. A full pool can leave it queued; a running reviewer can still be working through the review.
Do not: start a second reviewer by hand for the same head; the ledger records one per head.
Rollback: none; the alert clears when the shipped session leaves `review_queued`.

## ExecPoolShipException

Fires: a shipped session has sat in `exception` for over 10 minutes (`exec_pool_ship_oldest_seconds{state="exception"}`;
`exec_pool_ship_exceptions_open` counts them by the code before the first colon of the exception's detail). The shipper
stops there and waits for the coordinator.
First: `exec-pool ship events --exceptions` on the queue's host: the session, its pull request and head, and why. Decide
it as the coordinator (send the session on, close it, or merge by hand), then move its ledger state on.
Do not: edit `ship_tasks` rows in the database to clear the alert; the history in `ship_events` would no longer say
what happened.
Rollback: none; the alert clears when no session is in `exception`.

## ExecPoolShipperDown

Fires: the queue's host (`node`) has recorded no shipper ledger event (`exec_pool_ship_events_total`) for 2 hours while
session turns kept parking (`exec_pool_session_turns_total` rose), for 10 minutes, on a queue where the shipper has run
before (a queue it never ran on stays quiet).
First: `exec-pool ship events --exceptions` on the queue's host for the last thing it did, then the shipper unit's
status and journal there.
Do not: ship parked sessions by hand meanwhile without recording it; the shipper reads the ledger when it returns.
Rollback: none; the alert clears with the shipper's next event.

## ExecPoolSlotProbeFailed

Fires: `exec-pool-slot-probe` (`modules/workers/execution-pool.nix`, every 5 minutes on each host with pool slots)
found one `check` failing in pool slot `slot` on `node` with no pass for 12 minutes: its last sample in the past 8 minutes
is 0 (`last_over_time(exec_pool_slot_probe_ok[8m]) == 0`) for 12 minutes, so at least two failed runs, and one run the
slot skipped between them (a reset) does not restart the count; one failed run that then passes, or whose slot then
goes away, does not fire. It runs in every slot whose container is up and whose system has booted, as the slot's user through
`systemd-run -M`, and makes no model call: `dns` resolves github.com through the slot's resolver; `model` (slots
offering claude) asks the model proxy (`127.0.0.1:4100` in the slot) for `/v1/models`, which needs the host's route and
credential to reach the provider; `github` asks the GitHub proxy (`127.0.0.1:4102`) for the first
`homelab.execPool.repos` repository's refs, as a fetch does; `run` 0 means the probe could not run in the slot or its
report did not parse, or gave no result within 75 s (each check has 10 s; the guest's details reach the probe's journal
cut to 200 characters and escaped), or the slot's container is up but its system manager cannot be reached
(`systemctl -M <slot> is-system-running` fails or prints anything but a running, degraded or booting state). Each slot
is probed on its own thread under its own deadline, and each check under its own, so one slot's or one check's hang
costs only its own samples. The guest's unit is a oneshot bounded by `TimeoutStartSec=60`. A slot that
is down, paused, or starting or stopping has no sample, so a reset between runs does not fire; a slot whose system never
finishes booting has none either, and this alert does not cover it.
A failure across a host's slots is a host or network cause (#1257: the slots' resolver, lenovo's AdGuard, stopped
answering them), one slot alone that slot's.
First: `journalctl -u exec-pool-slot-probe -n 40` on `node` names each check's error; for `dns`, `cat /etc/resolv.conf`
in the slot and whether that resolver answers from the host and from the slot (`DnsDown` reads only AdGuard's control API); for `model` or `github`,
`systemctl status dev-env-egress` on `node` and its journal; for `run`, `systemctl status container@<slot>` and
`machinectl list`.
Do not: restart the slot's container or reset it while a session runs there: it holds the session's uncommitted work;
fix the path and the next run clears it.
Rollback: none; the alert clears once a run passes. To silence the probe, stop `exec-pool-slot-probe.timer` on `node`.

## ExecPoolSlotProbeStale

Fires: `exec-pool-slot-probe` on `node` has not rewritten `/run/node-exporter-textfile/exec-pool-slot-probe.prom` for
over 15 minutes (`node_textfile_mtime_seconds`), or its timer is active (`node_systemd_unit_state`) and the file does
not exist on a host up for over 15 minutes, for 5 minutes, though the timer runs it every 5 minutes: the last samples
stand, or there are none, so ExecPoolSlotProbeFailed can neither fire nor clear. The probe publishes the file whole or not at all
(a temporary file renamed over it) and exits 0 when it could not, logging `not published`, so a failed write never fails
the unit or degrades the host (a deploy's post-deploy check is not failed by it): this alert reports that failure,
whether the write failed after earlier ones succeeded (the file ages) or from the first run after boot (the file never
appears while the timer runs). A timer that never fired after boot is the second arm too; a timer stopped later ages the
file; a host whose pool was turned off keeps its last file in `/run` until it reboots and ages it.
First: `systemctl status exec-pool-slot-probe.service exec-pool-slot-probe.timer` and
`journalctl -u exec-pool-slot-probe -n 40` on `node` (`not published` names the write's error, often a full `/run`:
`df -h /run`).
Do not: delete the file on a host whose pool is on: the alert would clear and the probe still not run.
Rollback: none; the alert clears with the next written run. On a host with no pool slots, remove the file.

## ExecPoolQuotaParking

Fires: the queue's host (`node`) enforces a quota policy (`exec_pool_quota_enabled` 1, `homelab.execPool.quota`) and
in the last 30 minutes it parked a claim (`exec_pool_quota_parks_total` rose; one per attempt, epoch and policy
revision, so a retried claim is not counted again) or holds an account paused (`exec_pool_quota_account_paused_seconds`
above 0, after a turn failed with its usage unknown), for a minute. Parked work stays queued; nothing resumes it on its
own (docs/records/execution-pool-contract.md#quota-admission).
First: `exec-pool quota-status` on the queue's host: `parkDecisions` counts the current revision's park reasons
(`exec_pool_quota_parks` by `reason`), `accounts` each account's pause and reservations. An unknown or stale budget,
an exhausted account or a pause is the owner's to settle: a fresh confirmed budget in `homelab.execPool.quota` and a
deploy, or the policy disabled.
Do not: edit `quota_account_locks` or `quota_decisions` to clear it; the audit and the charges in the window would no
longer say what was admitted.
Rollback: none; the alert clears 30 minutes after the last park once no account is paused, or when the policy is
disabled.

## CodexLoginRefreshFailed

Fires: the owner's ChatGPT login the egress proxy signs the slots' Codex calls with (`sam.workers.codexAuthFile`,
`/home/lukas/.codex/auth.json` on `node`) failed or timed out on its last refresh (`codex_egress_refresh_failed`), or
its access token expires within the hour while a login exists (`codex_egress_access_token_expiry_timestamp_seconds`),
for 5 minutes. `codex-egress-refresh.timer` lets upstream Codex, as `lukas`, refresh it in place once half the token's
life is gone; a failure is never retried while the refresh token is the same, as it may already be spent and a reused one fails for good
(`refresh_token_reused`).
First: on `node`, `journalctl -u codex-egress-refresh.service -n 20` says why (no answer in time, or no new refresh
recorded). Then the owner signs in again on `node` as `lukas`: `codex login --device-auth` (or the plain
`codex login`), which rewrites that file. The new login clears the failure at the timer's next run, within 15
minutes, and `codex-egress-token.path` hands the proxy the new token at once.
Do not: copy `auth.json` to or from another machine, or point a second host's Codex at it: a second writer spends the
same refresh token.
Rollback: none; with no login the runners stop offering codex and submit refuses a Codex task.

## AlertInvestigationFailed

Fires: on the host that runs `alert-investigations` (`modules/homelab/alert-investigations.nix`, lenovo, for the
names in `modules/homelab/alert-investigations.json`, whose pages also link that alert's issue), an investigation it started in the last 6 h failed, or for 15 minutes
it has not read Alertmanager. An investigation is one read-only incident-investigator pool session per firing that
lasted 15 minutes, its report a comment on the issue titled `Alert: <name>` (label `alert-investigation`); it fails
when `exec-pool start` refuses it, the session ends `failed`, or `cancelled` or `needs_review` before its turn ended
(after it, the turn's report is posted and counts as reported), its first turn ends
without a report, the session pushed `pool/<task id>` (it is read-only), no report came within 3 h (it is cancelled),
or the report could not be posted. A name reported less than 6 h ago starts no new investigation; a firing still
active after that starts one. The issue is public: a posted text has secret-shaped values
(tokens, keys, `password=`) replaced by `[redacted]`, and the session is told to quote none. With `investigated`, an investigation of that alert failed; without it, the trigger
is blind.
First: on lenovo, `journalctl -u alert-investigations.service` names the session and the reason;
`homelab_alert_investigation_failures_total` counts them by reason. The issue holds the session id: `exec-pool result
ID` and `exec-pool logs ID` show what it did. A pushed branch is left for the owner to read and delete. Without
`investigated`, `curl -sf http://alertmanager.fleet.sammasak.dev:9093/-/ready` from lenovo.
Do not: delete `/var/lib/alert-investigations/state.json` to clear it; the counters and the per-name issue numbers
live there, and every firing still active would be investigated again.
Rollback: `homelab.alertInvestigations.alerts = [ ];` on lenovo and deploy (or drop a name from the JSON and deploy lenovo
and black-pi); started sessions stay in the pool.

## AlertInvestigationsStale

Fires: `alert-investigations` on the host has not rewritten `/var/lib/alert-investigations/alert-investigations.prom`
for over 20 minutes: its timer (every 2 minutes) stopped or every run hangs, so nothing is investigated and
AlertInvestigationFailed cannot fire.
First: `systemctl status alert-investigations.timer alert-investigations.service` and `journalctl -u
alert-investigations.service` there. A run waits up to 120 s per command (ssh to the pool host, gh).
Do not: write the textfile by hand.
Rollback: as AlertInvestigationFailed's.

## Reading an alert from a slot

What an investigation session (the prompt `alert-investigations` writes) may read beyond its evidence, GET only, through
the slot's egress proxy (`modules/workers/default.nix` `monitoring`; any other path is refused with 403):

| what | route |
|---|---|
| a unit's journal | Loki `$LOKI_ADDR/loki/api/v1/query_range`, `{job="host-journal",host="<host>",unit="<unit>"}` (e.g. `unit="scheduled-gate.service"`, host `acer-swift`, for ScheduledGateRed) |
| gate records, one per step | Loki `{job="platform",kind="gate-step"} \| logfmt`, by `check`, `result` and `head` (`kind="gate"` for the run) |
| the rules Prometheus loaded, their state and last evaluation | `$PROMETHEUS_URL/api/v1/rules`, and `/api/v1/alerts` |
| a series | `$PROMETHEUS_URL/api/v1/query` or `query_range` |
| what Alertmanager holds | `$ALERTMANAGER_URL/api/v2/alerts` |
| a pool session | `exec-pool status ID` and `exec-pool result ID` are read verbs on the pool host only: no slot has the command, so the report names them under Not checked with the id |

A cause already fixed on main: `git log origin/main` in the checkout (fetch first) and the merged pull requests touching
the alert's module name it; the report says it is fixed on main, names the pull request and whether the host runs it
(`homelab_nixos_info`).

## ExecPoolSessionsLarge

Fires: on a pool host (acer, msi), the slots' session docks (`/var/lib/workers/.sessions/dock/<slot>/cur`, one session
turn's checkout and home each, made afresh every turn) have held over 70% of the workers' state filesystem for 30
minutes. `dev-env-sessions-metrics` (`modules/workers/core/session-metrics.nix`) writes the bytes every 15 minutes, with no ids. A dock
is removed at its park once the work is on the remote; one kept after a failed park push stays (ExecPoolParkPushFailing).
First: `sudo du -sh /var/lib/workers/.sessions/dock/*` names the largest; a running turn's build outputs shrink at its
park.
Do not: delete a dock whose slot has `dock-busy` beside its run directories (`/var/lib/exec-pool-exec/<slot>/`): it
holds a running turn or unpushed work.
Rollback: none; the alert clears when the docks fall under 70%.

## ExecPoolCompactionWindowCostlier

Fires: over the last day, the Claude turns on a pool host's slots with a declared `sam.claude.autoCompactWindow`
(`variant`, the window in tokens) cost over 1.5 times per turn what the same host's default slots cost, with Shunt off
on both sides and at least 10 turns on each, for an hour. Read from the `host_variant:exec_pool_session_*:increase1d`
records (`modules/homelab/monitoring/rules/exec-pool.yaml`): the queue's usage by the arm (window and Shunt) each slot's
runner records with its turns (`EXEC_POOL_ARM`, `modules/homelab/exec-pool-runner.nix`). This is #626's live
comparison judging the window worse.
First: the "Compaction window on versus off" table in the Agent harnesses dashboard (Sessions row): tokens per turn and
per session, turns per session and auto compactions per session per variant. One long session on the on side can carry a
day; `exec-pool list` names the sessions.
Rollback: set that slot's `sam.claude.autoCompactWindow` back to null in its host's guest module
(`services.devEnvironments.guestModules` in `hosts/<host>/configuration.nix`) and deploy the host; the slot's next turn starts with Claude's
default. The alert clears when the day's ratio falls under 1.5.

## PoolCostPerMergedChangeHigh

Fires: over the last 3 days the pool changes whose pull request merged cost over 8 USD each on average (about twice
the 25 Nov mean of 3.82 USD), with at least 10 of them, for an hour (Loki's ruler on black-pi). Read from the lines
`exec-pool-session-report` logs on acer, one per merged change with the cost its turns reported (#806's ledger). Its
`query` is LogQL, for Grafana's Explore.
First: `exec-pool sessions --merged --limit 20` on acer: the costliest changes, their turns and where their time went;
then the "Merged changes per day" table in the Agent harnesses dashboard, by agent and model.
Do not: read the day's cost from `increase()` over `exec_pool_session_cost_usd_total` over a range before acer's
deploy of #806's fix: that counter's float sum dropped by its last bit and every drop read as a reset.
The deploy itself can drop each series once in its last bit (the exact sum replacing the float one), so leave out
the day after it too.
One-shot tasks report no cost: the alert and the table divide by the changes that reported one.

## ShuntDelegationFailing

Fires: over a quarter of the bulk-read delegations in the collector's 24 h window failed with auth, rate_limited,
model_unavailable, timeout or error, with at least 10 attempts, for 30 minutes. Refusals by policy (private, secret,
sensitive, invalid) count as attempts, not failures. Sessions still get the fallback: they read the file themselves,
so the cost is context, not correctness. The window is 24 h, so it resolves only once the failures age out of it or
the share drops.
First: on the host, the outcomes without any content:
`jq -c 'select(.hook == "bulk-read") | {ts, result, files, bytes, exit_status, claude_exit, model}' ~/.local/state/claude-hooks/$(date -u +%F).jsonl`.
auth: the OAuth token (`/run/secrets/claude_oauth_token`); rate_limited or model_unavailable: the model's quota or
availability; timeout: the `files` and `bytes` the timed-out calls delegated.
Rollback: `SHUNT_DISABLE=1` in the environment the sessions start from, or `sam.claude.bulkReader.enable = false`.

## ShuntSilent

Fires: on a host or worker whose series say `shunt="on"` (its declared `sam.claude.bulkReader.enable`: lenovo, acer's
slot pool1), the agent made a Bash call in the last hour (validate-bash logged it) but no Shunt hook has logged for 2 h, for an
hour; or a Shunt hook logged `error` (shunt-spill could not save an output) or `nostate` (shunt-read/shunt-bash could
not keep its state) in the collector's 24 h window. An off worker never fires, so the on/off comparison it guards is
the one between `shunt="on"` and `shunt="off"` series.
First: in the home it reads (the owner's on the host; a worker's is `/var/lib/workers/<worker>/home` on the host,
as root), `jq -r '.hooks.PreToolUse[].hooks[].command' .claude/settings.json | grep shunt` (no line: the hooks are
not registered, e.g. a skills pin without them), then the results without any content:
`jq -c 'select(.hook | startswith("shunt-")) | {ts, hook, result}' .local/state/claude-hooks/$(date -u +%F).jsonl | tail`.
`SHUNT_DISABLE=1` in the session's environment also silences them, and a session started before the switch keeps
the hooks it started with: restart it.
Rollback: `sam.claude.bulkReader.enable = false` for that host or worker (acer: the guest module in its configuration).

## ShuntHookOverhead

Fires: on a `shunt="on"` host or worker, Shunt's own Bash hooks (shunt-bash, shunt-spill) took over 100 ms per
Bash call in the collector's 24 h window (`shunt_hook_time_ms` over `shunt_bash_calls`), over at least 50 calls, for
an hour. shunt-read runs per Read, not per Bash call, and bulk-read's child replaces a read: neither is counted. The off side's
comparable is validate-bash's time per call (`shunt_hook_time_ms{hook="validate-bash"}`), which runs on or off, on
the Agent harnesses dashboard; a host that is slow on both sides is load, not Shunt. The bound is 100 ms: on 25 Nov 2026 the hooks
took about 10 ms per call (peak 80 ms, on pool1 under 50 calls), and validate-bash 24 to 95 ms.
First: the hooks' p95 in the alert's query, then the slowest records without any content:
`jq -c 'select(.hook | startswith("shunt-")) | {ts, hook, result, duration_ms}' .local/state/claude-hooks/$(date -u +%F).jsonl | sort -t: -k6 -n | tail`
in the home it reads.
Rollback: `sam.claude.bulkReader.enable = false` for that host or worker and switch, or `SHUNT_DISABLE=1` in the
environment its sessions start from. The window is 24 h, so it resolves once the slow calls age out of it.

## LLMGatewayDown

Fires: black-pi's Prometheus cannot scrape llm-gateway's admin port on acer (9091) for 5 minutes, or has no such
target. Pi, Open WebUI and factum have no LLM path.
First: on acer, `systemctl status llm-gateway` and `journalctl -u llm-gateway --since -15m`. A unit skipped, not
failed, has no `state.sqlite3` (the header of `modules/homelab/llm-gateway.nix`).

## LLMGatewayFreeFloorLow

Fires: every tier-2 (free floor) quota group has under 10 % of its daily allowance left, for 10 minutes. Requests fall
to msi or get a 429 until 00:00 UTC.
First: from lenovo, `curl -s http://acer-swift:9091/status | jq .quota_groups` for which group is spent.
