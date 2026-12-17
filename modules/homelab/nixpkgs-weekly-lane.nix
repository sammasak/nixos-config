{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.homelab.nixpkgsWeeklyLane;
  fleet = config.sam.fleet;
  user = config.sam.profile.username;
  table = (import ../../flake-modules/hosts.nix).configurations.nixos;
  target = h: table.${h}.deploy.hostname or h;
  attrOf = name: lib.findFirst (h: (table.${h}.hostDir or h) == name) name (lib.attrNames table);
  due = lib.getExe (pkgs.callPackage ../../pkgs/deploy-due/package.nix { });
  update =
    toString
      config.home-manager.users.${user}.systemd.user.services.nixos-config-flake-update.Service.ExecStart;
  lane = lib.getExe (pkgs.callPackage ../../pkgs/nixpkgs-weekly-lane/package.nix { });
  timeout = 9;
  minutes =
    spec:
    let
      m = builtins.match "(.* )?([0-9]{2}):([0-9]{2})" spec;
    in
    if m == null then
      null
    else
      lib.toIntBase10 (lib.elemAt m 1) * 60 + lib.toIntBase10 (lib.elemAt m 2);
  power = fleet.hosts.${fleet.builder}.power or null;
in
{
  options.homelab.nixpkgsWeeklyLane = {
    enable = lib.mkEnableOption "nixpkgs-weekly-lane.service on the deployer, weekly: the nixpkgs lock pushed as pool/nixpkgs-<ISO week> (nixos-config-flake-update), nixpkgs-weekly@<sha> on sam.fleet.builder, nixpkgs-weekly-pull@<sha> on the puller, then the PR with the manifest table, under the owner's own gh login; skipped while the builder or the puller does not answer ssh";
    calendar = lib.mkOption {
      type = lib.types.str;
      default = "Mon 11:00";
      description = "The timer's OnCalendar: after the morning deploys, inside the builder's power window with the ${toString timeout} h bound to spare.";
    };
    puller = lib.mkOption {
      type = lib.types.str;
      default = "acer-swift";
      description = "The fleet host whose nixpkgs-weekly-pull@<sha> copies the builder's paths into its own store cache, which the PR's cache column asks.";
    };
  };

  config = lib.mkIf cfg.enable {
    assertions = [
      {
        assertion = config.networking.hostName == fleet.deployer;
        message = "homelab.nixpkgsWeeklyLane pushes and opens the PR with the deployer's login: only on ${fleet.deployer}.";
      }
      {
        assertion =
          power == null
          ||
            minutes cfg.calendar + timeout * 60 <= minutes power.off
            && minutes cfg.calendar >= minutes power.wake;
        message = "homelab.nixpkgsWeeklyLane: ${cfg.calendar} plus ${toString timeout} h is not inside ${fleet.builder}'s power window (${power.wake or ""} to ${power.off or ""}).";
      }
    ];

    systemd.services.nixpkgs-weekly-lane = {
      description = "The weekly nixpkgs lane: lock, build on ${fleet.builder}, pull on ${cfg.puller}, PR";
      path = [
        config.nix.package
        pkgs.git
        pkgs.openssh
        pkgs.gh
        "/etc/profiles/per-user/${user}"
        "/run/current-system/sw"
      ];
      serviceConfig = {
        Type = "oneshot";
        User = user;
        Slice = "system-nixwork.slice";
        MemoryMax = "2G";
        MemorySwapMax = 0;
        TimeoutStartSec = "${toString timeout}h";
        ExecCondition = map (h: "${due} --reachable ${target (attrOf h)}") [
          fleet.builder
          cfg.puller
        ];
        ExecStart = lib.escapeShellArgs [
          lane
          "--repo-dir"
          "/home/${user}/nixos-config"
          "--repo"
          config.homelab.deployUnits.repo
          "--update"
          update
          "--builder"
          (target (attrOf fleet.builder))
          "--puller"
          (target (attrOf cfg.puller))
          "--cache"
          fleet.listeners."store-cache-${cfg.puller}".url
          "--targets"
          (builtins.toJSON (lib.genAttrs (lib.attrNames table) target))
        ];
      };
    };

    systemd.timers.nixpkgs-weekly-lane = {
      wantedBy = [ "timers.target" ];
      timerConfig = {
        OnCalendar = cfg.calendar;
        Persistent = false;
      };
    };

    homelab.failurePages.nixpkgs-weekly-lane = {
      unit = "nixpkgs-weekly-lane";
      message = "the weekly nixpkgs lane failed: journalctl -u nixpkgs-weekly-lane on ${fleet.deployer}";
    };
  };
}
