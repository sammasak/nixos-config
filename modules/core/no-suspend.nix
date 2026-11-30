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
  unitNames =
    v:
    if
      lib.elem (v._type or null) [
        "if"
        "override"
      ]
    then
      unitNames v.content
    else if v._type or null == "merge" then
      lib.concatMap unitNames v.contents
    else
      lib.attrNames v;
  ownUnits = lib.unique (
    lib.concatMap (d: unitNames d.value) (
      lib.filter (
        d: !lib.hasPrefix "${modulesPath}/" d.file
      ) options.systemd.services.definitionsWithLocations
    )
  );
  hooked = lib.filter (
    name:
    let
      unit = config.systemd.services.${name} or null;
    in
    unit != null && lib.any (t: lib.elem t sleepTargets) (unit.wantedBy ++ unit.requiredBy)
  ) ownUnits;
in
{
  options.sam.noSuspend.enable = lib.mkEnableOption "refusing every suspend and hibernate, the lid's included";

  config = lib.mkIf config.sam.noSuspend.enable {
    systemd.sleep.settings.Sleep = {
      AllowSuspend = false;
      AllowHibernation = false;
      AllowHybridSleep = false;
      AllowSuspendThenHibernate = false;
    };

    assertions = [
      {
        assertion = hooked == [ ];
        message = "sam.noSuspend: this host never sleeps, so units started by a sleep target never run: ${lib.concatStringsSep ", " hooked}.";
      }
    ];
  };
}
