{
  config,
  factsCheck,
  lib,
  pkgs,
  ...
}:
let
  inherit (config.sam.fleet) hosts listeners;
  cfg = config.services.prometheus;
  me = config.networking.hostName;
  address = hosts.${me}.address;
  at = port: "${address}:${toString port}";
  hostPort = e: "${hosts.${e.host}.address}:${toString e.port}";
  static = job: targets: {
    job_name = job;
    static_configs = [ { inherit targets; } ];
  };
  probeBudget = 120;
  scorecard = ../../../pkgs/llm-bench/scorecard;
  llmBench = builtins.toFile "llm-bench.yaml" (
    builtins.toJSON (
      import ../../../pkgs/llm-bench/rules.nix {
        inherit lib;
        hosts = lib.attrNames hosts;
        results = lib.optionalAttrs (builtins.pathExists scorecard) (
          (import ./lib.nix { inherit lib; }).jsonFiles scorecard
        );
      }
    )
  );
  shipping = builtins.toFile "shipping.yaml" (
    builtins.toJSON (
      import ./rules/shipping.nix {
        inherit lib;
        policy = lib.importJSON ./shipping-policy.json;
      }
    )
  );
  hostTargets =
    job: hs:
    lib.mapAttrsToList (name: h: {
      targets = [ (hostPort listeners."${job}-${name}") ];
      labels = {
        instance = name;
        node = name;
      }
      // lib.optionalAttrs h.sleeps { sleeps = "true"; };
    }) (lib.filterAttrs (name: _: listeners ? "${job}-${name}") hs);
  clean =
    v:
    if builtins.isAttrs v then
      lib.mapAttrs (_: clean) (lib.filterAttrs (_: x: x != null) v)
    else if builtins.isList v then
      map clean v
    else
      v;
  plainYaml =
    dir:
    let
      files = builtins.readDir dir;
    in
    lib.mapAttrsToList (f: _: (import ./rules/limits { inherit lib; }).file (dir + "/${f}")) (
      lib.filterAttrs (
        f: type:
        type == "regular" && lib.hasSuffix ".yaml" f && !(files ? "${lib.removeSuffix ".yaml" f}.nix")
      ) files
    );
  storeCacheHosts = lib.filterAttrs (
    n: _: listeners ? "store-cache-${n}" && lib.elem me listeners."store-cache-${n}".from
  ) hosts;
