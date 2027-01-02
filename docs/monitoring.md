# Monitoring

Where each part of the fleet's monitoring runs, what reads what, and which build checks hold it. The source of truth
is the modules named here; this page only maps them.

## Where it runs

| host | service | listens on | read by |
|---|---|---|---|
| black-pi | Prometheus (`modules/homelab/monitoring/prometheus.nix`), 15 d or 1500 MB, OTLP and remote-write receivers on (either lets a `from` host write any series) | fleet address :9090 | Grafana; acer's alloy-otlp writes; Loki's ruler writes; lenovo's watchdog |
| black-pi | Alertmanager (`modules/homelab/monitoring/alertmanager.nix`), one unclustered instance | fleet address :9093 | Prometheus; Loki's ruler |
| black-pi | Grafana (`modules/homelab/monitoring/grafana.nix`), sign-in through Authentik only | fleet address :3000 | acer's Caddy (grafana.sammasak.dev) |
| black-pi | Loki (`loki.nix`), ruler on | fleet address :3100 | every fleet host's journal collector |
| black-pi | blackbox exporter (`modules/homelab/monitoring/blackbox.nix`), probes of the public and inside names | 127.0.0.1:9115 | Prometheus |
| every fleet host | node-exporter (`modules/homelab/monitoring/node-exporter.nix`), systemd collector and automatic service-restart counters on | fleet address :9100, black-pi alone | Prometheus |
| every fleet host | journal collector (`journal-collector.nix`), a fragment of the host's one Alloy (`modules/homelab/alloy.nix`) | 127.0.0.1:12345 (on acer the instance's :12346 below) | nothing (it pushes to Loki) |
| a host with `sam.fleet` `gpu = "nvidia"` | nvidia-gpu exporter (`modules/homelab/monitoring/gpu-exporter.nix`) | fleet address, black-pi alone | Prometheus |
| acer | alloy-otlp (`modules/homelab/monitoring/alloy-otlp.nix`, `homelab.alloyOtlp.enable`), the harnesses' OTLP intake, a fragment of acer's one Alloy | 127.0.0.1:`sam.fleet.otlpPort` (4318) behind otlp.sammasak.dev; the instance's metrics on `sam.fleet.listeners.alloy-http` (:12346), so job alloy-otlp also carries acer's journal writer | Prometheus |
| acer | llm-gateway's admin listener | :9091 | Prometheus |
| acer | Caddy's metrics site (`modules/homelab/edge.nix`), plain HTTP: Caddy's `/metrics` and Authentik's two loopback metrics listeners at `/authentik/{server,worker}/metrics` | :9180, black-pi alone | Prometheus (jobs `caddy`, `authentik-server`, `authentik-worker`) |

Which host may reach which port is `sam.fleet.listeners` (`modules/core/fleet.nix`); `modules/core/network.nix` turns it
into firewall rules. The scrape jobs are in `prometheus.nix`, the probe jobs in `blackbox.nix`, both as `homelab.monitoring.server.scrapeConfigs`. The node-exporter and nvidia-gpu targets come from `sam.fleet.hosts`, so a host
added there is scraped, labelled `node=<hostName>` and, if it `sleeps`, `sleeps="true"`.

## Inside and outside names

Two name spaces, both from `sam.fleet`:

- Outside: `<site>.sammasak.dev` for each of `sam.fleet.sites` under `sam.fleet.domain`, through Caddy on the edge, with
  Authentik where the site has it (`edge.nix`); black-pi's blackbox probes every one (`blackbox.nix`).
- Inside: every listener and ntfy as `<listener>.fleet.sammasak.dev` (`sam.fleet.zone`), with its port, for
  example `http://prometheus.fleet.sammasak.dev:9090`, `http://loki.fleet.sammasak.dev:3100`,
  `http://alertmanager.fleet.sammasak.dev:9093`, `http://store-cache-acer-swift.fleet.sammasak.dev:5000`. lenovo's
  AdGuard answers each with its serving host's LAN address (`adguardhome.nix`), so the fleet and its slots resolve
  it; no login, the firewall's `from` is the boundary. A listener's `dnsName` and `dnsUrl` give the name.

The inside names point straight at the serving host, not at the edge, so monitoring and the caches keep working
when acer or Caddy is what broke; the cost is the port in the URL. Services keep `url` (the address), so nothing
they do depends on DNS. Neither can be answered from outside: `edge.nix` fails evaluation on a site or certificate
in the zone, `adguardhome.nix` on a hand-written rewrite in it, and black-pi's `InsideNamePublic` fires when 1.1.1.1
answers one. A name in the zone with no listener falls to the `*.sammasak.dev` rewrite, the edge, which serves
nothing there.

