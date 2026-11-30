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
  hookedUnits =
    lib.concatMap
      (
        kind:
        map (name: if kind == "unit" then name else "${name}.${kind}") (
          lib.attrNames (
            lib.filterAttrs (_: hooked: hooked) (
              lib.modules.mapAttrsOfSubmodule (
                _:
                { opt, ... }:
                lib.any (t: lib.elem t sleepTargets) (
                  edgesOutsideNixpkgs opt [
                    "wantedBy"
                    "requiredBy"
                    "upheldBy"
                  ]
                )
              ) options.systemd."${kind}s"
            )
          )
        )
      )
      [
        "service"
        "timer"
        "socket"
        "path"
        "unit"
      ];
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
    ++ map (name: "${name}.target") hookingTargets
    ++ map (name: "environment.etc.${name}") sleepScripts
    ++ lib.optional (resumeCommands != [ ]) "powerManagement.resumeCommands";
in
{
  options.sam.noSuspend.enable = lib.mkEnableOption ''
    refusing suspend and hibernation in sleep.conf, which also refuses hybrid sleep and suspend-then-hibernate, so logind
    does not act on the lid and the sleep keys. Asserts that nothing defined outside nixpkgs hangs off a sleep target,
    where it would never run: a unit's wantedBy, requiredBy or upheldBy, a sleep target's wants, requires or upholds, a
    systemd/system-sleep script or resumeCommands. nixpkgs' own sleep hooks (thinkfan's on a ThinkPad) are not counted,
    nor are [Install] sections of systemd.packages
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