in
{
  imports = [
    ./server.nix
    ./blackbox.nix
  ];

  config = lib.mkIf config.homelab.monitoring.server.enable {
    sam.checks.store-cache-scrape =
      factsCheck pkgs "store-cache-scrape" ../../core/test-store-cache.py
        {
          scrape = {
            jobs = map (j: {
              inherit (j) job_name;
              targets = lib.concatMap (c: c.targets) j.static_configs;
            }) (lib.filter (j: j.job_name == "store-cache") config.homelab.monitoring.server.scrapeConfigs);
            expected = lib.mapAttrsToList (n: _: hostPort listeners."store-cache-${n}") storeCacheHosts;
          };
        };

    services.prometheus = {
      enable = true;
      listenAddress = address;
      inherit (listeners.prometheus) port;
      retentionTime = "15d";
      extraFlags = [
        "--storage.tsdb.retention.size=1500MB"
        "--web.enable-otlp-receiver"
        "--web.enable-remote-write-receiver"
      ];
      configText = builtins.toJSON {
        global = {
          scrape_interval = "30s";
          evaluation_interval = "30s";
          external_labels.prometheus = me;
        };
        otlp.translation_strategy = "UnderscoreEscapingWithSuffixes";
        storage.tsdb.out_of_order_time_window = "1m";
        rule_files = map (f: "${f}") (
          plainYaml ./rules/upstream
          ++ plainYaml ./rules
          ++ [
            (import ./rules/homelab.nix { inherit lib hosts; }).file
            (import ./rules/factory.nix { inherit lib; }).file
            (import ./rules/paddock.nix {
              inherit lib;
              inherit (config.sam) fleet;
            }).file
            llmBench
            shipping
          ]
        );
        alerting.alertmanagers = [
          { static_configs = [ { targets = [ (at cfg.alertmanager.port) ]; } ]; }
        ];
        scrape_configs = map clean config.homelab.monitoring.server.scrapeConfigs;
      };
    };

    homelab.monitoring.server.scrapeConfigs = [
      {
        job_name = "node-exporter";
        scrape_timeout = "30s";
        metric_relabel_configs = [
          {
            source_labels = [
              "__name__"
              "state"
            ];
            regex = "node_systemd_unit_state;(active|deactivating|inactive)";
            action = "drop";
          }
        ];
        static_configs = hostTargets "node-exporter" hosts;
      }
      {
        job_name = "nvidia-gpu";
        scrape_interval = "10s";
        scrape_timeout = "8s";
        static_configs = hostTargets "nvidia-gpu" hosts;
      }
      {
        job_name = "cadvisor";
        metric_relabel_configs = [
          {
            source_labels = [ "__name__" ];
            regex = "container_(memory_working_set_bytes|memory_max_usage_bytes|memory_swap|spec_memory_limit_bytes|cpu_usage_seconds_total|fs_reads_bytes_total|fs_writes_bytes_total|oom_events_total|pressure_(cpu|memory|io)_(waiting|stalled)_seconds_total)";
            action = "keep";
          }
          {
            source_labels = [ "id" ];
            regex = "/environments\\.slice(/environments-agents\\.slice)?|/environments\\.slice/(environments-agents\\.slice/)?container@[^/]+\\.service";
            action = "keep";
          }
          {
            source_labels = [ "id" ];
            regex = "/environments\\.slice";
            target_label = "cgroup";
            replacement = "slots";
          }
          {
            source_labels = [ "id" ];
            regex = "/environments\\.slice/environments-agents\\.slice";
            target_label = "cgroup";
            replacement = "agent-slots";
          }
          {
            source_labels = [ "id" ];
            regex = ".*/container@([^/]+)\\.service";
            target_label = "slot";
          }
          {
            source_labels = [ "slot" ];
            regex = ".+";
            target_label = "cgroup";
            replacement = "slot";
          }
        ];
        static_configs = hostTargets "cadvisor" hosts;
      }
      {
        job_name = "store-cache";
        static_configs = hostTargets "store-cache" storeCacheHosts;
      }
      (static "prometheus" [ (at cfg.port) ])
      (static "alertmanager" [ (at cfg.alertmanager.port) ])
      (static "grafana" [ (at config.services.grafana.settings.server.http_port) ])
      (static "loki" [ (hostPort listeners.loki) ])
      (static "llm-gateway" [ (hostPort listeners.gateway-admin) ])
      {
        job_name = "paddock";
        static_configs = [
          {
            targets = [ (hostPort listeners.paddock-asus) ];
            labels = {
              instance = listeners.paddock-asus.host;
              node = listeners.paddock-asus.host;
              sleeps = "true";
            };
          }
        ];
      }
      {
        job_name = "artex";
        static_configs = [
          {
            targets = [ (hostPort listeners.artex-metrics) ];
            labels = {
              instance = listeners.artex-metrics.host;
              node = listeners.artex-metrics.host;
            }
            // lib.optionalAttrs hosts.${listeners.artex-metrics.host}.sleeps { sleeps = "true"; };
          }
        ];
      }
      (static "alloy-otlp" [ (hostPort listeners.alloy-http) ])
      (static "caddy" [ (hostPort listeners.edge-metrics) ])
    ]
    ++
      map
        (part: {
          job_name = "authentik-${part}";
          metrics_path = "/authentik/${part}/metrics";
          static_configs = [
            { targets = [ (hostPort listeners.edge-metrics) ]; }
          ];
          sample_limit = 20000;
          metric_relabel_configs = [
            {
              source_labels = [ "__name__" ];
              regex = "authentik_outpost_.*";
              action = "drop";
            }
          ];
        })
        [
          "server"
          "worker"
        ];

    systemd.services.prometheus = {
      wants = [ "network-online.target" ];
      after = [ "network-online.target" ];
      environment.GOMEMLIMIT = "400MiB";
      serviceConfig = {
        ExecStartPost = "${pkgs.curl}/bin/curl -fsS -o /dev/null --max-time 2 --retry 60 --retry-delay 2 --retry-all-errors --retry-max-time ${toString probeBudget} http://${at cfg.port}/-/ready";
        TimeoutStartSec = probeBudget + 30;
        RestartSec = 10;
        MemoryMax = "512M";
        MemorySwapMax = 0;
      };
    };

    assertions = [
      {
        assertion =
          let
            c = builtins.fromJSON (builtins.unsafeDiscardStringContext config.services.prometheus.configText);
          in
          !(c ? remote_write)
          && lib.all (k: !(c.global ? ${k})) [
            "target_limit"
            "label_limit"
            "label_name_length_limit"
            "label_value_length_limit"
            "body_size_limit"
          ];
        message = "modules/homelab/monitoring/prometheus.nix: rules/upstream/prometheus.yaml leaves out the remote-write and the global target, label and body-size limit alerts; with remote_write or such a limit, add them back.";
      }
      {
        assertion =
          cfg.scrapeConfigs == [ ] && cfg.ruleFiles == [ ] && cfg.rules == [ ] && cfg.alertmanagers == [ ];
        message = "modules/homelab/monitoring/prometheus.nix: configText is set, so services.prometheus.scrapeConfigs, ruleFiles, rules and alertmanagers are never read; add to the configText attrset instead.";
      }
    ];
  };
}
