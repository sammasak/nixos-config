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

  boot.kernelPatches = [
    {
      name = "cpu-idle-overlap-96a494c9";
      patch = ../../pkgs/patches/linux-cpu-accounting/idle-overlap.patch;
    }
    {
      name = "cpu-idle-warning-b327e636";
      patch = ../../pkgs/patches/linux-cpu-accounting/idle-warning.patch;
    }
  ];
  assertions = [
    {
      assertion = config.boot.kernelPackages.kernel.version == "7.2.10";
      message = "black-pi: recheck/remove the CPU accounting backports when changing kernel 7.2.10 (#601).";
    }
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
