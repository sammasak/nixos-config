{ config, lib, ... }:
let
  pi = config.flake.nixosConfigurations.black-pi.config;
  acer = config.flake.nixosConfigurations.acer-swift.config;
  discard = builtins.unsafeDiscardStringContext;
  prom = builtins.fromJSON (discard pi.services.prometheus.configText);
in
{
  perSystem =
    {
      pkgs,
      system,
      self',
      ...
    }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        metric-inventory =
          pkgs.runCommand "metric-inventory"
            {
              nativeBuildInputs = [ (pkgs.python3.withPackages (ps: [ ps.pyyaml ])) ];
              dashboards = builtins.toJSON pi.homelab.grafana.dashboards;
              otlp = builtins.toJSON acer.homelab.alloyOtlp.metrics;
              promConfig = pi.services.prometheus.configText;
              passAsFile = [
                "dashboards"
                "otlp"
                "promConfig"
              ];
            }
            ''
              mkdir $out
              python3 -I ${../scripts/metric-inventory.py} ${self'.checks.grafana-dashboards}/exported "$dashboardsPath" \
                "$otlpPath" ${../modules/homelab/monitoring/unused-metrics.txt} unused ${toString prom.rule_files}
              grep . unused | sort -u > $out/unused
            '';
      };
    };
}
