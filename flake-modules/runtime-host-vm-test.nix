{
  config,
  lib,
  fleetModules,
  ...
}:
{
  perSystem =
    { pkgs, system, ... }:
    let
      vmTests = {
        runtime-host-role-vm = import ../tests/runtime-host-role-vm.nix {
          inherit pkgs fleetModules;
          inherit (config.configurations.nixos.msi-ms7758) roles;
          roleModules = with config.flake.modules.nixos; [
            role-base
            role-runtime-host
          ];
        };
      };
    in
    lib.optionalAttrs (system == "x86_64-linux") {
      checks = vmTests;
    };
}
