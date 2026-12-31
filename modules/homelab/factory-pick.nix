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
    asus-b460m = [ "dev1" ];
    ${config.networking.hostName} = [
      "dev1"
      "dev2"
    ];
  };
  alwaysOn = h: h.power == null || h.alwaysOnUntilOwnerSays != null;
  inherit (config.sam.fleet) night;
  weekdays = [
    "Mon"
    "Tue"
    "Wed"
    "Thu"
    "Fri"
    "Sat"
    "Sun"
  ];
  day =
    d:
    lib.lists.findFirstIndex (
      x: x == d
    ) (throw "modules/homelab/factory-pick.nix: `${d}` is no weekday of a power window") weekdays
    + 1;
  days =
    spec:
    if spec == "*-*-*" then
      lib.range 1 7
    else
      lib.concatMap (
        part:
        lib.range (day (lib.head (lib.splitString "-" part))) (day (lib.last (lib.splitString "-" part)))
      ) (lib.splitString "," spec);
  valid =
    spec:
    spec == "*-*-*"
    || lib.all (d: lib.elem d weekdays) (
      lib.concatMap (lib.splitString "-") (lib.splitString "," spec)
    );
  edge = lib.match "([A-Za-z,*-]+) ([0-2][0-9]:[0-5][0-9])";
  parsed =
    s:
    let
      m = edge s;
    in
    if m == null then
      throw "modules/homelab/factory-pick.nix: power window time `${s}` is not `<days> HH:MM`"
    else
      m;
  window =
    h:
    if alwaysOn h then
      null
    else
      {
        days = days (lib.head (parsed h.power.wake));
        wake = lib.last (parsed h.power.wake);
        off = lib.last (parsed h.power.off);
      };
  windowed = lib.filter (m: !alwaysOn config.sam.fleet.hosts.${m.label}) config.sam.herdr.machines;
  slots = lib.concatMap (
    m:
    map (slot: {
      host = m.label;
      inherit slot;
      window =
        if m.label == config.networking.hostName then
          {
            days = lib.range 1 7;
            wake = night.start;
            off = night.end;
          }
        else
          window config.sam.fleet.hosts.${m.label};
      kinds =
        if m.label == "asus-b460m" then
          [ "light-review" ]
        else
          [
            "implement"
            "review"
            "fix"
          ];
    }) (lib.filter (lib.hasPrefix "dev") (shells.${m.label} or [ ]))
  ) config.sam.herdr.machines;
in
{
  options.homelab.factoryPick.slotsFile = lib.mkOption {
    type = lib.types.path;
    readOnly = true;
    default = builtins.toFile "factory-pick-slots.json" (builtins.toJSON slots);
    defaultText = lib.literalMD "the dev slots of `sam.herdr.machines`, a host with a power window's carrying it as days, wake and off for the picker to read only inside it, asus's dev1 alone, which holds no GPU device, under its own 2G cap in the 4G of its environments.slice, too small for a host evaluation, for light-review alone (#2624), and the picker's own host's slots in the fleet's night alone";
    description = "The slots the picker serves, as JSON; factory-outcomes counts these alone.";
  };

  config.systemd.user = {
    services.factory-pick = {
      description = "One pass of the label-driven picker over the worker slots";
      restartIfChanged = false;
      unitConfig.ConditionUser = user;
      path = [
        pkgs.gh
        pkgs.herdr
        pkgs.openssh
      ];
      serviceConfig = {
        Type = "oneshot";
        StateDirectory = "factory-pick";
        StateDirectoryMode = "0700";
        TimeoutStartSec = 1980;
        MemoryMax = "64M";
        Nice = 10;
        CPUWeight = 800;
        IOWeight = 800;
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
          "--merge"
          "--reviews"
          "%S/factory-pick/reviews.json"
          "--stamp"
          stamp
          "--transitions"
          "${stampDir}/factory-transitions.prom"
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
      assertion = lib.all (
        m:
        let
          p = config.sam.fleet.hosts.${m.label}.power;
          w = edge p.wake;
          o = edge p.off;
        in
        w != null
        && o != null
        && valid (lib.head w)
        && valid (lib.head o)
        && lib.all (d: lib.elem d (days (lib.head o))) (days (lib.head w))
        && lib.last w < lib.last o
      ) windowed;
      message = "modules/homelab/factory-pick.nix reads each windowed slot host's power window as `<days> HH:MM` off on every day it wakes and wake before off (${
        toString (map (m: m.label) windowed)
      }), so the picker can tell by clock, before any ssh or Herdr call, that the host is up (rule 5).";
    }
    {
      assertion =
        let
          sc = config.systemd.user.services.factory-pick.serviceConfig;
          writes = key: lib.any (lib.hasInfix stamp) (lib.toList (sc.${key} or [ ]));
        in
        config.homelab.herdrMetrics.enable
        && lib.elem "d ${stampDir} 0755 ${user} - -" config.systemd.tmpfiles.rules
        && writes "ExecStart"
        && !(writes "ExecStartPre")
        && !(writes "ExecStartPost");
      message = "modules/homelab/factory-pick.nix hands ${stamp} to the picker's --stamp alone, which writes the time of success on exit 0 only, into the textfile directory homelab.herdrMetrics serves: a stamp before or on a failed tick hides FactoryPickStale.";
    }
    {
      assertion =
        let
          sc = config.systemd.user.services.factory-pick.serviceConfig;
          herdr = config.home-manager.users.${user}.systemd.user.services.herdr.Service or { };
        in
        sc.CPUWeight > (herdr.CPUWeight or 100) && sc.IOWeight > (herdr.IOWeight or 100);
      message = "modules/homelab/factory-pick.nix weighs factory-pick.service above herdr.service, its sibling in app.slice that holds every pane: at equal weight a pane's test run held each tick past its deadline on 26 Dec (#2216).";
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
