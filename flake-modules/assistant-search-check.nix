{ config, lib, ... }:
let
  acer = config.flake.nixosConfigurations.acer-swift;
  test =
    seed:
    import ../tests/assistant-search-vm.nix {
      inherit seed;
      acerPkgs = acer.pkgs;
    };
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        assistant-search-vm = test { };
        assistant-search-vm-seed = pkgs.testers.testBuildFailure' {
          name = "assistant-search-vm-seed";
          drv =
            (test { services.searx.settings.search.formats = lib.mkForce [ "html" ]; })
            .config.rawTestDerivation;
          expectedBuilderLogEntries = [ "assistant-search-vm: SearXNG does not answer format=json" ];
        };
        assistant-search-vm-engines-seed = pkgs.testers.testBuildFailure' {
          name = "assistant-search-vm-engines-seed";
          drv =
            (test {
              services.searx.settings.engines = lib.mkAfter [
                {
                  name = "seznam";
                  disabled = true;
                }
                {
                  name = "mwmbl";
                  disabled = true;
                }
              ];
            }).config.rawTestDerivation;
          expectedBuilderLogEntries = [
            "assistant-search-vm: the enabled general engines are not exactly the declared three"
          ];
        };
      };
    };
}
