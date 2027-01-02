{ lib, ... }:
let
  rules = import ../modules/homelab/monitoring/rules/factory.nix { inherit lib; };
  lint = import ../modules/homelab/monitoring/dashboards/factory-throughput-lint.nix {
    inherit lib;
    inherit (rules) alertNames;
  };
  real = import ../modules/homelab/monitoring/dashboards/factory-throughput.nix { inherit lib; };
  panel = title: description: legend: {
    type = "timeseries";
    inherit title description;
    targets = [ { legendFormat = legend; } ];
    fieldConfig.defaults.thresholds.steps = [ { value = null; } ];
  };
  seed =
    panels:
    lint {
      uid = "seed";
      inherit panels;
    };
  seeds = {
    no-line = {
      problems = seed [ (panel "bare" "Tokens over time." "{{role}}") ];
      reason = "seed: bare: no limit line and no \"no alert\" in its description";
    };
    unknown-alert = {
      problems = seed [ (panel "ghost" "FactoryNoSuchAlert fires here." "Alert: FactoryNoSuchAlert") ];
      reason = "seed: ghost: its description names FactoryNoSuchAlert, which no factory rule defines";
    };
    unnamed-alert = {
      problems = seed [ (panel "quiet" "The red line, no alert named." "Alert: FactoryStateOverLimit") ];
      reason = "seed: quiet: its line for FactoryStateOverLimit is not named in its description";
    };
  };
  caught = lib.filterAttrs (_: s: s.problems != [ s.reason ]) seeds;
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        factory-throughput =
          assert lib.assertMsg (lint real == [ ]) (lib.concatStringsSep "\n" (lint real));
          assert lib.assertMsg (caught == { })
            "factory-throughput: seeds not caught as expected: ${
              lib.concatStringsSep ", " (
                lib.mapAttrsToList (n: s: "${n} gave ${builtins.toJSON s.problems}") caught
              )
            }";
          pkgs.runCommand "factory-throughput" { } "touch $out";
      };
    };
}
