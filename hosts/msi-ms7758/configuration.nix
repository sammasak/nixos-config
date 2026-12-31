{ config, ... }:
{
  imports = [
    ./hardware-configuration.nix
    ../../modules/hardware/video/intel.nix
    ../../modules/hardware/windows-dual-boot.nix
    ../../modules/homelab/fleet-status.nix
    ../../modules/homelab/journal-collector.nix
    ../../modules/homelab/morning-gate.nix
    ../../modules/homelab/monitoring/node-exporter.nix
    ../../modules/homelab/herdr-metrics.nix
    ../../modules/homelab/nav-metrics.nix
    ../../modules/homelab/nixpkgs-weekly.nix
    ../../modules/homelab/shunt-metrics.nix
  ];

  homelab = {
    journalCollector.enable = true;
    morningGate.enable = true;
    nixpkgsWeekly.build.enable = true;
  };

  boot.binfmt.emulatedSystems = [ "aarch64-linux" ];

  # Picked in the boot menu to play at the machine; the default boot stays the headless worker.
  specialisation.gaming.configuration = {
    imports = [ ../../modules/specialisations/gaming.nix ];
    sam.gaming.streaming = false;
  };

  nix.settings = {
    max-jobs = 2;
    cores = 2;
  };
  systemd.services.nix-daemon.serviceConfig = {
    MemoryHigh = "4608M";
    MemoryMax = "5G";
    MemorySwapMax = "256M";
  };
  systemd.slices.environments.sliceConfig.CPUQuota = "200%";

  # ~2.8G of the RAM is the host's own: a 5G pool reserves 2G each for at most 2
  # (docs/nspawn-workers.md, Sizing).
  services.devEnvironments = {
    prefix = "msi";
    pool.memory = "5G";
    hostEgress = [ "anthropic" ];
  };

  sam = {
    profile = {
      username = "lukas";
      hostname = "msi-ms7758";
      nativeOtel = true;
    };
    hardware.windowsDualBoot.enable = true;
    workers.slots = 2;
    herdr.trustedDirs = map (d: "/home/${config.sam.profile.username}/${d}") [
      "nixos-config"
      ".cache/wt"
    ];
  };
}
