{ lib, ... }:
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        monitoring-baseline = import ../lib/python-check.nix { inherit lib pkgs; } "monitoring-baseline" {
          scripts.monitoring-baseline = [ ];
        };
      };
    };
}
