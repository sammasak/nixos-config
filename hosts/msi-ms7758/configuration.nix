{ config, ... }:
{
  imports = [
    ./hardware-configuration.nix
    ../../modules/hardware/video/intel.nix
    ../../modules/hardware/windows-dual-boot.nix
    ../../modules/homelab/journal-collector.nix
    ../../modules/homelab/monitoring/node-exporter.nix
    ../../modules/homelab/nav-metrics.nix
    ../../modules/homelab/shunt-metrics.nix
  ];

  homelab.journalCollector.enable = true;

  boot.binfmt.emulatedSystems = [ "aarch64-linux" ];

  # Picked in the boot menu to play at the machine; the default boot stays the headless worker.
  specialisation.gaming.configuration = {
    imports = [ ../../modules/specialisations/gaming.nix ];
    sam.gaming.streaming = false;
  };

  nix.settings.max-jobs = 3;

  # 15.9 GiB RAM, ~2.8G of it the host's own: a 10G pool reserves 2G each for at most 5, 3 recommended
  # (docs/nspawn-workers.md, Sizing). No ghHostsFile: msi's lukas has no gh login (git push works over the SSH key).
  services.devEnvironments = {
    prefix = "msi";
    pool.memory = "10G";
  };

  sam = {
    profile = {
      username = "lukas";
      hostname = "msi-ms7758";
      nativeOtel = true;
    };
    hardware.windowsDualBoot.enable = true;
    herdr.trustedDirs = map (d: "/home/${config.sam.profile.username}/${d}") [
      "nixos-config"
      ".cache/wt"
    ];
  };
}
