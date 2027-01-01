# sam.rfLab.enable outside role rf-lab fails evaluation; modules/rf-lab imported off leaves the toplevel unchanged (pkgs/flake-check's same-toplevel).
{ config, lib, ... }:
let
  host = config.flake.nixosConfigurations.acer-swift;
  extend = modules: (host.extendModules { inherit modules; }).config;
  failed = config.flake.nixosConfigurations.lenovo._module.args.failedAssertions;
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
          pkgs.writeText "rf-lab-boundary" "ok";
        rf-lab-boundary-off =
          assert lib.assertMsg (failed importedOff == [ ])
            "rf-lab-boundary-off: modules/rf-lab with sam.rfLab off fails: ${builtins.toJSON (failed importedOff)}";
          pkgs.writeText "rf-lab-boundary-off" "same-toplevel acer-swift ${builtins.unsafeDiscardStringContext importedOff.system.build.toplevel.outPath}\n";
      };
    };
}
