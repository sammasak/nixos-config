{ config, lib, ... }:
let
  acer = config.flake.nixosConfigurations.acer-swift;
  test =
    pkgs: seed:
    import ../tests/assistant-vm.nix {
      inherit pkgs seed;
      acerPkgs = acer.pkgs;
    };
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        assistant-vm = test pkgs { };
        assistant-vm-seed = pkgs.testers.testBuildFailure' {
          name = "assistant-vm-seed";
          drv = test pkgs {
            systemd.services.assistant.serviceConfig.StateDirectory = lib.mkForce "open-webui";
          };
          expectedBuilderLogEntries = [ "assistant-vm: retired path or wrong unit paths" ];
        };
      };
    };
}
