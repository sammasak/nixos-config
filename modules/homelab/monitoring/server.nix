{ lib, ... }:
let
  inherit (lib) mkOption types;
  optional =
    type: description:
    mkOption {
      type = types.nullOr type;
      default = null;
      inherit description;
    };
  relabel =
    description:
    optional (types.listOf (
      types.submodule {
        options = {
          source_labels = optional (types.listOf types.str) "Labels whose values, joined, regex matches.";
          target_label = optional types.str "The label a replace writes.";
          regex = optional types.str "The regular expression matched against source_labels.";
          replacement = optional types.str "The value a replace writes to target_label.";
          action = optional (types.enum [
            "replace"
            "keep"
            "drop"
          ]) "replace, keep or drop; null: Prometheus's replace.";
        };
      }
    )) description;
in
{
  options.homelab.monitoring.server = {
    enable = lib.mkEnableOption "the fleet's Prometheus, Alertmanager and Grafana on this host";
    scrapeConfigs = mkOption {
      type = types.listOf (
        types.submodule {
          options = {
            job_name = mkOption {
              type = types.str;
              description = "The job label of every series the job scrapes.";
            };
            scrape_interval = optional types.str "How often it scrapes; null: the global 30s.";
            scrape_timeout = optional types.str "Its scrape timeout; null: Prometheus's default.";
            metrics_path = optional types.str "The path it scrapes; null: /metrics.";
            sample_limit = optional types.ints.positive "Series per scrape above which the scrape fails; null: none.";
            relabel_configs = relabel "Relabelling of each target before the scrape.";
            metric_relabel_configs = relabel "Relabelling of each scraped series before it is stored.";
            static_configs = mkOption {
              description = "The job's targets, each group with its labels.";
              type = types.listOf (
                types.submodule {
                  options = {
                    targets = mkOption {
                      type = types.listOf types.str;
                      description = "host:port addresses (or URLs, for a probe job).";
                    };
                    labels = optional (types.attrsOf types.str) "Labels added to each target's series.";
                  };
                }
              );
            };
          };
        }
      );
      default = [ ];
      description = "Prometheus's scrape jobs, rendered into its configText (prometheus.nix), which services.prometheus.scrapeConfigs never reaches. Static targets and these keys only: rules/upstream/prometheus.yaml leaves out the service-discovery and target, label and body-size limit alerts, so a key beyond these needs them back first.";
    };
  };
}
