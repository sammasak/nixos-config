{ config, lib, ... }:
let
  acer = config.flake.nixosConfigurations.acer-swift;
  test =
    seed:
    import ../tests/assistant-machines-vm.nix {
      inherit seed;
      acerPkgs = acer.pkgs;
    };
  seeded = name: module: message: {
    inherit name;
    drv =
      (test {
        imports = [ module ];
        assertions = lib.mkForce [ ];
      }).config.rawTestDerivation;
    expectedBuilderLogEntries = [ message ];
  };
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        assistant-machines-vm = test { };
        assistant-machines-vm-from-seed = pkgs.testers.testBuildFailure' (
          seeded "assistant-machines-vm-from-seed" (
            { config, pkgs, ... }:
            {
              users.users.open-terminal.openssh.authorizedKeys.keys = lib.mkForce [
                ''restrict,command="${lib.getExe pkgs.open-terminal} bridge /run/open-terminal/ot.sock" ${config.homelab.openTerminal.callerKey}''
              ];
            }
          ) "assistant-machines-vm: a host outside the from list reached the shell"
        );
        assistant-machines-vm-sandbox-seed = pkgs.testers.testBuildFailure' (
          seeded "assistant-machines-vm-sandbox-seed" {
            systemd.services.open-terminal.serviceConfig.InaccessiblePaths = lib.mkForce [ ];
          } "assistant-machines-vm: the shell read a secret or another service's state"
        );
      };
    };
}
