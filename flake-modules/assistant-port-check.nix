{ config, lib, ... }:
let
  acer = config.flake.nixosConfigurations.acer-swift;
  test =
    seed:
    import ../tests/assistant-port-vm.nix {
      inherit seed;
      acerPkgs = acer.pkgs;
    };
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        assistant-port-vm = test { };
        assistant-port-vm-seed = pkgs.testers.testBuildFailure' {
          name = "assistant-port-vm-seed";
          drv =
            (test { systemd.services.assistant-port-firewall.enable = lib.mkForce false; })
            .config.rawTestDerivation;
          expectedBuilderLogEntries = [ "assistant-port-vm: a non-caddy user reached the port" ];
        };
      };
    };
}
