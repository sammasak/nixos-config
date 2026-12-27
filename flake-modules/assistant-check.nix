{ config, lib, ... }:
let
  acer = config.flake.nixosConfigurations.acer-swift;
  test =
    seed:
    import ../tests/assistant-vm.nix {
      inherit seed;
      acerPkgs = acer.pkgs;
    };
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        assistant-vm = test { };
        assistant-vm-seed = pkgs.testers.testBuildFailure' {
          name = "assistant-vm-seed";
          drv =
            (test {
              systemd.services.assistant.serviceConfig.StateDirectory = lib.mkForce "open-webui";
            }).config.rawTestDerivation;
          expectedBuilderLogEntries = [ "assistant-vm: retired path or wrong unit paths" ];
        };
      };
    };
}
