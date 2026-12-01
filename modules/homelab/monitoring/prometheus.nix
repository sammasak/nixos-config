{
  config,
  lib,
  pkgs,
  ...
}:
let
  inherit (config.sam.fleet) hosts listeners;
  cfg = config.services.prometheus;
  siteUrl = name: "https://${name}.${config.sam.fleet.domain}";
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
        results = (import ./lib.nix { inherit lib; }).jsonFiles scorecard;
      }
    )
  );
  shipping = builtins.toFile "shipping.yaml" (
    builtins.toJSON (
      import ./rules/shipping.nix {
        inherit lib;
        policy = lib.importJSON ./shipping-policy.json;
        collectorNode = config.sam.fleet.deployer;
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
  plainYaml =
    dir:
    let
      files = builtins.readDir dir;
    in
    lib.mapAttrsToList (f: _: dir + "/${f}") (
      lib.filterAttrs (
        f: type:
        type == "regular" && lib.hasSuffix ".yaml" f && !(files ? "${lib.removeSuffix ".yaml" f}.nix")
      ) files
    );
  blackbox = cfg.exporters.blackbox;
  probeExceptions = {
    ntfy.path = "/v1/health";
    llm-gateway = {
      path = "/v1/models";
      module = "https_2xx_401";
    };
    chat.module = "https_302_auth";
    otlp = {
      path = "/v1/logs";
      module = "https_401_405";
    };
  };
  probes = lib.mapAttrs (_: map (p: p.target)) (
    lib.groupBy (p: p.module) (
      map (
        s:
        let
          e = probeExceptions.${s} or { };
        in
        {
          module = e.module or "https_2xx";
          target = siteUrl s + e.path or "";
        }
      ) config.sam.fleet.sites
    )
  );
  probeJob = job_name: static_configs: {
    inherit job_name static_configs;
    metrics_path = "/probe";
    relabel_configs = [
      {
        source_labels = [ "__address__" ];
        target_label = "__param_target";
      }
      {
        source_labels = [ "__param_target" ];
        target_label = "instance";
      }
      {
        target_label = "__address__";
        replacement = "${blackbox.listenAddress}:${toString blackbox.port}";
      }
    ];
  };
  insideNames = lib.filterAttrs (
    _: e:
    e.proto == "tcp"
    && !hosts.${e.host}.sleeps
    && (
      e.host == me
      || lib.elem me e.from
      || lib.any (
        p:
        lib.elem p.host [
          null
          e.host
        ]
        && p.port == e.port
        && p.proto == e.proto
        && p.interface == null
      ) config.sam.fleet.public
    )
  ) (listeners // { inherit (config.sam.fleet) ntfy; });
  https = codes: {
    prober = "http";
    timeout = "10s";
    http = {
      valid_status_codes = codes;
      fail_if_not_ssl = true;
      preferred_ip_protocol = "ip4";
    };
  };
in
{
  imports = [ ./server.nix ];

  config = lib.mkIf config.homelab.monitoring.server.enable {
    services.prometheus.exporters.blackbox = {
      enable = true;
      listenAddress = "127.0.0.1";
      extraFlags = [
        "--log.level=warn"
        "--log.prober=warn"
      ];
      configFile = pkgs.writeText "blackbox.yml" (
        builtins.toJSON {
          modules = {
            https_2xx = https [ ];
            https_2xx_401 = https [
              200
              401
            ];
            https_302_auth = lib.recursiveUpdate (https [ 302 ]) {
              http = {
                follow_redirects = false;
                fail_if_header_not_matches = [
                  {
                    header = "Location";
                    regexp = "^${lib.escapeRegex (siteUrl "auth")}/";
                  }
                ];
              };
            };
            dns_inside_nxdomain = {
              prober = "dns";
              timeout = "5s";
              dns = {
                query_name = listeners.prometheus.dnsName;
                query_type = "A";
                transport_protocol = "udp";
                preferred_ip_protocol = "ip4";
                valid_rcodes = [ "NXDOMAIN" ];
              };
            };
            tcp_inside = {
              prober = "tcp";
              timeout = "5s";
              tcp.preferred_ip_protocol = "ip4";
            };
            https_401_405 = https [
              401
              405
            ];
          };
        }
      );
    };
    systemd.services.prometheus-blackbox-exporter.serviceConfig.MemoryMax = "64M";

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
            llmBench
            shipping
          ]
        );
        alerting.alertmanagers = [
          { static_configs = [ { targets = [ (at cfg.alertmanager.port) ]; } ]; }
        ];
        scrape_configs = [
          {
            job_name = "node-exporter";
            scrape_timeout = "30s";
            metric_relabel_configs = [
              {
                source_labels = [
                  "__name__"
                  "state"
                ];
                regex = "node_systemd_unit_state;(active|activating|deactivating|inactive)";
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
          (static "prometheus" [ (at cfg.port) ])
          (static "alertmanager" [ (at cfg.alertmanager.port) ])
          (static "grafana" [ (at config.services.grafana.settings.server.http_port) ])
          (static "loki" [ (hostPort listeners.loki) ])
          (static "llm-gateway" [ (hostPort listeners.gateway-admin) ])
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
            ]
        ++ [
          (static "blackbox-exporter" [ "${blackbox.listenAddress}:${toString blackbox.port}" ])
          (probeJob "blackbox" (
            lib.mapAttrsToList (module: targets: {
              inherit targets;
              labels.__param_module = module;
            }) probes
          ))
          (probeJob "inside-names-public" [
            {
              targets = [ "1.1.1.1:53" ];
              labels.__param_module = "dns_inside_nxdomain";
            }
          ])
          (probeJob "inside-names" (
            lib.mapAttrsToList (name: e: {
              targets = [ "${e.dnsName}:${toString e.port}" ];
              labels = {
                inherit name;
                __param_module = "tcp_inside";
              };
            }) insideNames
          ))
        ];
      };
    };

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
        assertion = lib.subtractLists config.sam.fleet.sites (lib.attrNames probeExceptions) == [ ];
        message = "modules/homelab/monitoring/prometheus.nix: probeExceptions names ${toString (lib.subtractLists config.sam.fleet.sites (lib.attrNames probeExceptions))}, which sam.fleet.sites does not list.";
      }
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
          ]
          && lib.all (
            s:
            lib.attrNames (
              removeAttrs s [
                "job_name"
                "scrape_interval"
                "scrape_timeout"
                "metrics_path"
                "static_configs"
                "relabel_configs"
                "metric_relabel_configs"
                "sample_limit"
              ]
            ) == [ ]
          ) c.scrape_configs;
        message = "modules/homelab/monitoring/prometheus.nix: rules/upstream/prometheus.yaml leaves out the remote-write, service-discovery and target, label and body-size limit alerts; with remote_write, a discovered target or such a limit, add them back.";
      }
      {
        assertion =
          cfg.scrapeConfigs == [ ] && cfg.ruleFiles == [ ] && cfg.rules == [ ] && cfg.alertmanagers == [ ];
        message = "modules/homelab/monitoring/prometheus.nix: configText is set, so services.prometheus.scrapeConfigs, ruleFiles, rules and alertmanagers are never read; add to the configText attrset instead.";
      }
    ];
  };
}
