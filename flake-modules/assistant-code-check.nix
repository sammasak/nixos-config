{ config, lib, ... }:
let
  acer = config.flake.nixosConfigurations.acer-swift;
  test =
    seed:
    import ../tests/assistant-code-vm.nix {
      inherit seed;
      acerPkgs = acer.pkgs;
    };
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        assistant-code-vm = test { };
        assistant-code-vm-network-seed = pkgs.testers.testBuildFailure' {
          name = "assistant-code-vm-network-seed";
          drv =
            (test {
              systemd.services =
                lib.genAttrs
                  [
                    "assistant-jupyter"
                    "assistant-jupyter-proxy"
                  ]
                  (_: {
                    serviceConfig.PrivateNetwork = lib.mkForce false;
                  });
            }).config.rawTestDerivation;
          expectedBuilderLogEntries = [
            "assistant-code-vm: the kernel reached a service or a path outside its sandbox"
          ];
        };
      };
    };
}
