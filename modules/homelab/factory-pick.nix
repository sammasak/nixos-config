{
  config,
  lib,
  pkgs,
  ...
}:
let
  user = config.sam.profile.username;
  picker = pkgs.callPackage ../../pkgs/factory-pick/package.nix { };
  shells = {
    acer-swift = [
      "dev1"
      "dev2"
      "pi1"
      "pi2"
    ];
    msi-ms7758 = [
      "dev1"
      "dev2"
    ];
    asus-b460m = [
      "dev1"
      "dev2"
    ];
  };
  alwaysOn = h: h.power == null || h.alwaysOnUntilOwnerSays != null;
  inherit (config.sam.fleet) night;
  slots = lib.concatMap (
    m:
    lib.optionals (alwaysOn config.sam.fleet.hosts.${m.label}) (
      map (slot: {
        host = m.label;
        inherit slot;
        kinds =
          if lib.hasPrefix "pi" slot then
            [
              "triage"
              "review"
            ]
          else
            [
              "triage"
              "implement"
              "review"
              "fix"
            ];
      }) (shells.${m.label} or [ ])
    )
  ) config.sam.herdr.machines;
  applied = map (s: s // { kinds = [ "implement" ]; }) (
    lib.filter (s: s.host == "msi-ms7758" && s.slot == "dev2") slots
  );
in
{
  systemd.user = {
    services.factory-pick = {
      description = "One pass of the label-driven picker over the worker slots";
      unitConfig.ConditionUser = user;
      path = [
        pkgs.gh
        pkgs.herdr
        pkgs.openssh
      ];
      serviceConfig = {
        Type = "oneshot";
        TimeoutStartSec = 240;
        MemoryMax = "64M";
        Nice = 10;
        ExecStart = lib.escapeShellArgs [
          (lib.getExe picker)
          "--apply"
          "--repo"
          "sammasak/herman"
          "--slots"
          (pkgs.writeText "factory-pick-slots.json" (builtins.toJSON applied))
          "--wip-file"
          "/var/lib/factory-outcomes/factory.prom"
          "--night"
          "${night.start}-${night.end}"
          "--prometheus"
          config.sam.fleet.listeners.prometheus.url
        ];
      };
    };
    timers.factory-pick = {
      wantedBy = [ "timers.target" ];
      unitConfig.ConditionUser = user;
      timerConfig = {
        OnCalendar = "*:0/5";
        RandomizedDelaySec = "20s";
      };
    };
  };

  assertions = [
    {
      assertion = config.sam.profile.devTools && config.users.users.${user}.linger == true;
      message = "modules/homelab/factory-pick.nix runs in ${user}'s lingering user manager beside Herdr and gh: import it on a devTools host.";
    }
    {
      assertion = lib.all (m: shells ? ${m.label}) config.sam.herdr.machines;
      message = "modules/homelab/factory-pick.nix lists no slots for a sam.herdr.machines label (${
        toString (map (m: m.label) config.sam.herdr.machines)
      }): add its shell = true instances to `shells`.";
    }
  ];
}
