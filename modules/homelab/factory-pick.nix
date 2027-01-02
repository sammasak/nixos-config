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
      map (wake: {
        days = days (lib.head (parsed wake));
        wake = lib.last (parsed wake);
        off = lib.last (parsed h.power.off);
      }) (lib.toList h.power.wake);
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
  inherit (config.homelab.factoryPick) hooks;
  inherit (lib.importJSON ../../pkgs/factory-machine/table.json) rows;
  table = (import ../../flake-modules/hosts.nix).configurations.nixos;
  needs = h: config.homelab.deployUnits.hosts.${h}.needs or [ ];
  deployNodes = lib.concatLists (
    lib.mapAttrsToList (h: t: [
      "--deploy-nodes"
      "${h}=${lib.concatStringsSep "," ([ (t.hostDir or h) ] ++ needs h)}"
    ]) table
  );
  deployWindows = lib.concatLists (
    lib.mapAttrsToList (
      h: _:
      lib.concatMap
        (w: [
          "--deploy-window"
          "${h}=${lib.concatStringsSep "|" (lib.toList w)}"
        ])
        (
          lib.optional (
            config.systemd ? timers."deploy-${h}"
          ) config.systemd.timers."deploy-${h}".timerConfig.OnCalendar
          ++ lib.optional (
            config.systemd ? timers.nix-builder-window
            && lib.any (n: (table.${n}.hostDir or n) == config.sam.fleet.builder) (needs h)
          ) config.systemd.timers.nix-builder-window.timerConfig.OnCalendar
        )
    ) table
  );
  named = h: "${h.machine} ${h.from} -> ${h.to} (${h.unit})";
  offRow = lib.filter (
    h:
    !lib.any (
      r:
      [
        h.machine
        h.from
        h.to
      ] == [
        (lib.elemAt r 0)
        (lib.elemAt r 1)
        (lib.elemAt r 4)
      ]
    ) rows
  ) hooks;
  noUnit = lib.filter (
    h:
    !(
      lib.hasSuffix ".service" h.unit
      && config.systemd.user.services ? ${lib.removeSuffix ".service" h.unit}
    )
  ) hooks;
in
{
  options.homelab.factoryPick.hooks = lib.mkOption {
    type = lib.types.listOf (
      lib.types.submodule {
        options =
          lib.mapAttrs
            (
              _: description:
              lib.mkOption {
                type = lib.types.str;
                inherit description;
              }
            )
            {
              machine = "The machine of pkgs/factory-machine/table.json whose transition starts the unit.";
              from = "The state of `machine` the transition leaves.";
              to = "The state of `machine` the transition enters.";
              unit = "The user unit the picker starts after the transition; a template unit takes the item as its instance.";
            };
      }
    );
    default = [ ];
    description = "Each entry's user unit, `systemctl --user start --no-block`ed by the picker after a transition of `machine` from `from` to `to` in pkgs/factory-machine/table.json; a template unit (`name@.service`) starts with the item, as owner/repo#N, for its instance.";
  };

  options.homelab.factoryPick.slotsFile = lib.mkOption {
    type = lib.types.path;
    readOnly = true;
    default = builtins.toFile "factory-pick-slots.json" (builtins.toJSON slots);
    defaultText = lib.literalMD "the dev slots of `sam.herdr.machines`, a host with a power window's carrying it as days, wake and off for the picker to read only inside it, asus's dev1 alone, which holds no GPU device, under its own 2G cap in the 4G of its environments.slice, too small for a host evaluation, for light-review alone (#2624), and the picker's own host's slots in the fleet's night alone";
    description = "The slots the picker serves, as JSON; factory-outcomes counts these alone.";
  };

  config = {
    systemd.user = {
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
          ExecStart = lib.escapeShellArgs (
            [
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
              "--plan-file"
              config.homelab.claudePlan.promFile
              "--transitions"
              "${stampDir}/factory-transitions.prom"
              "--hooks"
              (pkgs.writeText "factory-pick-hooks.json" (builtins.toJSON hooks))
            ]
            ++ deployNodes
            ++ deployWindows
          );
        };
      };
      services."factory-hook-merged@" = {
        description = "One ntfy naming the PR the picker merged, %I";
        unitConfig.ConditionUser = user;
        serviceConfig = {
          Type = "oneshot";
          TimeoutStartSec = 60;
          ExecStart = lib.escapeShellArgs [
            (lib.getExe pkgs.curl)
            "-fsS"
            "-m"
            "10"
            "--retry"
            "3"
            "--retry-connrefused"
            "-o"
            "/dev/null"
            "-H"
            "Title: Picker merged %I"
            "-H"
            "Tags: white_check_mark"
            "-d"
            "The picker merged %I."
            "http://127.0.0.1:${toString config.services.devEnvironments.egress.ntfy.port}/homelab-improvements"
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

    homelab.factoryPick.hooks =
      map
        (to: {
          machine = "work-item";
          from = "mergeable";
          inherit to;
          unit = "factory-hook-merged@.service";
        })
        [
          "merged_not_live"
          "completed"
        ];

    assertions = [
      {
        assertion = offRow == [ ];
        message = "modules/homelab/factory-pick.nix: homelab.factoryPick.hooks ${toString (map named offRow)} name no row of pkgs/factory-machine/table.json with that machine, from-state and next state, so no transition would ever start it.";
      }
      {
        assertion = noUnit == [ ];
        message = "modules/homelab/factory-pick.nix: homelab.factoryPick.hooks ${toString (map named noUnit)} name no unit of systemd.user.services, so each start would fail.";
      }
      {
        assertion = lib.all (
          m:
          let
            p = config.sam.fleet.hosts.${m.label}.power;
            o = edge p.off;
          in
          o != null
          && valid (lib.head o)
          && lib.all (
            wake:
            let
              w = edge wake;
            in
            w != null
            && valid (lib.head w)
            && lib.all (d: lib.elem d (days (lib.head o))) (days (lib.head w))
            && lib.last w < lib.last o
          ) (lib.toList p.wake)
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
  };
}
