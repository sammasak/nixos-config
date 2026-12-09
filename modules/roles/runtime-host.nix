# Headless worker host: runs the ephemeral nspawn workers (modules/workers),
# unthemed, and with maintenance that stays out of a boot.
{ config, lib, ... }:
let
  desktop = config.sam.desktop.enable;
  cfg = config.sam.buildBudget;
  facts = config.sam.fleet.hosts.${config.networking.hostName};
  derived = facts.cpuThreads != null && facts.ramMiB != null;
  mib =
    v:
    let
      m = builtins.match "([0-9]+)([MG])" (toString v);
    in
    lib.toInt (builtins.elemAt m 0) * (if builtins.elemAt m 1 == "G" then 1024 else 1);
  poolMiB = mib config.services.devEnvironments.pool.memory;
  availableMiB = facts.ramMiB - cfg.hostReserveMiB - cfg.reservedMiB - cfg.ollamaMiB;
  cpuJobs = lib.max 2 (facts.cpuThreads * 3 / 4 / cfg.coresPerJob);
  jobs = lib.min cpuJobs (availableMiB / cfg.jobMiB);
  maxMiB = lib.min availableMiB (jobs * cfg.jobCeilingMiB);
  highMiB = maxMiB - cfg.highMarginMiB;
in
{
  imports = [ ./base.nix ];

  options.sam.buildBudget = {
    coresPerJob = lib.mkOption {
      type = lib.types.ints.positive;
      default = 2;
      description = "nix.settings.cores of the host daemon: the build threads of one derivation.";
    };
    jobMiB = lib.mkOption {
      type = lib.types.ints.positive;
      default = 1536;
      description = "Memory one concurrent derivation build is counted at; the jobs the host's memory carries.";
    };
    jobCeilingMiB = lib.mkOption {
      type = lib.types.ints.positive;
      default = 3072;
      description = "Most memory the daemon's MemoryMax grows by per job (the 6G of two jobs it had).";
    };
    highMarginMiB = lib.mkOption {
      type = lib.types.ints.positive;
      default = 512;
      description = "How far MemoryHigh sits below MemoryMax, so the daemon is throttled only near its ceiling.";
    };
    hostReserveMiB = lib.mkOption {
      type = lib.types.ints.positive;
      default = 2560;
      description = "RAM left to the host's own services and system (2.5G, as acer's assertion).";
    };
    ollamaMiB = lib.mkOption {
      type = lib.types.ints.unsigned;
      default = 0;
      description = "The MemoryMax of the host's ollama.service in MiB, as its host file sets it (read here, it would recurse through systemd.services).";
    };
    reservedMiB = lib.mkOption {
      type = lib.types.ints.unsigned;
      default = 0;
      description = "RAM pinned by other work the daemon must leave, on top of the host reserve and Ollama (Paddock on asus).";
    };
  };

  config = {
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
        max-jobs = if derived then jobs else 2;
        cores = if derived then cfg.coresPerJob else 2;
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
        nix-daemon.serviceConfig =
          if derived then
            {
              MemoryHigh = "${toString highMiB}M";
              MemoryMax = "${toString maxMiB}M";
              CPUQuota = "${toString (jobs * cfg.coresPerJob * 100)}%";
            }
          else
            {
              MemoryHigh = "4G";
              MemoryMax = "6G";
              CPUQuota = "400%";
            };
        nix-optimise.after = [ "nix-gc.service" ];
      };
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
          assertion = !derived || (jobs >= 2 && highMiB > 0);
          message = "role runtime-host: ${toString facts.ramMiB or 0}M of RAM less the host's ${toString cfg.hostReserveMiB}M, ${toString cfg.reservedMiB}M reserved and Ollama's ${toString cfg.ollamaMiB}M leaves ${toString availableMiB}M, under 2 nix jobs of ${toString cfg.jobMiB}M (sam.buildBudget; pool.memory ${toString poolMiB}M is a ceiling the daemon shares).";
        }
        {
          assertion = desktop || found == [ ];
          message = "role runtime-host: the default boot is headless; Stylix, a display manager or an X server belong in a desktop specialisation (sam.desktop.enable); found: ${lib.concatStringsSep ", " found}.";
        }
      ];
  };
}