black-pi's probes are `blackbox.nix`: each site expects a 2xx unless `probeExceptions` names its path or module
(docs/adr/0049-public-names-probed-as-a-browser.md); `inside-names` covers every tcp listener and ntfy on an awake host
whose firewall admits black-pi, by `reaches` in `lib/firewall.nix`: a listener's `from`, or a public entry matched by
the `publicOn` and `opens` `network.nix` also renders from (docs/adr/0050-inside-listener-probes.md,
docs/adr/0051-inside-names-resolve-as-agents-do.md); flake-modules/fleet-contract-check.nix holds the job to each host's rendered rules (`insideNames` in `lib/firewall.nix`, shared with the job); the
exporter logs at warn (docs/adr/0052-blackbox-logs-at-warn.md).
`chat` expects 200 on Open WebUI's unauthenticated `/health`, through the edge's LAN guard, so `probe_success` for it
reads the route and the backend together; a 502 there before `homelab.assistant.enable` on acer means the route is
served and nothing listens on the assistant's port.

GPU power metrics distinguish the requested software limit
(`nvidia_smi_power_limit_watts`) from the effective enforced limit
(`nvidia_smi_enforced_power_limit_watts`). Hardware and software thermal slowdown
also have separate `nvidia_smi_clocks_event_reasons_*_thermal_slowdown` gauges.
The GPU and LLM gateway dashboards show both; missing series remain unknown,
not proof of an inactive reason. The exporter fixture deliberately uses different
power limits and thermal flags and checks their emitted values. Source checks
do not replace driver/scrape acceptance after the exporter is activated.

What a host writes into node-exporter's textfile directory (`/run/node-exporter-textfile`):
- every fleet host: `nixos.prom`, the activated generation, NixOS version and toplevel (`pkgs/nixos-textfile`, at
  activation)
- lenovo: `adguard.prom`, AdGuard's status and query counts, read from its loopback API every minute
  (`scripts/adguard-textfile.py`, `adguardhome.nix`)
- a host with worker slots (acer, msi, asus): `worker-snapshot-<slot>.prom`, the slot's last good snapshot's size,
  tar seconds and finish time, written by each snapshot (`scripts/worker-snapshot.py`, `modules/workers/core/snapshot.nix`)

Two collectors keep their own textfile directory, which node-exporter also reads: `shipping.prom` on lenovo
(`shipping-metrics.nix`) and `nav.prom` on acer, lenovo, asus and msi (`nav-metrics.nix`), plus one
`nav-guest-<name>.prom` per guest on a host with dev environments (acer, `/var/lib/nav-metrics-guests`).

Every journal-collector host also exposes bounded local reader/export/filter counters
through `/run/journal-metrics/journal.prom`; see [delivery semantics and acceptance](journal-delivery-metrics.md).

