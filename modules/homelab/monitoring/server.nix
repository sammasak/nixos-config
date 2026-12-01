{ lib, ... }:
{
  options.homelab.monitoring.server = {
    enable = lib.mkEnableOption "the fleet's Prometheus, Alertmanager and Grafana on this host";
    scrapeConfigs = lib.mkOption {
      type = lib.types.listOf (lib.types.attrsOf lib.types.anything);
      default = [ ];
      internal = true;
      description = "Scrape jobs another monitoring module adds; prometheus.nix appends them to its configText, which services.prometheus.scrapeConfigs never reaches.";
    };
  };
}
