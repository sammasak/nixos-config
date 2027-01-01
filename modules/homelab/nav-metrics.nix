# The navigation collector (scripts/nav-metrics.py, docs/shipping.md) on each devTools host: hourly it reads the
# owner's Claude Code transcripts on this host, read-only and offline, and leaves counts for this host's node-exporter;
# on a host with dev environments a unit per declared instance does the same for its home, labelled worker.
{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.homelab.navMetrics;
  dir = "/var/lib/nav-metrics";
  user = config.sam.profile.username;
  envs =
    config.services.devEnvironments
      or (throw "${config.networking.hostName}: services.devEnvironments is not declared (modules/workers, in every host's fleetModules); modules/homelab/nav-metrics.nix reads it");
  guests = lib.attrNames envs.instances;
  guestDir = "/var/lib/nav-metrics-guests";
  collector =
    args:
    lib.escapeShellArgs (
      [
        (lib.getExe (pkgs.callPackage ../../pkgs/prom-textfile/package.nix { }))
        "-I"
        "${../../scripts/nav-metrics.py}"
      ]
      ++ args
    );
  sandboxed = {
    Type = "oneshot";
    StateDirectoryMode = "0755";
    # above the script's own 240 s deadline
    TimeoutStartSec = 300;
    Nice = 10;
    ProtectSystem = "strict";
    PrivateTmp = true;
    PrivateNetwork = true;
    NoNewPrivileges = true;
  };
  timer = onCalendar: {
    wantedBy = [ "timers.target" ];
    timerConfig = {
      OnCalendar = onCalendar;
      Persistent = true;
    };
  };
in
{
  imports = [ ./monitoring/node-exporter.nix ];

  options.homelab.navMetrics.enable =
    lib.mkEnableOption "the navigation collector over the owner's Claude Code transcripts"
    // {
      default = true;
    };

  config = lib.mkIf cfg.enable {
    services.prometheus.exporters.node.extraFlags = [
      "--collector.textfile.directory=${dir}"
    ]
    ++ lib.optional (guests != [ ]) "--collector.textfile.directory=${guestDir}";
    systemd = {
      # a missing directory is a textfile scrape error (NodeTextFileCollectorScrapeError) until the first run makes it.
      # A removed instance's file ages out by its mtime: node-exporter's reads keep its atime fresh.
      tmpfiles.rules = [
        "d ${dir} 0755 ${user} - -"
      ]
      ++ lib.optional (guests != [ ]) "d ${guestDir} 0755 root root m:2d";

      services.nav-metrics = {
        description = "Navigation metrics from the owner's Claude Code transcripts, for node-exporter";
        environment.HOME = "/home/${user}";
        serviceConfig = sandboxed // {
          User = user;
          ExecStart = collector [
            "--out"
            "${dir}/nav.prom"
          ];
          StateDirectory = "nav-metrics";
          # 24 MB peak, page cache included (the script drops it behind its reads), flat from lenovo's day to a 500 MB
          # synthetic one; counted in lenovo's sam.memory budget
          MemoryMax = "48M";
          # an empty /home with the transcripts alone bound in, read-only; "-": a host without them yet still starts
          ProtectHome = "tmpfs";
          BindReadOnlyPaths = [ "-/home/${user}/.claude/projects" ];
        };
      };
      # The guest controls its home: the script opens nothing through a link and nothing but a regular file, and the
      # worker label is the declared name. One process, file and MemoryMax per guest: a guest whose transcripts kill or
      # stall its run stales its own series alone.
      services."nav-metrics-guest@" = lib.mkIf (guests != [ ]) {
        description = "Navigation metrics from dev-environment guest %i's Claude Code transcripts, for node-exporter";
        serviceConfig = sandboxed // {
          ExecStart = collector [
            "--out"
            "${guestDir}/nav-guest-%i.prom"
            "--state-dir"
            envs.stateDir
            "--home"
            envs.paths.home
            "--worker"
            "%i"
          ];
          StateDirectory = "nav-metrics-guests";
          # 27 MB peak on a real 226 MB day, 50 MB with every per-session state at the script's caps plus lines just
          # under its LINE_MAX
          MemoryMax = "64M";
          # root, not DynamicUser: node-exporter cannot read a dynamic user's state in the 0700 /var/lib/private. It
          # reads the 0700 instance dirs and homes by CAP_DAC_READ_SEARCH alone and writes only its own dir.
          CapabilityBoundingSet = "CAP_DAC_READ_SEARCH";
          ProtectHome = true;
          # a device node a guest root made opens EPERM before any driver code runs
          PrivateDevices = true;
        };
      };
      timers = {
        nav-metrics = timer "*:23";
      }
      // lib.genAttrs (map (n: "nav-metrics-guest@${n}") guests) (_: timer "*:38");
    };

    assertions = [
      {
        assertion = config.sam.profile.devTools;
        message = "homelab.navMetrics: it reads the owner's agent transcripts, which only a devTools host has; import it there alone, or set homelab.navMetrics.enable = false.";
      }
    ];
  };
}
