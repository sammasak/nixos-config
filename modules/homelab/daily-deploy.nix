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
    viaBuilder = builtins.filter (
      h: !((import ../../flake-modules/hosts.nix).configurations.nixos.${h}.deploy.remoteBuild or false)
    ) order;
    inherit (fleet) builder;
    builderMachines = lib.removePrefix "@" config.nix.settings.builders;
    deployTimeout = 21600;
    stopWait = 120;
  };
in
{
  options.homelab.dailyDeploy.enable = lib.mkOption {
    type = lib.types.bool;
    default = config.networking.hostName == fleet.deployer;
    description = "The deploy of origin/main's head (skipped when the scheduled gate failed on exactly that head) to msi-ms7758, asus-b460m and black-pi, in that order (acer-swift has deploy-acer-swift.service, modules/homelab/deploy-units.nix), through `just deploy` (pkgs/daily-deploy); a host built on the deployer (black-pi: lenovo's nix-daemon sends its aarch64 build to sam.fleet.builder, msi) is skipped while the deployer does not offer the builder (its `nix.settings.builders` file is absent) or the builder powers off within the hour; on by default on the fleet's deployer only. Set false to stop it.";
  };

  options.homelab.dailyDeploy.calendar = lib.mkOption {
    type = lib.types.str;
    default = "*-*-* 08:50:00";
    description = "The systemd OnCalendar expression of the deploy timer: once a day at 08:50 by default, after msi's and asus's 08:30 weekday wake and before a GPU window opens. A run with nothing new on origin/main deploys nothing, and pkgs/daily-deploy's own rules (the 20:30 cutoff for windowed hosts, never lenovo, stop on first failure) apply to each run.";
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
      description = "The deploy of origin/main, once a day";
      unitConfig.ConditionUser = user;
      wantedBy = [ "timers.target" ];
      timerConfig = {
        OnCalendar = cfg.calendar;
        Persistent = false;
      };
    };
  };
}
