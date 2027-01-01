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
  weekly = lib.getExe (pkgs.callPackage ../../pkgs/nixpkgs-weekly/package.nix { });
  update =
    toString
      config.home-manager.users.${user}.systemd.user.services.nixos-config-flake-update.Service.ExecStart;
  lane = lib.getExe (pkgs.callPackage ../../pkgs/nixpkgs-weekly-lane/package.nix { });
  timeout = 9;
  clock = builtins.match "(.* )?([0-9]{2}):([0-9]{2})";
  minutes =
    spec:
    let
      m = clock spec;
    in
    if m == null then
      null
    else
      lib.toIntBase10 (lib.elemAt m 1) * 60 + lib.toIntBase10 (lib.elemAt m 2);
  power = fleet.hosts.${fleet.builder}.power or null;
  hhmm = m: lib.fixedWidthNumber 2 (m / 60) + ":" + lib.fixedWidthNumber 2 (lib.mod m 60);
  lastStart = "${toString (lib.head (clock power.off))}${hhmm (minutes power.off - timeout * 60)}";
  inputsCalendar = "Tue..Fri 11:00";
  inWindow =
    calendar:
    power == null
    ||
      minutes calendar + timeout * 60 <= minutes power.off
      && lib.all (wake: minutes calendar >= minutes wake) (lib.toList power.wake);
  laneUnit = description: window: extra: {
    inherit description;
    restartIfChanged = false;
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
      ExecCondition =
        window
        ++ map (h: "${due} --reachable ${target (attrOf h)}") [
          fleet.builder
          cfg.puller
        ];
      ExecStart = lib.escapeShellArgs (
        [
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
        ]
        ++ extra
      );
    };
  };
in
{
  options.homelab.nixpkgsWeeklyLane = {
    enable = lib.mkEnableOption "nixpkgs-weekly-lane.service on the deployer, weekly: the nixpkgs lock pushed as lane/nixpkgs-<ISO week> (nixos-config-flake-update), nixpkgs-weekly@<sha> on sam.fleet.builder, nixpkgs-weekly-pull@<sha> on the puller, then the PR with the manifest table, under the owner's own gh login; skipped while the builder or the puller does not answer ssh";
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
    inputs = lib.mkOption {
      type = lib.types.listOf (lib.types.strMatching "[a-z0-9][a-z0-9-]*");
      default = [ ];
      description = "App inputs pinned by rev in flake.nix (#1688). input-bump-lane.service, ${inputsCalendar}, bumps at most one of them per run: the first due pin from a daily rotation, through the same build, pull and PR from lane/<input>-<rev12>. Its first ExecCondition skips a run started too late for the builder's power window (nixpkgs-weekly window), then the nixpkgs lane's reachability ones.";
    };
  };

  config = lib.mkIf cfg.enable {
    assertions = [
      {
        assertion = config.networking.hostName == fleet.deployer;
        message = "homelab.nixpkgsWeeklyLane pushes and opens the PR with the deployer's login: only on ${fleet.deployer}.";
      }
      {
        assertion = inWindow cfg.calendar;
        message = "homelab.nixpkgsWeeklyLane: ${cfg.calendar} plus ${toString timeout} h is not inside ${fleet.builder}'s power window (${
          toString (lib.toList (power.wake or ""))
        } to ${power.off or ""}).";
      }
      {
        assertion = cfg.inputs == [ ] || inWindow inputsCalendar;
        message = "homelab.nixpkgsWeeklyLane: ${inputsCalendar} plus ${toString timeout} h is not inside ${fleet.builder}'s power window (${
          toString (lib.toList (power.wake or ""))
        } to ${power.off or ""}).";
      }
      {
        assertion = !(lib.elem "nixpkgs" cfg.inputs) && lib.allUnique cfg.inputs;
        message = "homelab.nixpkgsWeeklyLane.inputs: each input once, and not nixpkgs, which has its own weekly lane.";
      }
    ];

    systemd.services = {
      nixpkgs-weekly-lane =
        laneUnit "The weekly nixpkgs lane: lock, build on ${fleet.builder}, pull on ${cfg.puller}, PR"
          [ ]
          [ ];
    }
    // lib.optionalAttrs (cfg.inputs != [ ]) {
      input-bump-lane =
        laneUnit
          "One app pin bump per run: the first due pin, build on ${fleet.builder}, pull on ${cfg.puller}, PR"
          (lib.optional (power != null) (
            lib.escapeShellArgs (
              [
                weekly
                "window"
              ]
              ++ lib.toList power.wake
              ++ [ lastStart ]
            )
          ))
          ([ "--inputs" ] ++ cfg.inputs)
        // {
          after = [ "nixpkgs-weekly-lane.service" ];
        };
    };

    systemd.timers =
      let
        timer = calendar: {
          wantedBy = [ "timers.target" ];
          timerConfig = {
            OnCalendar = calendar;
            Persistent = false;
          };
        };
      in
      {
        nixpkgs-weekly-lane = timer cfg.calendar;
      }
      // lib.optionalAttrs (cfg.inputs != [ ]) { input-bump-lane = timer inputsCalendar; };

    homelab.failurePages = {
      nixpkgs-weekly-lane = {
        unit = "nixpkgs-weekly-lane";
        message = "the weekly nixpkgs lane failed: journalctl -u nixpkgs-weekly-lane on ${fleet.deployer}";
      };
    }
    // lib.optionalAttrs (cfg.inputs != [ ]) {
      input-bump-lane = {
        unit = "input-bump-lane";
        message = "the pin bump lane failed: journalctl -u input-bump-lane on ${fleet.deployer}";
      };
    };
  };
}
