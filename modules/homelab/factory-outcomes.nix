{
  config,
  lib,
  pkgs,
  ...
}:
let
  dir = "/var/lib/factory-outcomes";
  user = config.sam.profile.username;
  exporter = pkgs.callPackage ../../pkgs/factory-outcomes/package.nix { };
  repos = [
    "nixos-config"
    "skills"
    "devenv-platform"
    "herman"
    "paddock"
    "pi-harness"
  ];
in
{
  imports = [ ./monitoring/node-exporter.nix ];

  services.prometheus.exporters.node.extraFlags = [ "--collector.textfile.directory=${dir}" ];

  systemd.services.factory-outcomes = {
    description = "The dark factory's PR, review, merge, deploy and live outcomes from GitHub and the deploy records, for node-exporter";
    wants = [ "network-online.target" ];
    after = [ "network-online.target" ];
    path = [
      pkgs.gh
      pkgs.git
    ];
    environment = {
      HOME = "/home/${user}";
      GH_NO_UPDATE_NOTIFIER = "1";
      GH_PROMPT_DISABLED = "1";
    };
    serviceConfig = {
      Type = "oneshot";
      User = user;
      ExecStart = lib.escapeShellArgs [
        (lib.getExe exporter)
        "--out"
        "${dir}/factory.prom"
        "--state"
        dir
        "--deploy-dir"
        "/var/lib/deploy"
        "--clone"
        "${dir}/nixos-config.git"
        "--owner"
        config.sam.userConfig.git.userName
        "--repos"
        (lib.concatStringsSep "," repos)
        "--deploy-repo"
        "nixos-config"
        "--live-since"
        "2026-12-21T16:06:46Z"
        "--loki"
        config.sam.fleet.listeners.loki.url
      ];
      StateDirectory = "factory-outcomes";
      StateDirectoryMode = "0755";
      TimeoutStartSec = 240;
      MemoryMax = "128M";
      MemorySwapMax = 0;
      Nice = 10;
      ProtectSystem = "strict";
      ProtectHome = "read-only";
      PrivateTmp = true;
      NoNewPrivileges = true;
      RestrictAddressFamilies = [
        "AF_INET"
        "AF_INET6"
        "AF_UNIX"
      ];
    };
  };
  systemd.timers.factory-outcomes = {
    wantedBy = [ "timers.target" ];
    timerConfig = {
      OnBootSec = "3min";
      OnUnitActiveSec = "5min";
      RandomizedDelaySec = "20s";
    };
  };

  assertions = [
    {
      assertion = config.networking.hostName == config.sam.fleet.deployer;
      message = "modules/homelab/factory-outcomes.nix reads the deploy records of sam.fleet.deployer (${config.sam.fleet.deployer}) and the owner's gh login there; import it there alone.";
    }
  ];
}
