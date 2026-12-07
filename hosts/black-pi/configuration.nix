{ config, ... }:
{
  imports = [
    ./hardware-configuration.nix

    # Directly, not via the laptop role (Intel-only settings). No wifi-selfheal:
    # wlan0 is the secondary NIC here, end0 carries the LAN.
    ../../modules/core/wifi.nix

    ../../modules/hardware/pi-sd-image.nix

    ../../modules/homelab/monitoring/prometheus.nix
    ../../modules/homelab/monitoring/alertmanager.nix
    ../../modules/homelab/monitoring/grafana.nix
    ../../modules/homelab/monitoring/node-exporter.nix
    ../../modules/homelab/loki.nix
    ../../modules/homelab/journal-collector.nix
  ];

  homelab = {
    monitoring.server.enable = true;
    # Unauthenticated: the journal collectors and pi-offload push to it.
    loki = {
      enable = true;
      listenAddress = config.sam.fleet.hosts.black-pi.address;
      ruler.enable = true;
    };
    # Its collector ships to Loki on its own LAN address, which the kernel delivers on lo, always accepted, so sam.fleet.listeners.loki.from omits it.
    journalCollector.enable = true;
  };

  nix.settings.trusted-public-keys = [ config.sam.fleet.hosts.msi-ms7758.storeCacheKey ];

  sam = {
    profile = {
      username = "lukas";
      hostname = "black-pi";
      devTools = false;
    };
    hardware.piSdImage.enable = true;
    hostSecrets.enable = true;
  };
}
