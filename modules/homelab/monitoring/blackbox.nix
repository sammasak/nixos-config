{
  config,
  lib,
  pkgs,
  ...
}:
let
  inherit (config.sam.fleet) listeners;
  inherit (import ../../../lib/firewall.nix lib) insideNames;
  blackbox = config.services.prometheus.exporters.blackbox;
  me = config.networking.hostName;
  siteUrl = name: "https://${name}.${config.sam.fleet.domain}";
  probeExceptions = {
    chat.path = "/health";
    ntfy.path = "/v1/health";
    llm-gateway = {
      path = "/v1/models";
      module = "https_2xx_401";
    };
    artex.module = "https_302_auth";
    grafana.module = "https_302_auth";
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
      ++ [
        {
          module = "https_302_auth";
          target = "https://${config.sam.fleet.domain}";
        }
      ]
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

    homelab.monitoring.server.scrapeConfigs = lib.mkAfter [
      {
        job_name = "blackbox-exporter";
        static_configs = [ { targets = [ "${blackbox.listenAddress}:${toString blackbox.port}" ]; } ];
      }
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
        }) (insideNames config.sam.fleet me)
      ))
    ];

    assertions = [
      {
        assertion = lib.subtractLists config.sam.fleet.sites (lib.attrNames probeExceptions) == [ ];
        message = "modules/homelab/monitoring/blackbox.nix: probeExceptions names ${toString (lib.subtractLists config.sam.fleet.sites (lib.attrNames probeExceptions))}, which sam.fleet.sites does not list.";
      }
    ];
  };
}
