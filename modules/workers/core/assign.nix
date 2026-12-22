{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.services.devEnvironments;
in
{
  config = lib.mkIf (cfg.instances != { }) {
    environment.systemPackages = [ (pkgs.callPackage ../../../pkgs/worker-assign/package.nix { }) ];
    environment.etc."worker-assign.json".text = builtins.toJSON {
      inherit (cfg) stateDir;
      slots = lib.attrNames cfg.instances;
      lockDir = "/run/worker-assign";
    };
  };
}
