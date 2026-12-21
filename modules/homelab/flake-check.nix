{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.homelab.flakeCheck;
  user = config.sam.profile.username;
  dir = "/var/lib/scheduled-gate";
  runner = pkgs.callPackage ../../pkgs/flake-check/package.nix { };
  record = pkgs.callPackage ../../pkgs/platform-record/package.nix { };
  builders = config.nix.settings.builders or "";
  machines = lib.removePrefix "@" builders;
  common = [
    "--repo"
    cfg.repo
    "--state"
    dir
  ];
in
{
  options.homelab.flakeCheck = {
    enable = lib.mkEnableOption "the scheduled full gate on nixos-config's main, one capped unit per check, host and devenv task. A red gate exits 0: state.json, the gate records and the check units carry it, and flake-check.service fails only when the host could not run the gate, so the deploy units' gate condition (deploy-due) reads the host, not the tree";
    repo = lib.mkOption {
      type = lib.types.str;
      default = "https://github.com/sammasak/nixos-config.git";
      description = "The repository whose main the gate fetches with git ls-remote and checks out.";
    };
    devenvTasks = lib.mkOption {
      type = lib.types.listOf lib.types.str;
      default = [ ];
      example = [ "nixos:alloy-otlp-test" ];
      description = "The devenv tasks no flake check holds yet, each run as its own check-devenv-<task> unit.";
    };
    inWindowHosts = lib.mkOption {
      type = lib.types.listOf lib.types.str;
      default = [
        "asus-b460m"
        "black-pi"
      ];
      description = "Hosts whose toplevel the gate builds only through the remote builder: while its window is shut (no machines file behind nix.settings.builders, modules/core/remote-builds.nix) a host that would build here is recorded deferred instead, so acer never builds asus's CUDA closure itself.";
    };
    sliceMax = lib.mkOption {
      type = lib.types.strMatching "[0-9]+G";
      default = "11G";
      description = "heavy.slice's MemoryMax: the ceiling over the gate and its check units together, each unit capped at 7G.";
    };
  };

  config = lib.mkIf cfg.enable {
    assertions = [
      {
        assertion = cfg.inWindowHosts == [ ] || lib.hasPrefix "@" builders;
        message = "homelab.flakeCheck.inWindowHosts needs a builder window: nix.settings.builders as @<machines file> (modules/core/remote-builds.nix), not ${builtins.toJSON builders}.";
      }
    ];
    sam.memory = {
      caps."heavy.slice".max = cfg.sliceMax;
      expendable."heavy.slice" =
        "the scheduled gate's check units: one killed fails its check, and the next run gates that head again";
    };
    systemd = {
      tmpfiles.rules = [ "d ${dir} 0755 ${user} - -" ];
      services.flake-check = {
        description = "The full gate on nixos-config's origin/main, one capped unit per check, host and devenv task";
        path = [
          config.nix.package
          pkgs.git
          pkgs.devenv
          pkgs.util-linux
          record
          "/run/wrappers"
          "/etc/profiles/per-user/${user}"
          "/run/current-system/sw"
        ];
        serviceConfig = {
          Type = "oneshot";
          Slice = "heavy.slice";
          OOMScoreAdjust = 600;
          Nice = 10;
          TimeoutStartSec = "12h";
          ExecCondition = lib.escapeShellArgs (
            [
              (lib.getExe runner)
              "due"
            ]
            ++ common
            ++ lib.optionals (cfg.inWindowHosts != [ ]) [
              "--builders"
              machines
            ]
          );
          ExecStart = lib.escapeShellArgs (
            [
              "${pkgs.util-linux}/bin/flock"
              "-w"
              "21600"
              "/run/work-locks/heavy-work.lock"
              (lib.getExe runner)
              "run"
            ]
            ++ common
            ++ [
              "--user"
              user
            ]
            ++ lib.concatMap (t: [
              "--devenv-task"
              t
            ]) cfg.devenvTasks
            ++ lib.optionals (cfg.inWindowHosts != [ ]) (
              lib.concatMap (h: [
                "--in-window"
                h
              ]) cfg.inWindowHosts
              ++ [
                "--builders"
                machines
              ]
            )
          );
          ExecStopPost = "-${config.systemd.package}/bin/systemctl stop 'check-*.service'";
        };
      };
      timers.flake-check = {
        wantedBy = [ "timers.target" ];
        timerConfig = {
          OnCalendar = "*-*-* 03,11,19:20:00";
          Persistent = true;
        };
      };
    };
  };
}
