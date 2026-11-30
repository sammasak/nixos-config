# The shipping rules as black-pi's Prometheus loads them (modules/homelab/monitoring/rules/shipping.nix from the policy file): every metric they,
# the Shipping dashboard and the policy name is emitted or recorded (scripts/shipping-names.py), and a seeded unknown
# name in a rule and in a panel fails it; promtool runs the cases in modules/homelab/monitoring/rules/tests/shipping/,
# whose inputs and times are sized from the policy values pinned below.
{ config, lib, ... }:
let
  inherit (config.flake.nixosConfigurations) black-pi;
  policy = lib.importJSON ../modules/homelab/monitoring/shipping-policy.json;
  collector = black-pi.config.sam.fleet.deployer;
  # the same file black-pi's Prometheus loads (asserted below), rebuilt here: its path there carries no context
  rules = builtins.toFile "shipping.yaml" (
    builtins.toJSON (
      import ../modules/homelab/monitoring/rules/shipping.nix {
        inherit lib policy;
        collectorNode = collector;
      }
    )
  );
  loaded =
    (builtins.fromJSON (
      builtins.unsafeDiscardStringContext black-pi.config.services.prometheus.configText
    )).rule_files;
  # what the cases are sized for: a tuning PR that changes one resizes its cases in the same PR
  sizedFor = {
    DeployRolledBack = {
      forMinutes = 0;
      max = 0;
    };
    EscapeFound = {
      forMinutes = 0;
      max = 0;
    };
    GateFailRateHigh = {
      forMinutes = 30;
      lastRuns = 20;
      maxRatio = 0.3;
    };
    HostBehindMain = {
      maxHours = 24;
      upHours = 6;
    };
    LeadTimeFallbacksHigh = {
      forMinutes = 45;
      maxRatio = 0.5;
    };
    OpenIssuesUntouched = {
      forMinutes = 30;
      max = 0;
    };
    RetroDueGateSlower = {
      factor = 1.5;
      forMinutes = 120;
    };
    RetroDueStepFailsRepeat = {
      forMinutes = 30;
      lastRuns = 20;
      minFailures = 3;
      newFailureHours = 24;
    };
    ScheduledGateOverdue = {
      forMinutes = 30;
      hours = 18;
    };
    ScheduledGateRed.forMinutes = 5;
    ShippingCollectorStale = {
      forMinutes = 30;
      minAuthenticated = 1;
    };
  };
  resized = lib.flatten (
    lib.mapAttrsToList (
      alert:
      lib.mapAttrsToList (
        key: value:
        lib.optional (policy.alerts.${alert}.${key}.value != value)
          "alerts.${alert}.${key} is ${
            builtins.toJSON policy.alerts.${alert}.${key}.value
          }, not ${builtins.toJSON value}"
      )
    ) sizedFor
  );
in
{
  perSystem =
    { system, pkgs, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        shipping-rules =
          assert lib.assertMsg (lib.elem (builtins.unsafeDiscardStringContext rules) loaded)
            "shipping-check: black-pi's Prometheus does not load ${rules}; modules/homelab/monitoring/rules/shipping.nix is called differently there";
          assert lib.assertMsg (resized == [ ])
            "shipping-check: ${lib.concatStringsSep "; " resized} in shipping-policy.json; resize the cases in modules/homelab/monitoring/rules/tests/shipping/ and sizedFor together";
          assert lib.assertMsg (collector == "lenovo-21CB001PMX")
            "shipping-check: the shipping collector is ${collector}; the cases in modules/homelab/monitoring/rules/tests/shipping/ name lenovo-21CB001PMX";
          pkgs.runCommand "shipping-rules"
            {
              nativeBuildInputs = [
                pkgs.prometheus.cli
                pkgs.python3
                pkgs.jq
              ];
            }
            ''
              names=${../scripts/shipping-names.py}
              dash=${../modules/homelab/monitoring/dashboards/shipping.json}
              pol=${../modules/homelab/monitoring/shipping-policy.json}
              python3 -I ${../scripts/shipping-metrics.py} --list > emitted
              # the scheduled gate's textfile on acer (modules/homelab/scheduled-gate.nix)
              python3 -I ${../pkgs/scheduled-gate/scheduled_gate.py} --list >> emitted
              python3 -I $names emitted ${rules} $dash $pol
              jq '.groups[0].rules += [{record: "seeded", expr: "shipping_seeded_unknown > 1"}]' ${rules} > seeded-rule.json
              if python3 -I $names emitted seeded-rule.json $dash $pol; then echo "a rule naming an unknown metric passed" >&2; exit 1; fi
              jq '.panels[1].targets[0].expr = "shipping_seeded_unknown"' $dash > seeded-panel.json
              if python3 -I $names emitted ${rules} seeded-panel.json $pol; then echo "a panel naming an unknown metric passed" >&2; exit 1; fi
              # the rule files the cases name, two directories above them: with and without the annotations
              mkdir -p rules/tests
              cp -r ${../modules/homelab/monitoring/rules/tests/shipping} rules/tests/shipping
              cd rules
              cp ${rules} shipping.yaml
              jq '.groups[].rules[] |= del(.annotations)' ${rules} > shipping-unannotated.yaml
              cd tests/shipping
              promtool test rules alerts.yaml annotations.yaml
              touch $out
            '';
      };
    };
}
