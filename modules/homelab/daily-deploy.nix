{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.homelab.dailyDeploy;
  user = config.sam.profile.username;
  fleet = config.sam.fleet;
  pkg = pkgs.callPackage ../../pkgs/daily-deploy/package.nix { };
  order = [
    "acer-swift"
    "msi-ms7758"
    "asus-b460m"
    "black-pi"
  ];
  settings = builtins.toJSON {
    repo = "git@github.com:${config.sam.userConfig.git.userName}/nixos-config.git";
    state = "/home/${user}/.local/state/daily-deploy";
    gateHost = "acer-swift";
    gateState = "/var/lib/scheduled-gate/state.json";
    inherit order;
    never = [
      "lenovo"
      fleet.deployer
    ];
    timezone = config.time.timeZone;
    cutoff = "20:30";
    windowed = lib.genAttrs (builtins.filter (h: (fleet.hosts.${h}.power or null) != null) order) (
      _: fleet.night.start
    );
    checks = {
      acer-swift = {
        migrate = "required";
        probe = "required";
      };
      msi-ms7758 = {
        migrate = "if-present";
        probe = "required";
      };
    };
    prebuild = builtins.filter (h: (fleet.hosts.${h} or { }).prebuilt or false) order;
    prebuilder = fleet.aarch64Builder;
    prebuildTimeout = 10800;
    deployTimeout = 21600;
    probeWait = 1200;
    probeInterval = 20;
    stopWait = 120;
  };
in
{
  options.homelab.dailyDeploy.enable = lib.mkOption {
    type = lib.types.bool;
    default = config.networking.hostName == fleet.deployer;
    description = "The deploy of origin/main's head (skipped when the scheduled gate failed on exactly that head) to acer-swift, msi-ms7758, asus-b460m and black-pi, in that order, through `just deploy` (pkgs/daily-deploy), black-pi's closure first through `just prebuild` on msi-ms7758 when msi is up; on by default on the fleet's deployer only. Set false to stop it.";
  };

  options.homelab.dailyDeploy.calendar = lib.mkOption {
    type = lib.types.str;
    default = "*-*-* 09..20:00:00";
    description = "The systemd OnCalendar expression of the deploy timer: hourly from 09:00 to 20:00 by default. A run with nothing new on origin/main deploys nothing, and pkgs/daily-deploy's own rules (the 20:30 cutoff for windowed hosts, never lenovo, stop on first failure) apply to each run, and a head that ended in a rollback or a failed deploy or verify is skipped until origin/main moves. Not validated here: a malformed expression fails the timer unit, not the evaluation.";
  };

  config = lib.mkIf cfg.enable {
    assertions = [
      {
        assertion = config.networking.hostName == fleet.deployer;
        message = "homelab.dailyDeploy runs `just deploy` with the deployer's keys and locks: only on sam.fleet.deployer (${fleet.deployer}).";
      }
    ];
    systemd.user.services.daily-deploy = {
      description = "Deploy origin/main's head, host by host";
      unitConfig.ConditionUser = user;
      path = [
        config.nix.package
        pkgs.git
        pkgs.openssh
        pkgs.just
        pkgs.python3
        "/run/wrappers"
        "/etc/profiles/per-user/${user}"
        "/run/current-system/sw"
      ];
      environment.DAILY_DEPLOY_CONFIG = settings;
      serviceConfig = {
        Type = "oneshot";
        ExecStart = lib.getExe pkg;
        TimeoutStartSec = "26h";
        MemoryMax = "7G";
        MemorySwapMax = 0;
      };
    };
    systemd.user.timers.daily-deploy = {
      description = "The deploy of origin/main, hourly in the day";
      unitConfig.ConditionUser = user;
      wantedBy = [ "timers.target" ];
      timerConfig = {
        OnCalendar = cfg.calendar;
        Persistent = false;
      };
    };
  };
}
