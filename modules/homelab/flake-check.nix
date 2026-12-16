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
  gib = v: lib.toInt (lib.removeSuffix "G" v);
  common = [
    "--repo"
    cfg.repo
    "--state"
    dir
  ];
in
{
  options.homelab.flakeCheck = {
    enable = lib.mkEnableOption "the scheduled full gate on nixos-config's main, one capped unit per check, host and devenv task. A red gate exits 0: state.json, the gate records and the check units carry it, and flake-check.service fails only when the host could not run the gate, so daily-deploy's failed-unit check reads the host, not the tree";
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
    sliceMax = lib.mkOption {
      type = lib.types.strMatching "[0-9]+G";
      default = "11G";
      description = "heavy.slice's MemoryMax: the ceiling over the gate and its check units together, each unit capped at 7G or its unitCaps entry.";
    };
    unitCaps = lib.mkOption {
      type = lib.types.attrsOf (lib.types.strMatching "[0-9]+G");
      default = { };
      description = "MemoryMax per check unit, by unit name, in place of 7G, for a check that holds more than one host's evaluation; check-rf-lab-boundary gets 10G by default, since it evaluates acer's toplevel twice in one eval. Units run one at a time, so each stays below sliceMax.";
    };
  };

  config = lib.mkIf cfg.enable {
    homelab.flakeCheck.unitCaps.check-rf-lab-boundary = lib.mkDefault "10G";
    assertions = lib.mapAttrsToList (unit: cap: {
      assertion = gib cap < gib cfg.sliceMax;
      message = "homelab.flakeCheck.unitCaps.${unit} = ${cap} is not below sliceMax ${cfg.sliceMax}: the unit and the runner share heavy.slice.";
    }) cfg.unitCaps;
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
        environment.PLATFORM_RECORD_SPOOL = "${dir}/platform-records";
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
            ++ lib.concatLists (
              lib.mapAttrsToList (unit: cap: [
                "--unit-cap"
                "${unit}=${cap}"
              ]) cfg.unitCaps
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