Bounded labels: Caddy runs `metrics` without `per_host` (it would label any HTTPS Host as sent), so its series split by
server, not by name. Authentik gets the matched name without a client port as Host, and the Authentik jobs drop the
`authentik_outpost_*` family (its method label is the client's) and carry a `sample_limit`.

See [the measured improvement cycle](monitoring-improvement-cycle.md) for the fleet coverage matrix, repeatable baseline, issue ownership and before/after acceptance.

## Dashboards

`modules/homelab/monitoring/dashboards/*.json`, rendered by `dashboards.nix` and provisioned from
`/etc/grafana-dashboards` into the Observability folder.
- A dashboard declares `{"name": "node", "type": "custom", "multi": true, "includeAll": true}`, and the fleet's
  hosts become its options, all selected; no dashboard lists a host by hand.
- A stat or bar-gauge panel whose query returns nothing prints its "no data" in the theme's text colour, never in
  the first threshold colour (green on most panels): `dashboards.nix` adds that value mapping to each one that has
  none of its own (#2057).
- Every panel carries a description, a sentence on what it shows and what a good or bad reading is; rows and text
  panels are exempt. `modules/homelab/monitoring/dashboard-descriptions.nix` fails black-pi's evaluation, and with
  it `grafana-dashboards`, when a panel without one is not in
  `modules/homelab/monitoring/panels-without-description.txt` or a listed panel has gained one. The list only
  shrinks (#2057): 172 panels when it was written.
- Deleting a file deletes its dashboard at the next switch (`disableDeletion = false`). A dashboard edited in the UI
  cannot be saved: change the JSON.
- The factory's front page (#2018) is generated in Nix: `modules/homelab/monitoring/dashboards/factory-map.nix` draws one Canvas panel per
  machine of `docs/factory-states.md` from a table of states, and `modules/homelab/monitoring/dashboards/factory-work-item.nix` is the page
  behind the work item cards; both read their colours and names from `modules/homelab/monitoring/dashboards/factory-look.nix`. The
  `grafana-dashboards` check fails when a state of that document has no card, a card is no state, an arrow is no
  transition there, or a card shows another limit. Both pages filter on a Project menu (`repo`). A number whose
  exporter stamp is over 20 min old reads "stale", one whose series is gone reads "no data", never 0 (#2048). The same
  check fails a panel or rule that matches a label the exporter's fixture runs never wrote on that metric
  (`checks.x86_64-linux.factory-outcomes` writes the list), and fails evaluation when the map reads a series that
  `FactoryMapSeriesAbsent` does not watch. Each card ends in who acts next and what they do; the check holds the who to
  the document's Owner column. Every `Factory*` alert carries a `dashboard_url` to one of the two pages and a plain
  `next_action` starting with who acts (`checks.x86_64-linux.monitoring-alert-routes`); ntfy's Click is the
  `dashboard_url` when the alert has one, with the runbook as a line of the message, and the map's Open alerts table
  reads `next_action` from the rule file. Canvas needs `[plugin.canvas] as_external = false` (the built-in
  panel, gone in Grafana 14) and the `canvasPanelPanZoom` toggle, both set in `grafana.nix`.
- The factory map's last row, "Transition failures, 24 h" (#2324), has one stat per transition failure of 27 Dec,
  numbered as that issue's table: the worst breach in 24 h of the condition its alert watches, 0 (green) when there
  was none. Row 1 is FactoryReviewUnclaimed, 4 HerdrPaneBlocked, 5 the deploy failure page, 7 FactoryReadyUnclaimed,
  8 FactoryHeavyLockWait.
- The front door (#2057) is `home.nix`, "Start here": what the system is in words, six tiles for what is wrong now,
  the path of one change with the items at each step, one row per project, the hosts' last 24 h and the alerts
  firing. `project.nix` is the page behind each project row, one template for every repository
  (`var-repo`): its work by step, merges against the week before, first-review share, what waits to go live, cost,
  open pull requests and its alerts, each pull request number a link to GitHub. Both take their helpers from
  `page.nix` and their status colours from `factory-look.nix`; neutral numbers wear the theme's text colour, so
  both read in light and dark.
- `project.nix` is a function. Called with `{ }` it is the page with the Project
  picker (the same `repo` variable as the factory map, one value at a time), and its links open the map and the
  work item page filtered to that project. A project that wants a page of its own calls it with
  `{ uid; title; repo; panels; }` in `dashboards.nix`: `repo` pins the page to one repository, and `panels` are that
  project's own panels, laid out from `y = 0` in a 24-column grid and placed under the six tiles, above the rest.
- The limits page (#2100), `modules/homelab/monitoring/dashboards/factory-limits.nix`, answers what limits the factory now and why: the
  fullest measured limit, tokens and cost, each host's memory, pressure, heavy lock and slots, and each work item
  state against its limit with the likeliest reason it waits. It takes the state limits from the map's own queries, so
  the two cannot disagree. The Claude plan's five-hour and weekly use comes from lenovo's status line through
  `scripts/usage-reset-pages.py`. Its text panel names the limits no exporter writes yet; none of them is drawn as zero.
- The throughput page (#2664), `modules/homelab/monitoring/dashboards/factory-throughput.nix`, draws the same factory
  over time (7 days): delivered, slots, items and waiting by state, lead time, tokens and quotas. Each limit is a line
  read from the value its alert uses (`modules/homelab/monitoring/rules/factory.nix`, `scripts/usage-reset-pages.py`), red where an alert fires, with the
  alert named in the panel description; `modules/homelab/monitoring/dashboards/factory-throughput-lint.nix`, run by `checks.x86_64-linux.factory-throughput`,
  fails a panel with no line and no "no alert", or one naming an alert no factory rule defines.
- The blind reviewer's score (#2057) is a metric: each review is one `dashboard_review:score` recording rule in
  `modules/homelab/monitoring/rules/dashboard-review.yaml`, its value the score out of 10, `review` its two-digit number and `counted` "yes"
  only when every data source answered in the render. Add a rule after each review; "Start here" draws them as one
  bar per review with the line at 9, counted in the accent colour and the rest grey.
- Agent harnesses, "On versus off": the table gives each host/worker's Shunt and window; compare per Bash call or
  main-thread request, never raw totals. "Shunt helps": on workers spill and redirect and send fewer context tokens
  per request than off ones, compactions per request not rising. "The 300K window helps": a worker with a 300K window
  compacts less per request than a default one with the same Shunt. Today no worker sets the window and acer's host sends no Claude
  events, so neither claim isolates until two workers differ in one setting.
  A guest's token and cost series carry `worker` (the relay's stamp), so tokens per session split by worker too.
  A PR's `factory_pr_tokens` and `factory_pr_cost_usd` (`pkgs/factory-outcomes/pr_tokens.py`) sum each of its
  `Session:` lines' whole session up to the merge, so they are per session: exact for a slot that runs one session per
  issue, while a long-lived pane that did several jobs in one session gives each PR naming it the whole session
  (skills#278 reads 207.88 USD).
  Per task (#2497): each picker job, from its `Slot: <host>-<worker>` / `Job: <role>` claim to that slot's `Freed:`,
  `Timeout:` or signed `Done:` (else the PR's end), is summed from the slot's own api_request events (`host_name`
  and `worker`) into `factory_task_tokens` and `factory_task_cost_usd` by role, model, harness and slot, with
  `outcome` merged or closed and `factory_task_rounds` per PR; a merged PR with jobs takes its `factory_pr_*` from
  their sum, and every merged PR writes `factory_pr_tokens_unknown`, so its mean is the unknown share.
  `factory_role_tokens_24h` and `factory_role_cost_usd_24h` price the last 24 h of every session as coordinator
  (`worker=coordinator`), pane (no worker) or slot.
- Work (`work.json`, #1226): what is queued, what shipped and what is live, from exporters only (no model call).
  Rows planned in #1226 and not built yet: usage, lanes, goals. Series per row:
  - Queue: `shipping_queue_issue_age_days{repo,issue,label}`.
  - PRs: `shipping_pr_open_age_hours{repo,pr,review,grade,mergeable,evidence}`, `shipping_prs_open_unread` and
    `shipping_pr_lead_time_hours`.
  - Shipped: `shipping_prs_merged_repo`, `shipping_prs_merged`.
  - Deploy lag: `shipping_deployed_info{host,node,sha}`, `shipping_deploy_lag_commits`, `shipping_deploy_lag_hours`,
    `shipping_pr_not_deployed`, `shipping_deploys`.

## Rules and paging

- Prometheus loads, by directory, `modules/homelab/monitoring/rules/upstream/*.yaml` (the kube-prometheus-stack mixins)
  and `modules/homelab/monitoring/rules/*.yaml` (`homelab.yaml` rendered by `modules/homelab/monitoring/rules/homelab.nix` from the fleet's power windows), the
  llm-bench scorecard and the shipping rules from `modules/homelab/monitoring/rules/shipping.nix` (`prometheus.nix`).
  - `factory.measures` (`factory.yaml`, #1945): the factory's stage times over 24 h as `:p50_24h` and `:p90_24h`
    (`factory:issue_to_claim_seconds` and `factory:claim_to_done_seconds` from the ready and running dwell buckets,
    `factory:done_to_first_grade_seconds`, `factory:done_to_merge_seconds`, `factory:merge_to_live_seconds` from the PR
    timestamps), `factory:verified_deliveries:count24h`, `factory:output_tokens_per_delivery:p50_24h` and
    `factory:unattended_merge:ratio24h`. Readers: #1921 (issue to claim), #1920 (claim to Done), #1922 (first grade),
    FactoryPrReadyToMerge (merge), FactoryNotLiveOnHost and the picker's rule 7 gate (live), FactoryNoDelivery
    (deliveries), #1944 roadmap 7 (tokens), the #1815 dashboard row (all).
    Deliveries, merge to live and tokens per delivery count nixos-config PRs only (the verified-live time exists for
    the deploy repository alone); a window with no exit or no PR records NaN or no series. Merge to live takes the PRs
    merged in the 24 h and each one's first verified host (#2540: a later batch's pass stamps older merges and other
    hosts days on), and the unattended ratio counts only picker merges.
- Loki's ruler (`homelab.loki.ruler`) evaluates the LogQL rules in `modules/homelab/loki-rules/fake/`: it
  remote-writes recordings to Prometheus and sends alerts to Alertmanager, both on black-pi over lo. Prometheus's
  rule view does not list them; Loki's `/prometheus/api/v1/rules` does. The `loki-ruler-black-pi` check runs them.
  - `host_worker:claude_code_auto_compactions:count1m{host,worker}`: Claude Code's auto compactions per minute (#626),
    each minute counted once: a sum over a day is a lower bound (late lines, minutes Loki was down).
    ClaudeCompactionLoop (`homelab.yaml`) fires when one host or worker sums over 5 in an hour.
  - `served_model:pi_ticket_local_tasks:count7d{served_model}` and
    `served_model:pi_ticket_local_reviewed:count7d{served_model}`: pi-ticket's local-lane issue outcomes in 7 days per
    served model, and those that reached a draft PR (#807); what is counted and why:
    [LocalLaneRescueHigh](alert-runbooks.md#locallanerescuehigh). pi-ticket pushes each outcome once, best effort, so
    both are lower bounds. LocalLaneRescueHigh (`factory.yaml`) fires when a model's share, reviewed over tasks, is
    under 30 % with at least 10 tasks.
  - UnitOOMKilled (warning): systemd logged an OOM kill in a system unit, named in `oom_unit`; while it fires, it
    inhibits NodeOOMKill on the same host, so one kill pages once.
- Alertmanager publishes every alert to lenovo's ntfy except Watchdog, HostExpectedOff, any alert labelled
  `notify="none"` and any `severity="info"` alert (no rule sets either today): those go to a null receiver. The shipping team's alerts are muted at night.
- HostExpectedOff marks a sleeping host that is off as planned. Inhibit rules keyed on it silence what the power-off
  causes (`alertmanager.nix`); TargetDown leaves that host's targets out itself (`homelab:node:off_as_planned`).
- lenovo's watchdog (`cluster-watchdog.nix`) checks the pipeline from outside: Prometheus and Alertmanager ready, and
  Watchdog firing.
- Host pages in `homelab.yaml`, beside the reachability ones:
  - NodeSystemdUnitFailed (warning, 15 m): any failed service, socket, timer, target or path unit.
  - NodeSystemdCollectorFailed (warning, 10 m): node exporter's systemd collector failed on a host, so every
    `node_systemd_unit_state` series of that host may be gone; while it fires, NodeSystemdUnitFailed and
    ShuntCollectorStale's failed-unit leg cannot be trusted on that host, the failed-unit tables get a "systemd
    collector failed" row added for it, and real failed units it still reported can appear with that row
    ([runbook](alert-runbooks.md#nodesystemdcollectorfailed)).
  - DnsDown (critical, 5 m): lenovo's AdGuard does not answer its status API.
  - DnsStatsStale (warning): `adguard.prom` has not been rewritten for over 5 min.
  - JournalEntriesDropped (warning, 5 m): Alloy's Loki writer dropped journal entries in the last 15 min on a host that is up.
  - JournalMetricsStale (warning, 10 m): the journal-metrics collection failed, is over 180 s old, or is missing on an up host.
  - BackupStale (warning, 10 m): a daily backup's last recorded success is over 36 h old.
  - BackupNeverRecorded (warning, 36 h): a backup has no valid success record.
  - BackupCollectorStale (warning, 15 m): the backup-metrics scan is over 900 s old, or acer or lenovo has no `backup.prom`.
  - OtlpWritesRejected (warning, 10 m): acer's alloy-otlp answered OTLP POSTs with 4xx/5xx in every 5 min window.
  - OtlpMetricsDropped, OtlpSessionSumDropped, OtlpLogsDropped (warning, 5 m): acer's alloy-otlp dropped metric points
    Prometheus refused, session sum points (deltatocumulative), or harness log lines in the last 15 min.
  - NodeTemperatureHigh (warning, 15 m): the Pi's `cpu-thermal` zone at 85 °C or more. x86 hosts page through NodeHwmonTemperatureHigh below.
  - NodeHwmonTemperatureHigh (warning, 10 m): a host's hottest hwmon sensor above 92 °C, less sensors marked critical at 105 °C or more (msi).
  - NodeCpuThrottlingHigh (warning, 15 m): a host's core throttle rate above twice its 7 day mean plus 10/s.
  - NodeFanStuck (warning, 5 m): every fan of lenovo or msi at 0 rpm (65535 ignored) while it is above 80 °C.
  - GpuThermalThrottling (warning, 10 m): the GPU reports hardware thermal slowdown
    (`nvidia_smi_clocks_event_reasons_hw_thermal_slowdown`).
- Each homelab and shipping alert's `runbook_url` and first diagnostic `query`: [alert-runbooks.md](alert-runbooks.md).
- The upstream rules leave out what this deployment cannot fire or deliver: the Alertmanager cluster alerts, the
  remote-write, service-discovery and target, label and body-size limit alerts, RAID and bonding (no host has either),
  and the two that only say Prometheus cannot reach Alertmanager (lenovo's watchdog pages that). Assertions in
  `alertmanager.nix` and `prometheus.nix`, and the `homelab.monitoring.server.scrapeConfigs` type in `server.nix` (every
  scrape job, static targets and no per-job limit), keep it unclustered, static and unlimited, and name the rules to restore if
  that changes. Each rule file's header names what it leaves out.

## Build checks

| check | holds |
|---|---|
| `grafana-dashboards` | every query on every dashboard: metric names against what the exporters really emit (node-exporter on its own fixtures with the deployed flags; the GPU check's output; Loki's, Alloy's, Caddy's and blackbox's name literals; llm-gateway's and Authentik's registrations; black-pi's Prometheus and Alertmanager and acer's alloy-otlp run on loopback (`scripts/monitoring-exposition.sh`); the writers' textfiles, AdGuard's from lenovo's sandboxed AdGuard; the OTLP allow-list; the rule files' records); PromQL through promtool, LogQL through logcli; jobs scraped or written; no host named by hand; every rule file Prometheus loads held to the same names and jobs; seeded failures, rule files included |
| `grafana-dashboard-removal` | Grafana itself, with black-pi's provider settings, deletes a removed file's dashboard and keeps ids across a restart |
| `gpu-telemetry-exporter` | the GPU exporter's fields against a fake nvidia-smi that heads the throttle fields `clocks_event_reasons`, as asus's driver does |
| `monitoring-alert-routes` | Alertmanager's routing (amtool) on black-pi's configuration: `notify="none"` and `severity="info"` reach no one, NodeTemperatureHigh and a warning reach ntfy, and the same alert without the label would notify |
| `monitoring-alert-annotations` | every alert in a rule file black-pi's Prometheus loads, every shipping and every Loki-ruler alert carries `summary`, `description`, `query` and a `runbook_url` naming a heading in a tracked doc ([alert-runbooks.md](alert-runbooks.md)), or upstream's page for a kube-prometheus-stack rule; a rule file with no alert fails; seeds without a query, without an anchor, with a dangling anchor and with an empty file beside a good one fail it. The `grafana-dashboards` check holds each `query`'s PromQL and names |
| `monitoring-rules-tests` | `promtool test rules` on every file in `modules/homelab/monitoring/rules/tests`, against `homelab.yaml` as rendered |
| `monitoring-config-msi-ms7758`, `monitoring-rules-sleeping-hosts` | black-pi's Prometheus, Alertmanager and blackbox configs checked on an x86 seed; the sleeping-host rules per host |
| `loki-config-msi-ms7758`, `loki-ruler-black-pi`, `journal-collector-config-black-pi` | Loki's config, black-pi's ruler and rules end to end (synthetic lines to Prometheus and a stub Alertmanager) and the Pi's journal collector, on x86 |
| `journal-collector-ntfy-lenovo` (`journal-collector-check.nix`) | lenovo's journal collector config in real Alloy (`scripts/test-journal-filter-runtime.py`): an ntfy publish to each topic its receipt stage keeps (`homelab.journalCollector.alertTopics`: `sam.fleet.pageUrl`'s, `sam.fleet.improvementsUrl`'s, `sam.fleet.coordinatorUrl`'s and cluster-watchdog's) ships as a body-free receipt, one to another topic not at all, and an ntfy line still naming `message_body` is dropped and counted as `ntfy_body_unparsed`; an Alertmanager webhook topic on black-pi it does not keep fails the evaluation |
| `alert-fire-resolve` (VM) | synthetic rules travel Prometheus and black-pi's Alertmanager configuration, its ntfy payload template included, to ntfy with lenovo's settings, read back through its poll API: one page per group with the exact title, tags, priority, click and body, firing then resolved; a page with no runbook or query, an oversized summary cut to 1000 characters, and a summary ending in a colon still arrive; the same colon body without the template's YAML guard is refused; the info twin reaches Alertmanager and no page. About 6 min: the resolved page waits for the 5m group_interval |
| `shipping-*` (`shipping-check.nix`) | the Shipping rules and dashboard |
| `checks.x86_64-linux.caddy-edge` (`scripts/test-caddy-edge.py`, facts from `flake-modules/probe-ported-checks.nix`) | acer's Caddyfile through acer's Caddy; the deployed config run on loopback, where a stray name or Host port adds no series and Authentik sees only the served names |

black-pi is aarch64 and only evaluated on x86 hosts. Its own config checks (promtool, amtool) run when the Pi builds
its toplevel, which is why the checks above seed its modules onto msi.

Backup freshness and validation semantics: [completion metrics](backup-completion-metrics.md)
(#564/#600; source instrumentation and live receipts are separate).

## Alert inventory (26 Nov)

Every alert name with a firing `ALERTS` series in the 7 days to 26 Nov 17:05 UTC (#624), read through black-pi's
Prometheus from an acer slot. Rule files are under `modules/homelab/monitoring/rules/`; times are UTC; "window
start" means firing at 19 Nov 17:05, the start of the window. Routes are from `alertmanager.nix`: "ntfy" is the
default route to lenovo's `homelab-alerts` topic, "ntfy, night mute" the `team="shipping"` route (19:00 to 07:30
UTC), "null" a route that notifies no one. Alertmanager's API, Loki's ruler API and ntfy were not readable from the
slot (403, 403, unreachable), so no ntfy message per alert could be read: "unknown" there means not found, not
missing. The per-alert receipts besides the cited issue comment is `cluster-watchdog`
(lenovo) reading the alert from Alertmanager's active alerts: that proves evaluation into Alertmanager, not a page.
Alertmanager's webhook (ntfy) counters over the same 7 days: 202 notifications sent, 0 failed, the last at 26 Nov
16:49; 4754 suppressed by the night mute and 1929 by inhibition.

| Alert | Sev | Rule | Signal (producer) | Route | Fired in 7 d | Last receipt | Gap / owner |
|---|---|---|---|---|---|---|---|
| HostBehindMain | warning | `shipping.nix` | `shipping_deploy_lag_hours` (`shipping-metrics.nix`), the host named by its `host` label, and that host's `up` joined on `exported_node` (the series' `node` is the collector, lenovo) | ntfy, night mute | 20 Nov 12:08 to 24 Nov 08:37 (lenovo as read, but the alert's `node` is always the collector, lenovo, so which host is unconfirmed); 2 episodes, 69 h | unknown | no receipt found |
| OpenIssuesGrowing | warning | removed (63c239a3) | replaced by OpenIssuesUntouched | ntfy, night mute | 20 Nov 20:10 to 24 Nov 06:09; 4 episodes, 65 h | unknown | rule gone; none |
| NodeOOMKill | warning | `homelab.yaml` | `node_vmstat_oom_kill` (`node-exporter.nix`) | ntfy; inhibited by UnitOOMKilled on its node | window start to now, firing (acer, msi; also lenovo, asus); 31 episodes, 9 h | ntfy 24 Nov 03:28:48 firing, 03:53:48 resolved (acer; #624 comment, 24 Nov), the newest that names it; alert-bridge `published "[WARNING] NodeOOMKill"` 23 Nov 18:27:48 (Loki). Resolved sends 26 Nov 17:53:33 and 17:57:33 (counter 83 to 85) after acer (17:48) and msi (17:52) resolved, no other routed change (inferred) | resolved 26 Nov 17:52, not firing at 18:35; per-alert log gap (below); 31 episodes; whether UnitOOMKilled inhibited any is unknown (Loki ruler API 403) |
| NodeSystemdUnitFailed | warning | `homelab.yaml` | `node_systemd_unit_state{state="failed"}` (`node-exporter.nix`) | ntfy | 22 Nov 23:16 to 26 Nov 13:04 (last msi `store-upload.path`); 6 episodes, 9 h | Alertmanager: reported on #879, 26 Nov 12:50; ntfy unknown | #879 |
| NodeSystemSaturation | warning | `node-exporter.yaml` | `node_load1` over CPU count (`node-exporter.nix`) | ntfy | 23 Nov 12:07 to now, firing (acer); 3 episodes | ntfy unknown: no line names it. Webhook sends 26 Nov 17:29:33 (counter 81 to 82) 46 s after its start at 17:28:47, and 17:44:33 (82 to 83) after it resolved at 17:40, the second with no other routed change (inferred) | resolved 26 Nov 17:40, not firing at 18:35; per-alert log gap (below); no `team` label, so the default route, no night mute |
| NodeFilesystemSpaceFillingUp | warning | `node-exporter.yaml` | `node_filesystem_avail_bytes` (`node-exporter.nix`) | ntfy | 26 Nov 12:05 to 14:32 (asus `/`, `/var/lib/workers`) | unknown | no receipt found |
| NodeCpuThrottlingHigh | warning | `homelab.yaml` | `homelab:node:cpu_core_throttles:rate5m` from `node_cpu_core_throttles_total` (`node-exporter.nix`) | ntfy | 26 Nov 07:47 to 10:36 (acer); 2 episodes | unknown | no receipt found |
| NodeTextFileCollectorScrapeError | warning | `node-exporter.yaml` | `node_textfile_scrape_error` (`node-exporter.nix`) | ntfy | 24 Nov 07:17 to 26 Nov 07:01; 4 episodes | unknown | the series names no file, so which textfile failed is unknown |
| PrometheusRuleFailures | critical | `prometheus.yaml` | `prometheus_rule_evaluation_failures_total` (Prometheus itself) | ntfy | 26 Nov 01:40 to 02:55 | unknown | cause was AlertInvestigationFailed's labelset; no receipt found |
| TargetDown | warning | `general.yaml` | `up` of every job (`prometheus.nix`) less `homelab:node:off_as_planned` | ntfy | window start to 25 Nov 02:02 (`node-exporter`, `nvidia-gpu`); 4 episodes, 87 h | unknown (24 Nov: suppressed by HostExpectedOff) | firing 87 h, mostly inhibited; no receipt found |
| HostExpectedOff | none | `homelab.yaml` | `homelab:node:off_as_planned` (`up` and the power windows, `homelab.nix`) | null, by design | 7 episodes, 103 h | none expected; its inhibitions are the 1929 above (all sources) | none |
| Watchdog | none | `general.yaml` | `vector(1)` | null; lenovo's `cluster-watchdog` reads it | always firing | `cluster-watchdog` ntfy reply `"title":"watchdog OK"`, topic `homelab-watchdog`, 26 Nov 18:40:05 (Loki) | none; firing at 18:35, routed to null by design |
| NodeCPUHighUsage | info | removed (a3d60af0) | | null (info) | 23 Nov 09:43 to 12:32 | none expected | rule gone; none |
| NodeSensorNearCritical | warning | removed (a3d60af0) | | ntfy | 23 Nov 12:07 to 12:33 | unknown | rule gone; none |

Known signal, route and a last receipt of any kind: 7 of 27 (ScheduledGateRed, RetroDueStepFailsRepeat,
ExecPoolSlotMemoryKills, NodeSystemdUnitFailed and Watchdog by a reader of Alertmanager, NodeOOMKill by an ntfy
message, HostExpectedOff by design). A phone receipt per alert: 1 of 27 (NodeOOMKill, 24 Nov). Loki-ruler alerts
(UnitOOMKilled) does not enter `ALERTS`, so whether they fired is unknown.

Queries, each over `$PROMETHEUS_URL` unless named:

- Classes: `count by (alertname, severity) (max_over_time(ALERTS{alertstate="firing"}[7d]))`
- First and last firing: `min by (alertname) (min_over_time(timestamp(ALERTS{alertstate="firing"})[7d:1m]))`, and
  `max` of the same; per series with `max_over_time(timestamp(ALERTS{alertstate="firing",alertname="X"})[7d:5m])`
- Episodes and hours: `query_range` of `count by (alertname) (ALERTS{alertstate="firing"})`, step 300 s, a gap over
  one step starting a new episode (an episode under 5 min can be missed)
- Rule, labels and health: `/api/v1/rules`
- Delivery counters: `sum by (integration) (increase(alertmanager_notifications_total[7d]))`, the same for
  `alertmanager_notifications_failed_total` and `alertmanager_notification_requests_failed_total`,
  `sum by (reason) (increase(alertmanager_notifications_suppressed_total[7d]))`, and the last send
  `max_over_time(timestamp(changes(alertmanager_notifications_total{integration="webhook"}[2m]) > 0)[7d:1m])`
- Receipts in Loki (`$LOKI_ADDR`): `{unit="cluster-watchdog.service"}`;
  `{unit="ntfy-sh.service"}` carries only server stats, no alert name
- Receipts for the six still firing at 17:05, read again 26 Nov 18:35 to 18:45 UTC: `ALERTS{alertstate="firing"}`;
  Alertmanager's `/api/v2/alerts` (readable at 18:35, unlike at 17:05 as the paragraph above says;
  `status.inhibitedBy`, `mutedBy`, `silencedBy`, `startsAt`; its `/api/v2/status`, `/api/v2/silences` and
  `/api/v2/alerts/groups` still 403); the raw
  `alertmanager_notifications_total{integration="webhook"}` samples (30 s scrape) set against each alert's
  `ALERTS` transitions over 26 h at 15 s steps. Webhook failures over 7 d: 0
  (`alertmanager_notifications_failed_total`, `alertmanager_notification_requests_failed_total`). "Inferred" marks
  a send whose time fits that alert's start (group wait 30 s), resolve or group tick (5 min) and no other routed
  alert's: the counter carries no alert name, so it is not a receipt
- Loki: `{unit="alertmanager.service"}` and `{unit=~".*alertmanager.*"}` (no series since black-pi's oldest line,
  23 Nov 19:00), `{unit="alert-bridge.service"}` (its `published "..."` lines, the last 23 Nov 18:52, then removed
  in 0e086e5b), `{job="host-journal"} |= "<alertname>"` for each of the six, and
  `{unit="cluster-watchdog.service"}` for ntfy's JSON reply to each watchdog publish
- Per-alert log gap: since alert-bridge went, nothing logs which alert a notification carried. Alertmanager logs a
  sent notification only at debug level, ntfy-sh only its server stats, and ntfy itself and the Loki ruler API were
  not reachable from the slot (timeout, 403)
