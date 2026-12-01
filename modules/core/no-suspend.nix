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
  edgeList =
    v:
    if lib.isList v then
      v
    else if v._type or null == "merge" then
      lib.concatMap edgeList v.contents
    else
      edgeList (v.content or [ ]);
  hookedMounts = map (m: if lib.isString m.where then m.where else "a computed path") (
    lib.filter (m: hooksSleep (lib.concatMap (edge: edgeList (m.${edge} or [ ])) unitEdges)) (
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
  sleepScripts =
    lib.filter (n: n == "systemd/system-sleep" || lib.hasPrefix "systemd/system-sleep/" n)
      (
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
    refusing suspend and hibernation in sleep.conf, so no lid close, sleep key or `systemctl suspend` can put the
    host to sleep; evaluation fails if a module outside nixpkgs hangs a unit, script or resume command off a sleep target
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
