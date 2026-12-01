{ lib, ... }:
{
  options.homelab.monitoring.server.enable =
    lib.mkEnableOption "the fleet's Prometheus, Alertmanager and Grafana on this host";
}
