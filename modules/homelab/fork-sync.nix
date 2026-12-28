{
  config,
  lib,
  pkgs,
  ...
}:
let
  inherit (config.sam.fleet) deployer;
  user = config.sam.profile.username;
  synced = lib.mapAttrs (_: f: { inherit (f) parent patchBranch; }) (
    lib.filterAttrs (_: f: f.run && f.sync or false) (import ../../lib/forks.nix).forks
  );
in
{
  systemd.services.fork-sync = {
    description = "Open a PR merging each synced fork's newest upstream release into its patch branch";
    wants = [ "network-online.target" ];
    after = [ "network-online.target" ];
    path = [ pkgs.gh ];
    environment.HOME = "/home/${user}";
    serviceConfig = {
      Type = "oneshot";
      User = user;
      ExecStart = lib.escapeShellArgs [
        (lib.getExe pkgs.python3)
        "-I"
        "${../../scripts/fork-sync.py}"
        "--forks"
        "${pkgs.writeText "forks-sync.json" (builtins.toJSON synced)}"
        "--owner"
        config.sam.userConfig.git.userName
      ];
      TimeoutStartSec = 300;
      MemoryMax = "48M";
      Nice = 10;
      ProtectSystem = "strict";
      ProtectHome = "read-only";
      PrivateTmp = true;
      NoNewPrivileges = true;
    };
  };
  systemd.timers.fork-sync = {
    wantedBy = [ "timers.target" ];
    timerConfig = {
      OnCalendar = "*-*-* 07:41";
      Persistent = true;
    };
  };

  assertions = [
    {
      assertion = config.networking.hostName == deployer;
      message = "modules/homelab/fork-sync.nix runs with the deployer's gh login; import it on sam.fleet.deployer (${deployer}) alone.";
    }
  ];
}
