{
  config,
  lib,
  options,
  modulesPath,
  ...
}:
let
  sleepTargets = [
    "sleep.target"
    "suspend.target"
    "hibernate.target"
    "hybrid-sleep.target"
    "suspend-then-hibernate.target"
  ];
  fromThisRepo = defs: lib.filter (d: !lib.hasPrefix "${modulesPath}/" d.file) defs;
  hangsOffSleep =
    unitOptions: edges:
    lib.any (
      edge:
      lib.any (d: lib.any (t: lib.elem t sleepTargets) d.value) (
        fromThisRepo unitOptions.${edge}.definitionsWithLocations
      )
    ) edges;
  hookedUnits =
    lib.concatMap
      (
        kind:
        lib.mapAttrsToList (name: _: "${name}.${kind}") (
          lib.filterAttrs (
            _: meta:
            hangsOffSleep meta.configuration.options [
              "wantedBy"
              "requiredBy"
              "upheldBy"
            ]
          ) options.systemd."${kind}s".valueMeta.attrs
        )
      )
      [
        "service"
        "timer"
        "socket"
        "path"
      ];
  hookingTargets = lib.filter (
    t:
    let
      meta = options.systemd.targets.valueMeta.attrs.${lib.removeSuffix ".target" t} or null;
    in
    meta != null
    && lib.any (edge: fromThisRepo meta.configuration.options.${edge}.definitionsWithLocations != [ ]) [
      "wants"
      "requires"
      "upholds"
    ]
  ) sleepTargets;
  powerManagementHooks = lib.filter (n: config.powerManagement.${n} != "") [
    "powerDownCommands"
    "resumeCommands"
  ];
  watchdog = config.sam.hangWatchdog;
  rebootTimeout = "5min";
  dead = hookedUnits ++ hookingTargets ++ map (n: "powerManagement.${n}") powerManagementHooks;
in
{
  options.sam.hangWatchdog = {
    enable = lib.mkEnableOption "the hardware watchdog, so a host whose PID 1 hangs resets itself: the fleet has no BMC or remote power path. See vault: homelab/postmortems/2026-08-26-acer-swift-hang-during-lean-pass.md";
    timeout = lib.mkOption {
      type = lib.types.strMatching "([3-9][0-9]|[1-9][0-9]{2,})s|[1-9][0-9]*(min|h)" // {
        description = ''systemd time span of at least 30s: an integer and one of s, min, h (e.g. "2min")'';
      };
      default = "2min";
      description = ''
        RuntimeWatchdogSec: how long PID 1 may go without pinging the watchdog before the board resets. Generous on
        purpose, so a loaded host is not reset. A clean poweroff or halt disarms the watchdog (PID 1 closes it before
        it execs systemd-shutdown), so a scheduled poweroff is never turned into a reboot; a reboot keeps it armed
        for RebootWatchdogSec, ${rebootTimeout}. Written to systemd.settings.Manager, not the renamed
        systemd.watchdog.* aliases, which warn on every evaluation.
      '';
    };
  };

  options.sam.noSuspend.enable = lib.mkEnableOption ''
    refusing every suspend and hibernate in sleep.conf, so logind ignores the lid and the sleep keys.
    Asserts that no unit or target edge this repo defines hangs off a sleep target, which would never run;
    nixpkgs' own sleep hooks (thinkfan's on a ThinkPad) are not counted
  '';

  config = lib.mkMerge [
    (lib.mkIf config.sam.noSuspend.enable {
      systemd.sleep.settings.Sleep = {
        AllowSuspend = false;
        AllowHibernation = false;
        AllowHybridSleep = false;
        AllowSuspendThenHibernate = false;
      };

      assertions = [
        {
          assertion = dead == [ ];
          message = "sam.noSuspend: this host never sleeps, so what this repo hangs off a sleep target never runs (nixpkgs' own hooks are not counted): ${lib.concatStringsSep ", " dead}.";
        }
      ];
    })

    (lib.mkIf watchdog.enable {
      systemd.settings.Manager = {
        RuntimeWatchdogSec = watchdog.timeout;
        RebootWatchdogSec = rebootTimeout;
      };
    })
  ];
}
