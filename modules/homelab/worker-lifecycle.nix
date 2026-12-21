{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.homelab.workerLifecycle;
  fleet = config.sam.fleet;
  user = config.sam.profile.username;
  window =
    label:
    let
      entry = fleet.hosts.${label} or { power = null; };
    in
    if entry.power == null then
      null
    else
      {
        inherit (entry.power) wake off;
        powersOff = entry.alwaysOnUntilOwnerSays == null;
      };
  hosts = lib.listToAttrs (
    map (m: {
      name = m.label;
      value = {
        inherit (m) target;
        machine = m.label;
        window = window m.label;
      };
    }) config.sam.herdr.machines
  );
in
{
  options.homelab.workerLifecycle = {
    enable = lib.mkEnableOption "worker-lifecycle.timer on the deployer: every 5 min one action per worker guest pane (close the pane, freeze or thaw the guest, snapshot then stop it, or a continue after a usage limit), from its Herdr state, freezer, PR, power window and due deploy; hosts outside their power window are not contacted";
    apply = lib.mkOption {
      type = lib.types.bool;
      default = false;
      description = "Take the actions. false: the dry run, which only logs each action it would take to the journal.";
    };
  };

  config = lib.mkIf cfg.enable {
    assertions = [
      {
        assertion = config.networking.hostName == fleet.deployer;
        message = "homelab.workerLifecycle reads PRs with the deployer's gh login and acts as deploy: only on ${fleet.deployer}.";
      }
    ];

    systemd.services.worker-lifecycle = {
      description = "The worker lifecycle policy, one tick${
        lib.optionalString (!cfg.apply) " (dry run)"
      }";
      path = [
        pkgs.openssh
        pkgs.gh
        pkgs.git
        pkgs.herdr
        config.systemd.package
      ];
      serviceConfig = {
        Type = "oneshot";
        User = user;
        StateDirectory = "worker-lifecycle";
        TimeoutStartSec = "4min";
        Nice = 10;
        MemoryMax = "256M";
        ExecStart = lib.escapeShellArgs (
          [
            (lib.getExe (pkgs.callPackage ../../pkgs/worker-lifecycle/package.nix { }))
            "--hosts"
            (builtins.toJSON hosts)
            "--state"
            "/var/lib/worker-lifecycle/state.json"
            "--repo"
            "git@github.com:${config.homelab.deployUnits.repo}.git"
          ]
          ++ lib.optional cfg.apply "--apply"
        );
      };
    };

    systemd.timers.worker-lifecycle = {
      wantedBy = [ "timers.target" ];
      timerConfig = {
        OnCalendar = "*:0/5";
        Persistent = false;
      };
    };
  };
}
