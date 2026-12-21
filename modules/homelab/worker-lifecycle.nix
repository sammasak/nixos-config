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
  labels = map (m: m.label) config.sam.herdr.machines;
  window =
    label:
    let
      entry = fleet.hosts.${label};
    in
    if entry.power == null then
      null
    else
      {
        inherit (entry.power) wake off;
        powersOff = entry.alwaysOnUntilOwnerSays == null;
      };
in
{
  options.homelab.workerLifecycle = {
    enable = lib.mkEnableOption "worker-lifecycle.timer on the deployer: every 5 min one action per worker guest pane (close the pane, freeze or thaw the guest, or snapshot then stop it), from its Herdr state, freezer, guest repo, PR, power window and due deploy; hosts outside their power window are not contacted and no keys are sent";
    apply = lib.mkOption {
      type = lib.types.bool;
      default = false;
      description = "Take the actions. false: the dry run, which only logs each action it would take to the journal.";
    };
    hosts = lib.mkOption {
      type = lib.types.listOf lib.types.attrs;
      readOnly = true;
      internal = true;
      default = map (m: {
        name = m.label;
        inherit (m) target;
        window = window m.label;
      }) (lib.filter (m: fleet.hosts ? ${m.label}) config.sam.herdr.machines);
      description = "The hosts the policy reads, from sam.herdr.machines and their fleet power windows.";
    };
  };

  config = lib.mkIf cfg.enable {
    assertions = [
      {
        assertion = config.networking.hostName == fleet.deployer;
        message = "homelab.workerLifecycle reads PRs with the deployer's gh login and acts as deploy: only on ${fleet.deployer}.";
      }
      {
        assertion = lib.all (l: fleet.hosts ? ${l}) labels;
        message = "homelab.workerLifecycle: every sam.herdr.machines label must be a sam.fleet.hosts name, or its power window would be unknown (${
          toString (lib.filter (l: !(fleet.hosts ? ${l})) labels)
        }).";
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
        TimeoutStartSec = "15min";
        Nice = 10;
        MemoryMax = "256M";
        ExecStart = lib.escapeShellArgs (
          [
            (lib.getExe (pkgs.callPackage ../../pkgs/worker-lifecycle/package.nix { }))
            "--hosts"
            (builtins.toJSON cfg.hosts)
            "--state"
            "/var/lib/worker-lifecycle/state.json"
            "--repo"
            "git@github.com:${config.homelab.deployUnits.repo}.git"
            "--owner"
            (lib.head (lib.splitString "/" config.homelab.deployUnits.repo))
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
