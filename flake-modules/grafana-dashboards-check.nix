# black-pi's dashboards, as grafana.nix provisions them, against the names the fleet can export: every metric a
# dashboard queries must come from one of these sources, each read from what its host runs (from none is a finding):
# - node-exporter: the deployed command on node_exporter's own sysfs/procfs fixtures (node.prom); the systemd and
#   timex collectors' names from their source and flags (systemd.prom); the repo's textfile writers (writers.prom),
#   the names the shipping, nav, shunt, herdr, worker *-metrics.py and usage-reset-pages.py scripts and pkgs/factory-outcomes
#   print with --list (shipping.prom, nav.prom, shunt.prom, herdr.prom, claude-plan.prom, worker.prom, factory.prom);
# - the monitoring stack's own /metrics, run here (scripts/monitoring-exposition.sh: Prometheus, Alertmanager, Alloy);
# - name literals and registrations in the source each host runs: Loki, Alloy, Caddy, blackbox and harmonia (`sources` below),
#   llm-gateway, Paddock, Authentik; AdGuard's (dns.prom); the GPU exporter's (the gpu-telemetry-exporter check's output);
# - the records of the rule files Prometheus loads, and alloy-otlp's OTLP allow-list.
# A new series a dashboard reads needs its source here. Each seeded dashboard below must fail
# scripts/check-grafana-dashboards.py with its own reason.
{ config, lib, ... }:
let
  inherit (config.flake.nixosConfigurations)
    acer-swift
    asus-b460m
    black-pi
    lenovo
    msi-ms7758
    ;
  # its output holds what adguard-textfile wrote against a running AdGuard (modules/homelab/adguardhome.nix)
  adguardCheck =
    lib.findFirst (c: c.name == "adguardhome-fleet-names")
      (throw "grafana-dashboards: lenovo has no adguardhome-fleet-names check")
      lenovo.config.system.checks;
  pi = black-pi.config;
  inherit (pi.homelab.grafana) dashboards;
  hosts = lib.attrNames pi.sam.fleet.hosts;
  otlpHosts = map lib.toLower hosts;
  discard = builtins.unsafeDiscardStringContext;
  prom = builtins.fromJSON (discard pi.services.prometheus.configText);
  jobs = map (c: c.job_name) prom.scrape_configs;
  nodesOf =
    job:
    lib.sort lib.lessThan (
      lib.concatMap (c: map (t: t.labels.node) c.static_configs) (
        lib.filter (c: c.job_name == job) prom.scrape_configs
      )
    );
  # every fleet host runs the same exporter flags, so msi's command stands for each
  exporterHosts = lib.filterAttrs (
    _: h: h.config.services.prometheus.exporters.node.enable
  ) config.flake.nixosConfigurations;
  # a textfile directory adds only the metrics of its own files (shipping_*, agent_nav_* and shunt_*
  # come from their collectors' --list below), so
  # those flags are left out of the comparison
  flagsOf =
    c: with c.services.prometheus.exporters.node; [
      (lib.filter (f: !lib.hasPrefix "--collector.textfile.directory=" f) extraFlags)
      enabledCollectors
      disabledCollectors
    ];
  node = msi-ms7758.config.services.prometheus.exporters.node;
  exec = discard msi-ms7758.config.systemd.services.prometheus-node-exporter.serviceConfig.ExecStart;
  acer = acer-swift.config;
  pickStamp = lib.unique (
    lib.concatLists (
      lib.filter lib.isList (
        builtins.split ''"(factory_pick_[a-z_]+)"'' (builtins.readFile ../pkgs/factory-pick/factory_pick.py)
        ++ builtins.split ''"(factory_[a-z_]+_total)"'' (
          builtins.readFile ../pkgs/factory-machine/factory_machine.py
        )
      )
    )
  );
  # the static claude_auto_compact_window_info file modules/homelab/shunt-metrics.nix links in, with acer's guests
  compactionInfo = lib.last (
    lib.splitString " " (
      lib.findFirst (lib.hasInfix "/claude-compaction.prom ")
        (throw "grafana-dashboards: acer links no claude-compaction.prom")
        acer.systemd.tmpfiles.rules
    )
  );
  # the longest prefix first: Alloy's loki.write names sit inside Loki's
  sources = [
    {
      prefix = "loki_write_";
      strip = "";
      job = "alloy-otlp";
      src = acer-swift.pkgs.grafana-alloy.src;
    }
    {
      prefix = "loki_";
      strip = "loki_";
      job = "loki";
      src = msi-ms7758.pkgs.grafana-loki.src;
    }
    {
      prefix = "caddy_http_";
      strip = "caddy_http_";
      job = "caddy";
      src = acer-swift.pkgs.caddy.src;
    }
    {
      prefix = "container_";
      strip = "";
      job = "cadvisor";
      src = msi-ms7758.pkgs.cadvisor.src;
    }
    {
      prefix = "probe_";
      strip = "";
      job = "blackbox";
      src = msi-ms7758.pkgs.prometheus-blackbox-exporter.src;
    }
    {
      prefix = "harmonia_";
      strip = "";
      job = "store-cache";
      src = msi-ms7758.pkgs.harmonia.src;
      globs = [ "*.rs" ];
    }
    {
      prefix = "paddock_";
      strip = "";
      job = "paddock";
      src = asus-b460m.pkgs.paddockRunner.src;
      globs = [ "*.rs" ];
      counters = true;
    }
    {
      prefix = "artex_";
      strip = "";
      job = "artex";
      src = asus-b460m.pkgs.artex.src;
    }
    {
      prefix = "gen_ai_";
      strip = "";
      job = "paddock";
      src = asus-b460m.pkgs.paddockRunner.src;
      globs = [ "*.rs" ];
      counters = true;
    }
  ];
  otlp = lib.elem "--web.enable-otlp-receiver" pi.services.prometheus.extraFlags;
  builtin = [
    "up"
    "ALERTS"
    "ALERTS_FOR_STATE"
    "scrape_duration_seconds"
    "scrape_samples_scraped"
    "scrape_samples_post_metric_relabeling"
    "scrape_series_added"
  ];
  # read at evaluation: interpolating ../modules and ../scripts rebuilt this check for every edit under them
  writers = lib.concatMapStrings (n: "${n} 0\n") (
    lib.unique (
      lib.sort lib.lessThan (
        lib.concatMap
          (
            f:
            lib.concatLists (
              lib.filter lib.isList (builtins.split "printf '(homelab_[a-z_]+)" (builtins.readFile f))
            )
          )
          (
            lib.filter (f: builtins.match ".*\\.(nix|sh|py)" (toString f) != null) (
              lib.filesystem.listFilesRecursive ../modules ++ lib.filesystem.listFilesRecursive ../scripts
            )
          )
      )
    )
  );
  inherit
    (import ../modules/homelab/monitoring/dashboards.nix {
      inherit lib;
      inherit (pi.sam.fleet) hosts;
    })
    render
    ;
  seed =
    expr: ds:
    render "seed.json" {
      uid = "seed";
      title = "seed";
      templating.list = [
        {
          name = "node";
          type = "custom";
          multi = true;
          includeAll = true;
        }
      ];
      panels = [
        {
          id = 1;
          type = "timeseries";
          title = "seed";
          gridPos = {
            h = 8;
            w = 12;
            x = 0;
            y = 0;
          };
          targets = [
            {
              refId = "A";
              inherit expr;
              datasource = {
                type = ds;
                uid = ds;
              };
            }
          ];
        }
      ];
    };
  factoryMap =
    edit:
    let
      d = dashboards."factory-map.json";
    in
    {
      file = "factory-map.json";
      dashboard = d // {
        panels = map (
          p:
          if p.type or null == "canvas" then
            lib.recursiveUpdate p { options.root.elements = edit p.options.root.elements; }
          else
            p
        ) d.panels;
      };
    };
  mapTargets =
    from: to:
    let
      d = dashboards."factory-map.json";
    in
    {
      file = "factory-map.json";
      dashboard = d // {
        panels = map (
          p:
          p
          // lib.optionalAttrs (p ? targets) {
            targets = map (t: t // { expr = lib.replaceStrings [ from ] [ to ] t.expr; }) p.targets;
          }
        ) d.panels;
      };
    };
  mapMayBeEmpty = [
    "factory_host_slot_capacity"
    "factory_host_slot_headroom"
    "factory_host_slots_configured"
    "factory_pin_behind_seconds"
    "factory_pr_awaiting_live_timestamp_seconds"
    "factory_pr_deployed_timestamp_seconds"
    "factory_pr_merged_timestamp_seconds"
    "factory_pr_opened_timestamp_seconds"
    "factory_pr_verified_live_timestamp_seconds"
    "factory_review_first_grade_timestamp_seconds"
    "factory_state_unassigned_items"
    "factory_state_unassigned_oldest_seconds"
  ];
  mapUnwatched =
    d:
    lib.filter
      (
        n:
        !lib.elem n mapMayBeEmpty
        && !lib.hasInfix "absent(${n}{" (builtins.readFile ../modules/homelab/monitoring/rules/factory.yaml)
      )
      (
        lib.unique (
          lib.concatMap (
            p:
            lib.concatMap (
              t: map lib.head (lib.filter lib.isList (builtins.split "(factory_[a-z_]+)" t.expr))
            ) (p.targets or [ ])
          ) d.panels
        )
      );
  seeds = {
    unknown-metric = {
      dashboard = seed "rate(node_no_such_metric_total[5m])" "prometheus";
      reason = "unknown metric node_no_such_metric_total";
    };
    scrape-job-typo = {
      dashboard = seed ''up{job="node_exporter"}'' "prometheus";
      reason = "job 'node_exporter': no scrape job";
    };
    loki-job-typo = {
      dashboard = seed ''{job="journal"}'' "loki";
      reason = "job 'journal': no Loki stream";
    };
    # a rule on a metric nothing exports, as the remote-write alerts were
    rule-unknown-metric = {
      rules.groups = [
        {
          name = "seed";
          rules = [
            {
              alert = "SeedRemoteWriteBehind";
              expr = "prometheus_remote_storage_shards_desired > 0";
            }
          ];
        }
      ];
      reason = "rules rules-rule-unknown-metric SeedRemoteWriteBehind: unknown metric prometheus_remote_storage_shards_desired";
    };
    rule-unknown-job = {
      rules.groups = [
        {
          name = "seed";
          rules = [
            {
              alert = "SeedTargetDown";
              expr = ''up{job="kube-state-metrics"} == 0'';
            }
          ];
        }
      ];
      reason = "rules rules-rule-unknown-job SeedTargetDown: job 'kube-state-metrics': no scrape job";
    };
    # an alert's first diagnostic query on a metric nothing exports
    rule-query-unknown-metric = {
      rules.groups = [
        {
          name = "seed";
          rules = [
            {
              alert = "SeedQuery";
              expr = ''up{job="node-exporter"} == 0'';
              annotations.query = ''node_no_such_metric{node="{{ $labels.node }}"}'';
            }
          ];
        }
      ];
      reason = "rules rules-rule-query-unknown-metric SeedQuery query: unknown metric node_no_such_metric";
    };
    # a quoted UTF-8 name, read in its underscore form
    rule-utf8-unknown-metric = {
      rules.groups = [
        {
          name = "seed";
          rules = [
            {
              alert = "SeedUtf8";
              expr = ''{__name__="http.server.no_such_count",job="alloy-otlp"} > 0'';
            }
          ];
        }
      ];
      reason = "rules rules-rule-utf8-unknown-metric SeedUtf8: unknown metric http_server_no_such_count";
    };
    # a name the running Prometheus does not export
    prometheus-typo = {
      dashboard = seed "prometheus_tsdb_head_seriez" "prometheus";
      reason = "unknown metric prometheus_tsdb_head_seriez:";
    };
    paddock-typo = {
      dashboard = seed ''rate(paddock_prompt_tokenz_total{job="paddock"}[5m])'' "prometheus";
      reason = "unknown metric paddock_prompt_tokenz_total";
    };
    gateway-typo = {
      dashboard = seed "rate(llm_gateway_no_such_total[5m])" "prometheus";
      reason = "unknown metric llm_gateway_no_such_total";
    };
    # the counter is exported as llm_gateway_requests_total
    gateway-suffix = {
      dashboard = seed "rate(llm_gateway_requests[5m])" "prometheus";
      reason = "unknown metric llm_gateway_requests:";
    };
    probe-typo = {
      dashboard = seed ''probe_sucess{job="blackbox"}'' "prometheus";
      reason = "unknown metric probe_sucess:";
    };
    # agent_nav_repo_miss_ratio, from nav.prom
    nav-typo = {
      dashboard = seed "agent_nav_repo_mis_ratio" "prometheus";
      reason = "unknown metric agent_nav_repo_mis_ratio:";
    };
    # claude_auto_compact_window_info, from shunt-metrics.nix's static file
    compaction-info-typo = {
      dashboard = seed "claude_auto_compact_windw_info" "prometheus";
      reason = "unknown metric claude_auto_compact_windw_info:";
    };
    # the pre-595 name: nvidia-smi now heads these fields clocks_event_reasons, and the exporter names from the header
    gpu-throttle-name = {
      dashboard = seed ''nvidia_smi_clocks_throttle_reasons_hw_thermal_slowdown{job="nvidia-gpu"}'' "prometheus";
      reason = "unknown metric nvidia_smi_clocks_throttle_reasons_hw_thermal_slowdown";
    };
    # a real name under another job's selector: the panel would stay empty
    wrong-job = {
      dashboard = seed ''node_load1{job="prometheus"}'' "prometheus";
      reason = "metric node_load1 is not exported by job 'prometheus'";
    };
    caddy-typo = {
      dashboard = seed "rate(caddy_http_requets_total[5m])" "prometheus";
      reason = "unknown metric caddy_http_requets_total";
    };
    loki-word = {
      dashboard = seed "loki_name" "prometheus";
      reason = "unknown metric loki_name:";
    };
    # behind --collector.systemd.enable-task-metrics, which no host sets
    systemd-flag-off = {
      dashboard = seed "node_systemd_unit_tasks_current" "prometheus";
      reason = "unknown metric node_systemd_unit_tasks_current";
    };
    # the logind collector is off on every host, so a panel on it would stay empty
    collector-off = {
      dashboard = seed ''node_logind_sessions{node=~"$node"}'' "prometheus";
      reason = "unknown metric node_logind_sessions";
    };
    unknown-host = {
      dashboard = seed ''up{node="no-such-host"}'' "prometheus";
      reason = "host literal node='no-such-host'";
    };
    single-quoted-host = {
      dashboard = seed "up{node='no-such-host'}" "prometheus";
      reason = "host literal node='no-such-host'";
    };
    # a label the literal check does not know: only the scan for fleet names catches it
    fleet-host-by-hand = {
      dashboard = seed ''up{job="${lib.head hosts}"}'' "prometheus";
      reason = "fleet host ${lib.head hosts} named";
    };
    loki-host-by-hand = {
      dashboard = seed ''{job="host-journal", host="no-such-host"}'' "loki";
      reason = "host literal host='no-such-host'";
    };
    bad-logql = {
      dashboard = seed ''{job="host-journal"} | json | unwrap'' "loki";
      reason = "LogQL: ";
    };
    variable-query = {
      dashboard = lib.recursiveUpdate (seed "up" "prometheus") {
        templating.list = [
          {
            name = "node";
            type = "custom";
            query = "";
          }
          {
            name = "bad";
            type = "query";
            query = "label_values(node_bogus_metric, node)";
          }
        ];
      };
      reason = "unknown metric node_bogus_metric";
    };
    bad-promql = {
      dashboard = seed "sum(rate(up[5m])" "prometheus";
      reason = "promtool:";
    };
    undefined-variable = {
      dashboard = seed ''up{node=~"$nosuch"}'' "prometheus";
      reason = "undefined variable $nosuch";
    };
    otlp-host-case = {
      dashboard = seed ''sum(claude_code_session_count_total{host=~"$node"})'' "prometheus";
      reason = "host=~'$node' matches no host value of the OTLP pipeline for node option 'lenovo-21CB001PMX'";
    };
    deploy-node-name = {
      dashboard = seed ''sum by (node) (count_over_time({job="platform", kind="deploy"} | logfmt | node=~"$node" [5m]))'' "loki";
      reason = "node=~'$node' matches no node value of the deploy records for node option 'lenovo-21CB001PMX'";
    };
    live-result-case = {
      dashboard = seed ''count(factory_pr_live_timestamp_seconds{result="PASS"})'' "prometheus";
      reason = "result='PASS' matches no result value of factory-outcomes' Live markers";
    };
    duplicate-uid = {
      dashboard = seed "up" "prometheus" // {
        inherit (lib.head (lib.attrValues dashboards)) uid;
      };
      reason = "duplicate uid";
    };
    map-metric-not-exported = mapTargets "factory_state_items" "factory_state_item_count" // {
      reason = "unknown metric factory_state_item_count: no exporter, record or scraped service provides it";
    };
    map-record-not-recorded = mapTargets "factory_state_items" "factory:state_items:sum" // {
      reason = "unknown metric factory:state_items:sum: no exporter, record or scraped service provides it";
    };
    map-label-not-exported =
      mapTargets "factory_outcomes_last_run_timestamp_seconds{" "factory_outcomes_last_run_timestamp_seconds{repo=~\"$repo\","
      // {
        reason = "label repo is not on factory_outcomes_last_run_timestamp_seconds in its exporter's fixture runs";
      };
    map-state-missing = factoryMap (lib.filter (e: e.name != "work-item/fix")) // {
      reason = "state work-item/fix of docs/factory-states.md has no node on the map";
    };
    map-node-not-a-state =
      factoryMap (
        es:
        es
        ++ [
          {
            name = "slot/bogus";
            type = "rectangle";
          }
        ]
      )
      // {
        reason = "node slot/bogus is not a state of docs/factory-states.md";
      };
    map-edge-not-a-transition =
      factoryMap (
        map (
          e:
          if e.name == "work-item/ready" then
            e // { connections = e.connections or [ ] ++ [ { targetName = "work-item/completed"; } ]; }
          else
            e
        )
      )
      // {
        reason = "edge work-item/ready -> work-item/completed is not a transition of docs/factory-states.md";
      };
    map-next-not-the-owner =
      factoryMap (
        map (
          e:
          if e.name == "work-item/mergeable next" then
            lib.recursiveUpdate e { config.text.fixed = "Picker merges it"; }
          else
            e
        )
      )
      // {
        reason = "work-item/mergeable names 'Picker' as next to act, docs/factory-states.md says 'coordinator'";
      };
    map-end-state-with-an-action =
      factoryMap (
        es:
        es
        ++ [
          {
            name = "work-item/completed next";
            type = "text";
            config.text.fixed = "Coordinator closes it";
          }
        ]
      )
      // {
        reason = "work-item/completed names 'Coordinator' as next to act, docs/factory-states.md says 'nobody'";
      };
    map-limit-wrong =
      factoryMap (
        map (
          e:
          if e.name == "work-item/ready limit" then
            lib.recursiveUpdate e { config.text.fixed = "20 min"; }
          else
            e
        )
      )
      // {
        reason = "work-item/ready shows limit '20 min', docs/factory-states.md says '15 min'";
      };
  };
  renders =
    v:
    (builtins.tryEval (
      builtins.deepSeq (render "bad.json" {
        templating.list = [
          (
            {
              name = "node";
              type = "custom";
            }
            // v
          )
        ];
      }) true
    )).success;
  # a dashboard listing the node variable's hosts itself, or declaring it without multi or includeAll, fails evaluation
  badNodeEvaluated = lib.any renders [
    {
      multi = true;
      includeAll = true;
      query = "acer-swift";
    }
    { multi = true; }
    { includeAll = true; }
  ];
  nodeVariables = lib.concatMap (d: lib.filter (v: v.name == "node") (d.templating.list or [ ])) (
    lib.attrValues dashboards
  );
  providers = pi.services.grafana.provision.dashboards.settings.providers;
  provider = lib.head providers;
  etcDashboards = lib.filter (lib.hasPrefix "grafana-dashboards/") (lib.attrNames pi.environment.etc);
  promConfig = pi.services.prometheus.configText;
  # the rule files reach the build through configText's context; a derivation there would be an aarch64 build
  alertLimits = import ../modules/homelab/monitoring/rules/limits { inherit lib; };
  captures =
    re: text:
    lib.concatMap (lib.filter (x: x != null)) (lib.filter builtins.isList (builtins.split re text));
  alertNames = lib.unique (
    lib.concatMap (
      f:
      captures ''"alert":"([A-Za-z0-9_]+)"|- alert: ([A-Za-z0-9_]+)'' (
        builtins.readFile (builtins.appendContext f { ${f}.path = true; })
      )
    ) prom.rule_files
  );
  ruleSources =
    dir:
    lib.concatMapStrings (f: builtins.readFile (dir + "/${f}")) (
      lib.attrNames (
        lib.filterAttrs (f: t: t == "regular" && lib.hasSuffix ".yaml" f) (builtins.readDir dir)
      )
    );
  named = captures "@limit[.]([A-Za-z0-9]+[.][A-Za-z0-9]+)@" (
    ruleSources ../modules/homelab/monitoring/rules
    + ruleSources ../modules/homelab/monitoring/rules/upstream
  );
  declared = lib.concatLists (
    lib.mapAttrsToList (
      n: l: map (level: "${n}.${level}") (lib.attrNames (alertLimits.levelsOf l))
    ) alertLimits.limits
  );
  panelsOf = ps: lib.concatMap (p: [ p ] ++ panelsOf (p.panels or [ ])) ps;
  graphed = lib.concatLists (
    lib.mapAttrsToList (
      file: d:
      map
        (
          p:
          p
          // {
            key = "${file}: ${
              if p.title or "" != "" then p.title else p.fieldConfig.defaults.displayName or ""
            }";
          }
        )
        (
          lib.filter (
            p:
            lib.elem (p.type or null) [
              "timeseries"
              "gauge"
              "stat"
              "bargauge"
            ]
          ) (panelsOf (d.panels or [ ]))
        )
    ) dashboards
  );
  queryOf =
    p: " ${lib.replaceStrings [ "\n" ] [ " " ] (toString (map (t: t.expr or "") (p.targets or [ ])))} ";
  uses = m: p: lib.match ".*[^a-zA-Z0-9_:]${m}[^a-zA-Z0-9_:].*" (queryOf p) != null;
  stepValues =
    p:
    lib.filter (v: v != null) (
      map (s: s.value or null) (p.fieldConfig.defaults.thresholds.steps or [ ])
    );
  drawn =
    p:
    p.type != "timeseries"
    || lib.elem (p.fieldConfig.defaults.custom.thresholdsStyle.mode or "off") [
      "line"
      "line+area"
      "dashed"
      "dashed+area"
    ];
  carries =
    l: p:
    drawn p
    && lib.any (
      v:
      lib.elem v (stepValues p)
      || p.fieldConfig.defaults.unit or "" == "percent" && lib.elem (100 - v) (stepValues p)
    ) (lib.attrValues (alertLimits.levelsOf l));
  shown = lib.attrNames (
    lib.filterAttrs (_: l: lib.any (p: uses l.metric p && carries l p) graphed) alertLimits.limits
  );
  unlined = lib.unique (
    lib.concatLists (
      lib.mapAttrsToList (
        n: l: map (p: "${p.key}: ${n}") (lib.filter (p: uses l.metric p && !carries l p) graphed)
      ) alertLimits.limits
    )
  );
  allowRows =
    map
      (r: {
        key = lib.head (lib.splitString " | " r);
        reason = lib.concatStringsSep " | " (lib.tail (lib.splitString " | " r));
      })
      (
        lib.filter (r: r != "") (
          lib.splitString "\n" (builtins.readFile ../modules/homelab/monitoring/rules/limits/allow.txt)
        )
      );
  allowed = map (r: r.key) allowRows;
  owed = lib.subtractLists shown alertNames ++ unlined;
  rows = ns: lib.concatMapStrings (n: "\n  ${n}") ns;
  plainContext = lib.all (c: !(c ? outputs) && !(c.allOutputs or false)) (
    lib.attrValues (builtins.getContext promConfig)
  );
