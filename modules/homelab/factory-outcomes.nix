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
  inherit (config.sam.fleet) listeners;
  table = (import ../../flake-modules/hosts.nix).configurations.nixos;
  fleetName = h: table.${h}.hostDir or h;
  probed = (import ../../lib/firewall.nix lib).insideNames config.sam.fleet listeners.prometheus.host;
  deployed = lib.attrNames config.homelab.deployUnits.hosts;
  targets = lib.filterAttrs (_: t: t.probes != [ ]) (
    lib.genAttrs (lib.attrNames table) (h: {
      node = fleetName h;
      probes = lib.attrNames (lib.filterAttrs (_: e: e.host == fleetName h) probed);
      scheduled =
        lib.elem h deployed
        || fleetName h == config.sam.fleet.deployer && config.homelab.deployUnits.deployerCalendar != null;
    })
  );
  probes = pkgs.writeText "factory-outcomes-probes.json" (builtins.toJSON targets);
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
  imports = [
    ./monitoring/node-exporter.nix
    ./factory-pick.nix
  ];

  services.prometheus.exporters.node.extraFlags = [ "--collector.textfile.directory=${dir}" ];

  systemd.services.factory-outcomes = {
    description = "The dark factory's PR, review, merge, deploy and live outcomes from GitHub and the deploy records, for node-exporter";
    restartIfChanged = false;
    wants = [ "network-online.target" ];
    after = [ "network-online.target" ];
    path = [
      pkgs.gh
      pkgs.git
      config.systemd.package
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
        "--await-since"
        "2026-12-25T18:52:31Z"
        "--prometheus"
        listeners.prometheus.url
        "--probes"
        probes
        "--slots"
        config.homelab.factoryPick.slotsFile
        "--loki"
        listeners.loki.url
        "--transitions"
        "${dir}/factory-transitions.prom"
        "--evidence"
        "${dir}/deliveries.json"
        "--sudo-loki"
        listeners.loki.url
      ];
      StateDirectory = "factory-outcomes";
      StateDirectoryMode = "0755";
      TimeoutStartSec = 240;
      MemoryMax = "128M";
      MemorySwapMax = 0;
      Nice = 10;
      CPUWeight = 800;
      IOWeight = 800;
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
