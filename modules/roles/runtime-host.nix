# Headless worker host: runs the ephemeral nspawn workers (modules/workers),
# unthemed, and with maintenance that stays out of a boot.
{ config, lib, ... }:
let
  desktop = config.sam.desktop.enable;
in
{
  sam = {
    # Delivers nix_access_token, and claude_oauth_token when the host has devTools or a claude worker.
    hostSecrets.enable = true;

    # What an environment builds here, the other hosts download (modules/core/store-cache.nix).
    storeCache.enable = true;

    cliTools.nixAudit.enable = true;
    noSuspend.enable = true;
    hangWatchdog.enable = true;

    # The relay and environments' telemetry only: host sessions keep their Claude settings (docs/native-otel-canary.md).
    claude.telemetry.enable = false;

    # lenovo's native ntfy on its LAN port, not the public name: pages must not need acer's Caddy.
    workers.ntfyUrl = lib.mkDefault config.sam.fleet.pageUrl;
  };

  # An agent that is talked into it reaches the internet, not the LAN or this host (DNS excepted).
  services.devEnvironments.blockedNetworks = [
    "10.0.0.0/8"
    "172.16.0.0/12"
    "192.168.0.0/16"
    "169.254.0.0/16"
  ];

  nix = {
    settings = {
      max-jobs = lib.mkDefault 2;
      cores = lib.mkDefault 2;
      min-free = lib.mkDefault (15 * 1024 * 1024 * 1024);
      max-free = lib.mkDefault (40 * 1024 * 1024 * 1024);
    };

    # No catch-up run at boot, while the services and workers start.
    gc.persistent = false;
    optimise.persistent = false;
  };

  systemd = {
    # Without this unit time-sync.target is reached on an unsynchronised clock and a reset RTC fires every calendar timer when NTP steps it.
    additionalUpstreamSystemUnits = [ "systemd-time-wait-sync.service" ];

    services = {
      systemd-time-wait-sync.wantedBy = [ "sysinit.target" ];
      # A guest may override max-jobs and cores per build, so CPUQuota holds the max-jobs x cores bound; MemoryMax fails a build, never the host's services.
      nix-daemon.serviceConfig = {
        MemoryHigh = lib.mkDefault "4G";
        MemoryMax = lib.mkDefault "6G";
        CPUQuota = "${toString (config.nix.settings.max-jobs * config.nix.settings.cores * 100)}%";
      };
      nix-optimise.after = [ "nix-gc.service" ];
    };

    tmpfiles.rules = [
      "R /nix/var/nix/gcroots/store-upload"
      "R /var/lib/store-upload"
    ];
  };

  # NetworkManager.conf is its restart trigger and a restart drops wifi: keep it, sysctl and modules-load the same with zero or more environments (modules/workers/core.nix).
  networking = {
    nat.enable = true;
    networkmanager.unmanaged = [ "interface-name:ve-*" ];
  };
  boot.enableContainers = true;

  assertions =
    let
      found =
        lib.optional config.stylix.enable "Stylix"
        ++ lib.optional (
          config.home-manager.users.${config.sam.profile.username} ? stylix
        ) "Home Manager Stylix"
        ++ lib.optional config.services.displayManager.enable "a display manager"
        ++ lib.optional config.services.xserver.enable "an X server";
    in
    [
      {
        assertion = desktop || found == [ ];
        message = "role runtime-host: the default boot is headless; Stylix, a display manager or an X server belong in a desktop specialisation (sam.desktop.enable); found: ${lib.concatStringsSep ", " found}.";
      }
    ];
}
