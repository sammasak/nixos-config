{ config, ... }:
{
  imports = [
    ./hardware-configuration.nix

    # Directly, not via the laptop role (Intel-only settings). No wifi-selfheal:
    # wlan0 is the secondary NIC here, end0 carries the LAN.
    ../../modules/core/wifi.nix

    ../../modules/hardware/pi-sd-image.nix

    # alloy-otlp, the fleet's OTLP intake, runs on acer
    ../../modules/homelab/monitoring/prometheus.nix
    ../../modules/homelab/monitoring/alertmanager.nix
    ../../modules/homelab/monitoring/grafana.nix
    ../../modules/homelab/monitoring/node-exporter.nix
    ../../modules/homelab/loki.nix
    ../../modules/homelab/journal-collector.nix
  ];

  homelab = {
    monitoring.server.enable = true;
    # Unauthenticated: the journal collectors and pi-offload push, Grafana here reads on loopback.
    loki = {
      enable = true;
      listenAddress = config.sam.fleet.hosts.black-pi.address;
      ruler.enable = true;
    };
    # to its own LAN address, which the kernel delivers on lo (always accepted), so sam.fleet.loki.from leaves it out
    journalCollector.enable = true;
  };

  sam.profile = {
    username = "lukas";
    hostname = "black-pi";
    devTools = false;
  };
  sam.hostSecrets.enable = true;

  # The 29 GB SD card also holds the observability volumes.
  nix.settings.max-free = 8 * 1024 * 1024 * 1024;
  services.journald.settings.Journal.SystemMaxUse = "200M";

  # nodejs/neovim/herdr build on the Pi (aarch64 cache misses); 4x4 threads OOM it.
  nix.settings.cores = 2;
}
