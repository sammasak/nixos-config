{
  config,
  lib,
  pkgs,
  ...
}:
let
  inherit (config.sam.fleet) deployer;
  dir = "/var/lib/fork-metrics";
  user = config.sam.profile.username;
  callTimeout = 20;
  runForks = lib.mapAttrs (_: f: { inherit (f) parent patchBranch; }) (
    lib.filterAttrs (_: f: f.run) (import ../../lib/forks.nix).forks
  );
  forksFile = pkgs.writeText "forks.json" (builtins.toJSON runForks);
in
{
  imports = [ ./monitoring/node-exporter.nix ];

  services.prometheus.exporters.node.extraFlags = [ "--collector.textfile.directory=${dir}" ];

  systemd = {
    services.fork-metrics = {
      description = "Fork drift against each parent's default branch, for node-exporter";
      wants = [ "network-online.target" ];
      after = [ "network-online.target" ];
      path = [ pkgs.gh ];
      environment.HOME = "/home/${user}";
      serviceConfig = {
        Type = "oneshot";
        User = user;
        ExecStart = lib.escapeShellArgs [
          (lib.getExe (pkgs.callPackage ../../pkgs/prom-textfile/package.nix { }))
          "-I"
          "${../../scripts/fork-metrics.py}"
          "--forks"
          "${forksFile}"
          "--owner"
          config.sam.userConfig.git.userName
          "--out"
          "${dir}/fork.prom"
          "--timeout"
          (toString callTimeout)
        ];
        StateDirectory = "fork-metrics";
        StateDirectoryMode = "0755";
        TimeoutStartSec = 60 + 2 * callTimeout * lib.length (lib.attrNames runForks) + 60;
        MemoryMax = "48M";
        Nice = 10;
        ProtectSystem = "strict";
        ProtectHome = "read-only";
        PrivateTmp = true;
        NoNewPrivileges = true;
      };
    };
    services.fork-metrics-refresh = {
      description = "Collect fork drift at boot and whenever the fork list changes, so a newly listed fork has its series";
      wantedBy = [ "multi-user.target" ];
      restartTriggers = [ forksFile ];
      serviceConfig = {
        Type = "oneshot";
        RemainAfterExit = true;
        ExecStart = "${lib.getExe' config.systemd.package "systemctl"} start --no-block fork-metrics.service";
      };
    };
    timers.fork-metrics = {
      wantedBy = [ "timers.target" ];
      timerConfig = {
        OnCalendar = "*:23";
        Persistent = true;
      };
    };
  };

  assertions = [
    {
      assertion = config.networking.hostName == deployer;
      message = "modules/homelab/fork-metrics.nix: modules/homelab/monitoring/rules/forks.yaml alerts on the collector of sam.fleet.deployer (${deployer}); import it there alone.";
    }
  ];
}
