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
  entries =
    v: if lib.isList v then lib.listToAttrs (lib.imap0 (i: lib.nameValuePair (toString i)) v) else v;
  definedOutsideNixpkgs =
    opt:
    lib.concatMap (
      d:
      lib.concatLists (
        lib.mapAttrsToList (
          key: value:
          let
            merged = lib.modules.mergeDefinitions (opt.loc ++ [ key ]) opt.type.nestedTypes.elemType [
              {
                inherit (d) file;
                inherit value;
              }
            ];
          in
          lib.optional merged.isDefined {
            inherit key;
            value = merged.mergedValue;
          }
        ) (entries d.value)
      )
    ) (outsideNixpkgs opt.definitionsWithLocations);
  hookedBy =
    unit:
    lib.concatMap (e: unit.${e} or [ ]) [
      "wantedBy"
      "requiredBy"
      "upheldBy"
    ];
  hooking =
    unit:
    lib.concatMap (e: unit.${e} or [ ]) [
      "wants"
      "requires"
      "upholds"
    ];
  hooksSleep =
    u:
    lib.any (t: lib.elem t sleepTargets) (hookedBy u.value)
    || (lib.elem u.name sleepTargets && hooking u.value != [ ]);
  named =
    opt: nameOf:
    map (e: {
      name = nameOf e;
      inherit (e) value;
    }) (definedOutsideNixpkgs opt);
  units =
    named options.systemd.units (e: e.key)
    ++ lib.concatMap (kind: named options.systemd."${kind}s" (e: "${e.key}.${kind}")) [
      "service"
      "socket"
      "timer"
      "path"
      "target"
      "slice"
    ]
    ++ lib.concatMap (opt: named opt (e: "the mount on ${e.value.where}")) [
      options.systemd.mounts
      options.systemd.automounts
    ];
  linkedEtc = lib.filter (key: config.environment.etc.${key}.enable or false) (
    lib.unique (
      lib.concatMap (d: lib.attrNames d.value) (
        outsideNixpkgs options.environment.etc.definitionsWithLocations
      )
    )
  );
  sleepScripts = lib.filter (
    key:
    let
      target = config.environment.etc.${key}.target;
    in
    target == "systemd/system-sleep" || lib.hasPrefix "systemd/system-sleep/" target
  ) linkedEtc;
  resumeCommands = lib.filter (d: d.value != "") (
    outsideNixpkgs options.powerManagement.resumeCommands.definitionsWithLocations
  );
  dead =
    map (u: u.name) (
      lib.filter (u: hooksSleep u && config.systemd.units.${u.name}.enable or true) units
    )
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

    services.logind.settings.Login = {
      HandleLidSwitch = "ignore";
      HandleLidSwitchExternalPower = "ignore";
      HandleLidSwitchDocked = "ignore";
    };

    assertions = [
      {
        assertion = dead == [ ];
        message = "sam.noSuspend: this host never sleeps, so what a module outside nixpkgs hangs off a sleep target never runs (nixpkgs' own hooks are not counted): ${lib.concatStringsSep ", " dead}.";
      }
    ];
  };
}
