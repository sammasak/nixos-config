{ config, lib, ... }:
let
  acer = config.flake.nixosConfigurations.acer-swift;
  test =
    seed:
    import ../tests/assistant-prometheus-vm.nix {
      inherit seed;
      acerPkgs = acer.pkgs;
    };
  seeded = name: seed: message: {
    inherit name;
    drv = (test seed).config.rawTestDerivation;
    expectedBuilderLogEntries = [ message ];
  };
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        assistant-prometheus-vm = test { };
        assistant-prometheus-vm-range-seed = pkgs.testers.testBuildFailure' (
          seeded "assistant-prometheus-vm-range-seed" {
            services.webhook.hooks.prometheus-range.trigger-rule = lib.mkForce {
              and = [ ];
            };
          } "assistant-prometheus-vm: a range over the bound answered"
        );
        assistant-prometheus-vm-method-seed = pkgs.testers.testBuildFailure' (
          seeded "assistant-prometheus-vm-method-seed" {
            services.webhook.hooks.prometheus-range.http-methods = lib.mkForce [ ];
          } "assistant-prometheus-vm: POST answered"
        );
      };
    };
}