in
{
  perSystem =
    {
      pkgs,
      system,
      self',
      ...
    }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        grafana-workers =
          let
            board = builtins.fromJSON (
              builtins.readFile ../modules/homelab/monitoring/dashboards/dark-factory.json
            );
            query =
              title: refId:
              let
                panel = lib.findFirst (
                  candidate: lib.hasPrefix title (candidate.title or "")
                ) (throw "grafana-workers: no ${title} panel") board.panels;
              in
              lib.replaceStrings [ "$node" ] [ "acer-swift" ]
                (lib.findFirst (
                  target: target.refId == refId
                ) (throw "grafana-workers: no query ${refId} in ${title}") panel.targets).expr;
            tasks = query "Worker slots" "F";
            utilisation = query "Slot utilisation" "A";
            up = node: slot: value: {
              series = ''worker_up{node="${node}",slot="${slot}",job="node-exporter"}'';
              values = "${value}x5";
            };
            task = node: slot: repo: issue: {
              series = ''worker_task_info{node="${node}",slot="${slot}",repo="${repo}",issue="${issue}",job="node-exporter"}'';
              values = "1x5";
            };
            row = slot: repo: issue: {
              labels = ''{node="acer-swift",slot="${slot}",repo="${repo}",issue="${issue}"}'';
              value = 1;
            };
            spec = pkgs.writeText "workers.yaml" (
              builtins.toJSON {
                tests = [
                  {
                    interval = "1m";
                    input_series = [
                      (up "acer-swift" "dev1" "1")
                      (up "acer-swift" "dev2" "1")
                      (up "acer-swift" "pi1" "0")
                      (up "acer-swift" "pi2" "1")
                      (task "acer-swift" "dev1" "nixos-config" "1761")
                      (task "acer-swift" "dev1" "herman" "13")
                      (task "acer-swift" "dev2" "herman" "12")
                      (up "msi-ms7758" "dev1" "1")
                      (task "msi-ms7758" "dev1" "paddock" "7")
                      (task "msi-ms7758" "dev1" "factum" "8")
                    ];
                    promql_expr_test = [
                      {
                        expr = utilisation;
                        eval_time = "2m";
                        exp_samples = [
                          {
                            labels = "{}";
                            value = 0.5;
                          }
                        ];
                      }
                      {
                        expr = tasks;
                        eval_time = "2m";
                        exp_samples = [
                          (row "dev1" "nixos-config" "1761")
                          (row "dev1" "herman" "13")
                          (row "dev2" "herman" "12")
                        ];
                      }
                    ];
                  }
                  {
                    interval = "1m";
                    input_series = [
                      (up "acer-swift" "dev1" "1")
                      (task "acer-swift" "dev1" "nixos-config" "1761")
                      (task "acer-swift" "dev1" "herman" "13")
                    ];
                    promql_expr_test = [
                      {
                        expr = utilisation;
                        eval_time = "2m";
                        exp_samples = [
                          {
                            labels = "{}";
                            value = 1;
                          }
                        ];
                      }
                    ];
                  }
                  {
                    interval = "1m";
                    input_series = [
                      (up "acer-swift" "dev1" "1")
                      (up "acer-swift" "dev2" "0")
                    ];
                    promql_expr_test = [
                      {
                        expr = utilisation;
                        eval_time = "2m";
                        exp_samples = [
                          {
                            labels = "{}";
                            value = 0;
                          }
                        ];
                      }
                    ];
                  }
                ];
              }
            );
          in
          pkgs.runCommand "grafana-workers" { nativeBuildInputs = [ pkgs.prometheus.cli ]; } ''
            promtool test rules ${spec}
            touch $out
          '';
        grafana-dashboards =
          let
            toplevel =
              name:
              pkgs.runCommand name { } ''
                mkdir $out
                echo "# ${name}" > $out/activate
                echo 26.11 > $out/nixos-version
              '';
            fakeSystem = toplevel "nixos-system-fake";
            textfileWriter = lib.getExe (pkgs.callPackage ../pkgs/nixos-textfile/package.nix { });
            otherSystem = toplevel "nixos-system-other";
            otlpExport = "${acer.sam.fleet.listeners.prometheus.url}/api/v1/otlp";
            alertmanagerPort = 19093;
            otlpRefused = pkgs.writeText "otlp.alloy" (
              lib.replaceStrings [ otlpExport ] [ "http://127.0.0.1:${toString alertmanagerPort}/api/v1/otlp" ]
                acer.homelab.alloy.fragments.otlp
            );
            # as deploy-rs's lib.activate.custom wraps a toplevel for its profile
            activatable =
              top:
              pkgs.buildEnv {
                name = "activatable-${top.name}";
                paths = [
                  top
                  (pkgs.writeTextDir "deploy-rs-activate" "")
                ];
              };
          in
          assert lib.assertMsg (nodesOf "node-exporter" == hosts)
            "grafana-dashboards: the node-exporter targets (${toString (nodesOf "node-exporter")}) are not the fleet's hosts (${toString hosts}), which the node variable lists";
          assert lib.assertMsg
            (
              lib.all (n: exporterHosts ? ${n}) [
                "black-pi"
                "msi-ms7758"
              ]
              && lib.all (h: flagsOf h.config == flagsOf msi-ms7758.config) (lib.attrValues exporterHosts)
            )
            "grafana-dashboards: the hosts' node-exporter flags differ, so msi's output does not stand for every host";
          assert lib.assertMsg (lib.hasPrefix "${discard "${pkgs.prometheus-node-exporter}"}/bin/" (
            lib.trim exec
          )) "grafana-dashboards: msi's node-exporter is not this check's prometheus-node-exporter";
          assert lib.assertMsg
            (otlp && lib.all (j: lib.elem j jobs) ([ "llm-gateway" ] ++ map (s: s.job) sources))
            "grafana-dashboards: a metric source names a job black-pi does not scrape, or its OTLP receiver is off";
          assert lib.assertMsg
            (
              discard pi.services.loki.package.src.outPath == discard msi-ms7758.pkgs.grafana-loki.src.outPath
              && lib.hasPrefix (discard "${black-pi.pkgs.prometheus-blackbox-exporter}/bin/") (
                discard pi.systemd.services.prometheus-blackbox-exporter.serviceConfig.ExecStart
              )
              &&
                discard black-pi.pkgs.prometheus-blackbox-exporter.src.outPath
                == discard msi-ms7758.pkgs.prometheus-blackbox-exporter.src.outPath
              && discard pkgs.grafana-loki.src.outPath == discard msi-ms7758.pkgs.grafana-loki.src.outPath
              &&
                discard pi.services.prometheus.package.src.outPath == discard msi-ms7758.pkgs.prometheus.src.outPath
              &&
                discard pi.services.prometheus.alertmanager.package.src.outPath
                == discard msi-ms7758.pkgs.prometheus-alertmanager.src.outPath
              && lib.hasInfix (discard "${acer-swift.pkgs.grafana-alloy}/bin/alloy") (
                discard acer.systemd.services.alloy.serviceConfig.ExecStart
              )
              && lib.hasInfix (discard "${acer-swift.pkgs.caddy}/bin/caddy") (
                discard (toString acer.systemd.services.caddy.serviceConfig.ExecStart)
              )
              && lib.hasInfix (discard "${acer-swift.pkgs.llmGateway}/bin/") (
                discard acer.systemd.services.llm-gateway.serviceConfig.ExecStart
              )
              && lib.hasPrefix (discard "${asus-b460m.pkgs.paddockRunner}/bin/") (
                discard asus-b460m.config.systemd.services.paddock.serviceConfig.ExecStart
              )
              && lib.hasPrefix (discard "${asus-b460m.pkgs.artex}/bin/") (
                discard asus-b460m.config.containers.artex.config.systemd.services.artex.serviceConfig.ExecStart
              )
            )
            "grafana-dashboards: black-pi's Loki (or this check's logcli), Prometheus, Alertmanager or blackbox exporter, acer's alloy-otlp, Caddy, llm-gateway or asus's Paddock or ARTEX is not the source this check reads";
          assert lib.assertMsg (!badNodeEvaluated)
            "grafana-dashboards: a dashboard listing the node variable's hosts by hand, or declaring it without multi or includeAll, evaluated";
          assert lib.assertMsg
            (
              nodeVariables != [ ]
              && lib.all (
                v:
                v.query == lib.concatStringsSep "," hosts
                && map (o: o.value) v.options == hosts
                && v.current.value == [ "$__all" ]
              ) nodeVariables
            )
            "grafana-dashboards: no provisioned dashboard has a node variable, or one's query or options are not the fleet's hosts or its current is not All (${toString hosts})";
          assert lib.assertMsg (lib.all (c: c == "systemd") node.enabledCollectors)
            "grafana-dashboards: a collector beyond the defaults and systemd is on; the fixtures may not run it, so add its names as systemd's are";
          assert lib.assertMsg (lib.hasInfix otlpExport acer.homelab.alloy.fragments.otlp)
            "grafana-dashboards: acer's OTLP fragment no longer exports to ${otlpExport}, so the stack run cannot point it at a refusing peer";
          assert lib.assertMsg
            (lib.hasInfix "^(${lib.concatStringsSep "|" otlpHosts})$" acer.homelab.alloy.fragments.otlp)
            "grafana-dashboards: acer's OTLP pipeline no longer admits exactly the lower-cased fleet hosts as host.name, which the host label values here assume";
          assert lib.assertMsg (mapUnwatched dashboards."factory-map.json" == [ ])
            "grafana-dashboards: the factory map reads ${
              toString (mapUnwatched dashboards."factory-map.json")
            }, which FactoryMapSeriesAbsent does not watch and mapMayBeEmpty does not excuse";
          assert lib.assertMsg (
            mapUnwatched (mapTargets "factory_slots" "factory_repo_paused").dashboard
            == [ "factory_repo_paused" ]
          ) "grafana-dashboards: a map reading a series FactoryMapSeriesAbsent does not watch evaluated";
          assert lib.assertMsg plainContext
            "grafana-dashboards: black-pi's Prometheus configuration names a derivation";
          pkgs.runCommand "grafana-dashboards"
            {
              nativeBuildInputs = [
                pkgs.python3
                pkgs.curl
                pkgs.prometheus-node-exporter
                pkgs.ripgrep
              ];
              inherit promConfig;
              textfileStoreDirs = lib.filter (lib.hasPrefix "--collector.textfile.directory=${builtins.storeDir}/") node.extraFlags;
              amConfig = builtins.toJSON pi.services.prometheus.alertmanager.configuration;
              spec = builtins.toJSON {
                inherit dashboards hosts builtin;
                factory_states = builtins.readFile ../docs/factory-states.md;
                series_labels = "${self'.checks.factory-outcomes}/labels";
                label_values =
                  let
                    otlp = {
                      values = otlpHosts ++ [ "other" ];
                      source = "of the OTLP pipeline";
                    };
                  in
                  [
                    (
                      otlp
                      // {
                        label = "host";
                        prefixes = [
                          "claude_code_"
                          "codex_"
                        ];
                      }
                    )
                    (
                      otlp
                      // {
                        label = "host_name";
                        loki.job = "claude-code";
                      }
                    )
                    (
                      otlp
                      // {
                        label = "host_name";
                        loki.job = "codex";
                      }
                    )
                    {
                      label = "result";
                      prefixes = [ "factory_pr_live_" ];
                      values = [
                        "pass"
                        "fail"
                      ];
                      source = "of factory-outcomes' Live markers";
                      literal = true;
                    }
                    {
                      label = "node";
                      loki = {
                        job = "platform";
                        kind = "deploy";
                      };
                      values = lib.attrNames config.flake.deploy.nodes;
                      source = "of the deploy records";
                    }
                  ];
                sources = lib.imap0 (i: s: {
                  inherit (s) prefix strip job;
                  literals = "literals-${toString i}";
                }) sources;
                otlp_metrics = acer.homelab.alloyOtlp.metrics;
                scrape_jobs = jobs;
                loki_job_sources = [
                  "${../modules/homelab/journal-collector.nix}"
                  "${../modules/homelab/loki.nix}"
                  "${../pkgs/platform-record/platform_record.py}"
                  "${../modules/homelab/monitoring/alloy-otlp.alloy}"
                ];
                # and the Loki ruler's records, which it remote-writes to Prometheus (their LogQL is loki-check's)
                rule_files = prom.rule_files ++ [ "${../modules/homelab/loki-rules/fake/homelab.yaml}" ];
                # black-pi's alert and recording rules, held to the same names and jobs as the panels
                alert_rules = prom.rule_files;
                record_sources = [ "${../pkgs/llm-bench/rules.nix}" ];
              };
              seeds = builtins.toJSON seeds;
              passAsFile = [
                "promConfig"
                "amConfig"
                "spec"
                "seeds"
              ];
            }
            ''
              src=${pkgs.prometheus-node-exporter.src}
              cp -r $src/collector/fixtures fixtures
              chmod -R u+w fixtures
              bash $src/ttar -C fixtures -x -f fixtures/sys.ttar
              bash $src/ttar -C fixtures -x -f fixtures/udev.ttar
              # the fixture predates Linux 3.14, which every host's kernel adds this line from
              echo 'MemAvailable:    1200000 kB' >> fixtures/proc/meminfo
              # the generation file every host writes at activation: deploy-rs's profile holds its activatable buildEnv
              # around the toplevel, so generation 27 must be found through it (the exporter reads this one)
              mkdir -p profiles
              ln -s ${activatable fakeSystem} profiles/system-27-link
              ln -s ${activatable otherSystem} profiles/system-26-link
              ln -s system-27-link profiles/system
              ${textfileWriter} textfile ${fakeSystem} profiles
              # nixos-rebuild's profile holds the toplevel; booted into 3 while the profile is at 4
              mkdir -p rebuild booted
              ln -s ${fakeSystem} rebuild/system-3-link
              ln -s ${otherSystem} rebuild/system-4-link
              ln -s system-4-link rebuild/system
              ${textfileWriter} booted ${fakeSystem} rebuild
              grep -qx 'homelab_nixos_generation 3' booted/nixos.prom || {
                cat booted/nixos.prom
                echo "grafana-dashboards: booted into generation 3, the writer did not say so" >&2
                exit 1
              }
              # systemd needs D-Bus, which the sandbox lacks: its names come from this version's collector source and flags
              python3 -I ${../scripts/node-exporter-collector-names.py} $src systemd ${
                lib.replaceStrings [ "\\\n" "\n" ] [ " " " " ] exec
              } > systemd.prom
              grep -q '^node_systemd_units ' systemd.prom
              grep -q '^node_systemd_service_restart_total ' systemd.prom
              # timex needs adjtimex, which the sandbox may refuse
              python3 -I ${../scripts/node-exporter-collector-names.py} $src timex >> systemd.prom
              # what the repo's own textfile writers print (any `printf 'homelab_...'` under modules/ or scripts/)
              cp ${pkgs.writeText "writers.prom" writers} writers.prom
              # the deployed command line, with only the listener, the textfile directory and the fixture roots swapped
              ${
                lib.replaceStrings
                  [ "${node.listenAddress}:" "/run/node-exporter-textfile" ]
                  [ "127.0.0.1:" "$PWD/textfile" ]
                  (lib.replaceStrings [ "\\\n" "\n" ] [ " " " " ] exec)
              } --path.procfs=fixtures/proc --path.sysfs=fixtures/sys --path.udev.data=fixtures/udev/data > exporter.log 2>&1 &
              exporter=$!
              # bounded, and a clear failure: a slow start under gate load once left a scrape the check read as metrics
              # provided by nothing (scripts/wait-metrics.py)
              python3 -I ${../scripts/wait-metrics.py} node-exporter http://127.0.0.1:${toString node.port}/metrics node.prom \
                exporter.log "$exporter" 120 '^node_cpu_seconds_total{' '^homelab_nixos_generation '
              kill "$exporter"
              grep -qx 'homelab_nixos_generation 27' node.prom || {
                cat textfile/nixos.prom
                echo "grafana-dashboards: the exporter does not report generation 27 through deploy-rs's profile" >&2
                exit 1
              }
              grep -q '^node_cpu_seconds_total{' node.prom || {
                cat exporter.log
                echo "grafana-dashboards: node-exporter gave no CPU metrics on the fixtures" >&2
                exit 1
              }
              ${lib.concatImapStrings (i: s: ''
                  rg --no-filename -o ${
                    lib.concatMapStringsSep " " (g: "-g '${g}'") (
                      s.globs or [
                        "*.go"
                        "!*_test.go"
                        "!vendor/"
                      ]
                    )
                  } '"[a-z][a-z0-9_]*"' ${s.src} \
                    | tr -d '"' | sort -u > literals-${toString (i - 1)}
                ${
                  lib.optionalString (s.counters or false) ''
                    sed 's/$/_total/' literals-${toString (i - 1)} > totals-${toString (i - 1)}
                    cat totals-${toString (i - 1)} >> literals-${toString (i - 1)}
                  ''
                }        '') sources}
              python3 -I ${../scripts/llm-gateway-metric-names.py} ${acer-swift.pkgs.llmGateway.src} > llm-gateway.prom
              # lenovo's shipping textfile (modules/homelab/shipping-metrics.nix): the names its collector emits
              python3 -I ${../scripts/shipping-metrics.py} --list > shipping.prom
              ${
                lib.getExe (pkgs.callPackage ../pkgs/prom-textfile/package.nix { })
              } -I ${../scripts/fork-metrics.py} --list > fork.prom
              # the devTools hosts' navigation textfile (modules/homelab/nav-metrics.nix)
              ${
                lib.getExe (pkgs.callPackage ../pkgs/prom-textfile/package.nix { })
              } -I ${../scripts/nav-metrics.py} --list > nav.prom
              # lenovo's Shunt textfile (modules/homelab/shunt-metrics.nix)
              ${
                lib.getExe (pkgs.callPackage ../pkgs/prom-textfile/package.nix { })
              } -I ${../scripts/shunt-metrics.py} --list > shunt.prom
              ${
                lib.getExe (pkgs.callPackage ../pkgs/prom-textfile/package.nix { })
              } -I ${../scripts/herdr-metrics.py} --list > herdr.prom
              ${
                lib.getExe (pkgs.callPackage ../pkgs/prom-textfile/package.nix { })
              } -I ${../scripts/usage-reset-pages.py} --list > claude-plan.prom
              ${
                lib.getExe (pkgs.callPackage ../pkgs/prom-textfile/package.nix { })
              } -I ${../scripts/worker-metrics.py} --list > worker.prom
              ${lib.getExe (pkgs.callPackage ../pkgs/factory-outcomes/package.nix { })} --list > factory.prom
              # the slot hosts' push filter textfile (pkgs/exec-pool-push-filter)
              ${
                lib.getExe (pkgs.callPackage ../pkgs/exec-pool-push-filter/package.nix { })
              } --list > push-filter.prom
              # Authentik's names from the Python package and the Go server acer runs
              python3 -I ${../scripts/authentik-metric-names.py} ${acer.systemd.services.authentik-worker.environment.PYTHONPATH} \
                ${lib.head (lib.splitString " " acer.systemd.services.authentik.serviceConfig.ExecStart)} > authentik.prom
              checker=${pkgs.python3.withPackages (ps: [ ps.pyyaml ])}/bin/python3
              static=(node-exporter=node.prom node-exporter=systemd.prom node-exporter=writers.prom
                node-exporter=${adguardCheck}/dns.prom node-exporter=shipping.prom node-exporter=fork.prom node-exporter=nav.prom node-exporter=shunt.prom node-exporter=herdr.prom node-exporter=claude-plan.prom node-exporter=worker.prom node-exporter=push-filter.prom node-exporter=factory.prom
                node-exporter=${pkgs.writeText "worker-snapshot-1773.prom" "worker_snapshot_last_timestamp_seconds\n"}
                node-exporter=${pkgs.writeText "factory-pick.prom" (lib.concatLines pickStamp)}
                node-exporter=${compactionInfo}
                llm-gateway=llm-gateway.prom authentik-server=authentik.prom authentik-worker=authentik.prom
                nvidia-gpu=${self'.checks.gpu-telemetry-exporter}/nvidia.prom \
                  node-exporter=${self'.checks.backup-metrics}/backup.prom
                  node-exporter=${self'.checks.journal-metrics}/journal.prom)
              # what the stack run below must export before it is read: the panels' and rules' own names
              "$checker" -I ${../scripts/check-grafana-dashboards.py} --needs "$specPath" prometheus,alertmanager,alloy-otlp \
                "''${static[@]}" > needs.txt
              mkdir stack
              bash ${../scripts/monitoring-exposition.sh} stack ${msi-ms7758.pkgs.prometheus} "$promConfigPath" \
                ${
                  lib.escapeShellArg (
                    toString (
                      pi.services.prometheus.extraFlags
                      ++ [ "--storage.tsdb.retention.time=${pi.services.prometheus.retentionTime}" ]
                    )
                  )
                } ${msi-ms7758.pkgs.prometheus-alertmanager} "$amConfigPath" \
                ${lib.escapeShellArg (toString pi.services.prometheus.alertmanager.extraFlags)} \
                ${lib.getExe acer.services.alloy.package} ${lib.escapeShellArg (toString acer.homelab.alloy.runFlags)} \
                ${otlpRefused} ${toString acer.sam.fleet.otlpPort} needs.txt ${toString alertmanagerPort}
              check() {
                "$checker" -I ${../scripts/check-grafana-dashboards.py} "$1" ${pkgs.prometheus.cli}/bin/promtool \
                  ${pkgs.grafana-loki}/bin/logcli "''${static[@]}" prometheus=stack/prometheus.prom \
                  alertmanager=stack/alertmanager.prom alloy-otlp=stack/alloy.prom
              }
              check "$specPath"
              python3 -I ${../scripts/seed-grafana-dashboards.py} "$specPath" "$seedsPath"
              for s in seed-*.json; do
                reason=$(cat "''${s%.json}.reason")
                if check "$s" > "$s.out"; then
                  echo "grafana-dashboards: $s passed" >&2
                  exit 1
                fi
                grep -qF -- "$reason" "$s.out" || {
                  cat "$s.out"
                  echo "grafana-dashboards: $s failed, but not for: $reason" >&2
                  exit 1
                }
                echo "$s fails: $reason"
              done
              touch $out
            '';
        # a dashboard file dropped from the repo leaves /etc/grafana-dashboards at the next switch, and Grafana, as
        # black-pi configures its provider, deletes the dashboard; the seeded disableDeletion = true must keep it
        grafana-alert-limits =
          assert lib.assertMsg (lib.sort lib.lessThan (lib.unique named) == lib.sort lib.lessThan declared)
            "grafana-alert-limits: modules/homelab/monitoring/rules/limits/default.nix declares ${toString (lib.subtractLists named declared)} that no rule file names as @limit.<name>.<level>@";
          assert lib.assertMsg (lib.subtractLists alertNames (lib.attrNames alertLimits.limits) == [ ])
            "grafana-alert-limits: modules/homelab/monitoring/rules/limits/default.nix holds limits of no loaded alert: ${toString (lib.subtractLists alertNames (lib.attrNames alertLimits.limits))}";
          assert lib.assertMsg (lib.subtractLists allowed owed == [ ])
            "grafana-alert-limits: an alert with no panel showing its limit, or a panel graphing a limited series without its limit (attach it with alertLimits, or add a row with its reason to modules/homelab/monitoring/rules/limits/allow.txt):${rows (lib.subtractLists allowed owed)}";
          assert lib.assertMsg
            (lib.subtractLists owed allowed == [ ] && lib.length allowed == lib.length (lib.unique allowed))
            "grafana-alert-limits: modules/homelab/monitoring/rules/limits/allow.txt must list exactly what is still owed; delete these rows:${rows (lib.subtractLists owed allowed)}";
          assert lib.assertMsg (lib.all (
            r: r.reason != ""
          ) allowRows) "grafana-alert-limits: every row of rules/limits/allow.txt needs ' | <reason>'";
          pkgs.runCommand "grafana-alert-limits" { } "touch $out";
        grafana-dashboard-removal =
          assert lib.assertMsg
            (
              lib.length providers == 1
              && provider.options.path == "/etc/grafana-dashboards"
              && etcDashboards == map (f: "grafana-dashboards/${f}") (lib.attrNames dashboards)
            )
            "grafana-dashboard-removal: black-pi's provider does not read exactly its dashboards from /etc/grafana-dashboards";
          assert lib.assertMsg (pi.services.grafana.package.version == pkgs.grafana.version)
            "grafana-dashboard-removal: black-pi runs Grafana ${pi.services.grafana.package.version}, this check ${pkgs.grafana.version}";
          pkgs.runCommand "grafana-dashboard-removal"
            {
              nativeBuildInputs = [
                pkgs.python3
                pkgs.curl
              ];
              deployed = builtins.toJSON provider;
              seeded = builtins.toJSON (provider // { disableDeletion = true; });
              passAsFile = [
                "deployed"
                "seeded"
              ];
            }
            ''
              bash ${../scripts/test-grafana-dashboard-removal.sh} ${pkgs.grafana} "$deployedPath" gone
              bash ${../scripts/test-grafana-dashboard-removal.sh} ${pkgs.grafana} "$seededPath" kept
              touch $out
            '';
      };
    };
}
