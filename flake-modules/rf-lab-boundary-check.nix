# sam.rfLab.enable outside role rf-lab fails evaluation; importing modules/rf-lab with it off leaves the toplevel unchanged.
{ config, lib, ... }:
let
  host = config.flake.nixosConfigurations.acer-swift;
  extend = modules: (host.extendModules { inherit modules; }).config;
  failed = c: map (a: a.message) (lib.filter (a: !a.assertion) c.assertions);
  enabled = extend [
    ../modules/rf-lab
    { sam.rfLab.enable = true; }
  ];
  importedOff = extend [
    ../modules/rf-lab
    {
      sam.rfLab = {
        netWatchdog.enable = true;
        ap.enable = true;
        bluetooth.enable = true;
      };
    }
  ];
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        rf-lab-boundary =
          assert lib.assertMsg (lib.any (lib.hasPrefix "sam.rfLab.enable needs role rf-lab") (failed enabled))
            "rf-lab-boundary: sam.rfLab.enable without role rf-lab evaluated: ${builtins.toJSON (failed enabled)}";
          assert lib.assertMsg (
            failed importedOff == [ ]
            && importedOff.system.build.toplevel.drvPath == host.config.system.build.toplevel.drvPath
          ) "rf-lab-boundary: modules/rf-lab with sam.rfLab off changed the host";
          pkgs.writeText "rf-lab-boundary" "ok";
      };
    };
}
