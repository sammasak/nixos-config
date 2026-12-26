{
  config,
  lib,
  pkgs,
  ...
}:
let
  user = config.sam.profile.username;
  stampDir = "/var/lib/herdr-metrics";
  stamp = "${stampDir}/factory-pick.prom";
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
    lib.optionals
      (
        alwaysOn config.sam.fleet.hosts.${m.label}
        && !(lib.elem m.label [
          "asus-b460m"
          "msi-ms7758"
        ])
      )
      (
        map (slot: {
          host = m.label;
          inherit slot;
          kinds = [
            "implement"
            "review"
            "fix"
          ];
        }) (lib.filter (lib.hasPrefix "dev") (shells.${m.label} or [ ]))
      )
  ) config.sam.herdr.machines;
in
{
  options.homelab.factoryPick.slotsFile = lib.mkOption {
    type = lib.types.path;
    readOnly = true;
    default = pkgs.writeText "factory-pick-slots.json" (builtins.toJSON slots);
    defaultText = lib.literalMD "the dev slots of the always-on `sam.herdr.machines`, asus and msi left out: their slots reach GitHub only through acer's github-egress, unreachable on 26 Dec";
    description = "The slots the picker serves, as JSON; factory-outcomes counts these alone.";
  };

  config.systemd.user = {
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
        TimeoutStartSec = 1980;
        MemoryMax = "64M";
        Nice = 10;
        ExecStart = lib.escapeShellArgs [
          (lib.getExe picker)
          "--apply"
          "--repo"
          "sammasak/herman"
          "--repo"
          "sammasak/nixos-config"
          "--repo"
          "sammasak/skills"
          "--slots"
          config.homelab.factoryPick.slotsFile
          "--wip-file"
          "/var/lib/factory-outcomes/factory.prom"
          "--night"
          "${night.start}-${night.end}"
          "--prometheus"
          config.sam.fleet.listeners.prometheus.url
          "--prove"
          "acer-swift"
          "--transitions"
          "${stampDir}/factory-transitions.prom"
        ];
        ExecStartPost = [
          (lib.escapeShellArgs [
            (lib.getExe pkgs.gawk)
            ''BEGIN { print "factory_pick_last_success_timestamp_seconds", systime() > "${stamp}.tmp" }''
          ])
          (lib.escapeShellArgs [
            "${pkgs.coreutils}/bin/mv"
            "${stamp}.tmp"
            stamp
          ])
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

  config.assertions = [
    {
      assertion =
        let
          sc = config.systemd.user.services.factory-pick.serviceConfig;
          writes = key: lib.any (lib.hasInfix stamp) (lib.toList (sc.${key} or [ ]));
        in
        config.homelab.herdrMetrics.enable
        && lib.elem "d ${stampDir} 0755 ${user} - -" config.systemd.tmpfiles.rules
        && writes "ExecStartPost"
        && !(writes "ExecStartPre");
      message = "modules/homelab/factory-pick.nix stamps ${stamp} in ExecStartPost alone, after a tick that succeeded, into the textfile directory homelab.herdrMetrics serves: a stamp before or on a failed tick hides FactoryPickStale.";
    }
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
