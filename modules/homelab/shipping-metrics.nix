# The shipping collector (scripts/shipping-metrics.py, docs/shipping.md): every 30 min GitHub as the owner's gh login,
# and the platform records in Loki, to a textfile. A failed source keeps its stale timestamp (ShippingCollectorStale);
# no Restart, so an outage never loops. The dashboards check reads the series from `scripts/shipping-metrics.py --list`.
{
  config,
  lib,
  pkgs,
  ...
}:
let
  inherit (config.sam.fleet) deployer hosts loki;
  dir = "/var/lib/shipping-metrics";
  user = config.sam.profile.username;
in
{
  imports = [ ./monitoring/node-exporter.nix ];

  services.prometheus.exporters.node.extraFlags = [ "--collector.textfile.directory=${dir}" ];

  systemd.services.shipping-metrics = {
    description = "Shipping metrics from GitHub and the platform records, for node-exporter";
    wants = [ "network-online.target" ];
    after = [ "network-online.target" ];
    path = [ pkgs.gh ];
    environment.HOME = "/home/${user}";
    serviceConfig = {
      Type = "oneshot";
      # the owner's gh login, no token of its own: without one only public repos count, and PR lead time from opening
      User = user;
      ExecStart = lib.escapeShellArgs [
        (lib.getExe pkgs.python3)
        "-I"
        "${../../scripts/shipping-metrics.py}"
        "--policy"
        "${./monitoring/shipping-policy.json}"
        "--out"
        "${dir}/shipping.prom"
        "--owner"
        config.sam.userConfig.git.userName
        "--deploy-repo"
        "nixos-config"
        "--loki"
        loki.url
        "--hostnames"
        (lib.concatStringsSep "," (lib.attrNames hosts))
      ];
      StateDirectory = "shipping-metrics";
      StateDirectoryMode = "0755";
      # above the script's own 240 s deadline
      TimeoutStartSec = 300;
      # 43 MB peak in a run against the real API; lenovo's sam.memory budget has no room for more
      MemoryMax = "96M";
      Nice = 10;
      ProtectSystem = "strict";
      ProtectHome = "read-only";
      PrivateTmp = true;
      NoNewPrivileges = true;
    };
  };
  systemd.timers.shipping-metrics = {
    wantedBy = [ "timers.target" ];
    timerConfig = {
      OnCalendar = "*:07,37";
      Persistent = true;
    };
  };

  assertions = [
    {
      assertion = config.networking.hostName == deployer;
      message = "modules/homelab/shipping-metrics.nix: modules/homelab/monitoring/rules/shipping.nix pages on the collector of sam.fleet.deployer (${deployer}); import it there alone.";
    }
  ];
}
