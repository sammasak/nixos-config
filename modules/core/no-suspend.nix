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
  outsideNixpkgs = defs: lib.filter (d: !lib.hasPrefix "${modulesPath}/" d.file) defs;
  edgesOutsideNixpkgs =
    opt: edges:
    lib.concatMap (
      edge: lib.concatMap (d: d.value) (outsideNixpkgs opt.${edge}.definitionsWithLocations)
    ) edges;
  hooksSleep = edges: lib.any (t: lib.elem t sleepTargets) edges;
  unitEdges = [
    "wantedBy"
    "requiredBy"
    "upheldBy"
  ];
  hookedIn =
    units: suffix:
    lib.mapAttrsToList (name: _: name + suffix) (
      lib.filterAttrs (_: lib.id) (
        lib.modules.mapAttrsOfSubmodule (
          _: { opt, ... }: hooksSleep (edgesOutsideNixpkgs opt unitEdges)
        ) units
      )
    );
  hookedUnits =
    hookedIn options.systemd.units ""
    ++ lib.concatMap (kind: hookedIn options.systemd."${kind}s" ".${kind}") [
      "service"
      "socket"
      "timer"
      "path"
      "target"
      "slice"
    ];
  hookedMounts = map (m: m.where) (
    lib.filter (m: hooksSleep (lib.concatMap (edge: m.${edge} or [ ]) unitEdges)) (
      lib.concatMap (d: d.value) (
        outsideNixpkgs (
          options.systemd.mounts.definitionsWithLocations
          ++ options.systemd.automounts.definitionsWithLocations
        )
      )
    )
  );
  hookingTargets = lib.attrNames (
    lib.filterAttrs (name: edges: edges != [ ] && lib.elem "${name}.target" sleepTargets) (
      lib.modules.mapAttrsOfSubmodule (
        _:
        { opt, ... }:
        edgesOutsideNixpkgs opt [
          "wants"
          "requires"
          "upholds"
        ]
      ) options.systemd.targets
    )
  );
  sleepScripts = lib.filter (lib.hasPrefix "systemd/system-sleep/") (
    lib.concatMap (d: lib.attrNames d.value) (
      outsideNixpkgs options.environment.etc.definitionsWithLocations
    )
  );
  resumeCommands = lib.filter (d: d.value != "") (
    outsideNixpkgs options.powerManagement.resumeCommands.definitionsWithLocations
  );
  dead =
    hookedUnits
    ++ map (where: "the mount on ${where}") hookedMounts
    ++ map (name: "${name}.target") hookingTargets
    ++ map (name: "environment.etc.${name}") sleepScripts
    ++ lib.optional (resumeCommands != [ ]) "powerManagement.resumeCommands";
in
{
  options.sam.noSuspend.enable = lib.mkEnableOption ''
    refusing suspend and hibernation in sleep.conf, which also refuses hybrid sleep and suspend-then-hibernate, so no
    lid close, sleep key or `systemctl suspend` can put the host to sleep. Asserts that nothing defined outside nixpkgs
    hangs off a sleep target, where it would never run: the wantedBy, requiredBy or upheldBy of a service, socket,
    timer, path, target, slice, mount, automount or systemd.units entry, a sleep target's wants, requires or upholds, a
    systemd/system-sleep script or resumeCommands. nixpkgs' own sleep hooks (thinkfan's on a ThinkPad) are not counted,
    nor are [Install] sections of systemd.packages, which NixOS does not link
  '';

  config = lib.mkIf config.sam.noSuspend.enable {
    systemd.sleep.settings.Sleep = {
      AllowSuspend = false;
      AllowHibernation = false;
    };

    assertions = [
      {
        assertion = dead == [ ];
        message = "sam.noSuspend: this host never sleeps, so what a module outside nixpkgs hangs off a sleep target never runs (nixpkgs' own hooks are not counted): ${lib.concatStringsSep ", " dead}.";
      }
    ];
  };
}
