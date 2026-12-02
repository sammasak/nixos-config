{
  config,
  lib,
  pkgs,
  ...
}:
let
  inherit (lib) mkOption types;
  cfg = config.services.devEnvironments;
  recordsMetrics = "/run/dev-env-records-metrics";
  sessionMetrics = "/run/dev-env-sessions-metrics";
  recordsUnit = names: timeout: {
    Type = "oneshot";
    ExecStart = lib.escapeShellArgs (
      [
        (lib.getExe pkgs.python3)
        "-I"
        "${cfg.records.program}"
        "--state-dir"
        cfg.stateDir
        "--prefix"
        cfg.prefix
        "--url"
        "${cfg.records.url}/loki/api/v1/push"
        "--kinds"
        (lib.concatStringsSep "," cfg.records.kinds)
        "--fleet"
        (lib.concatStringsSep "," cfg.records.fleet)
      ]
      ++ names
    );
    TimeoutStartSec = timeout;
    DynamicUser = true;
    User = "dev-env-records";
    StateDirectory = "dev-env-records";
    StateDirectoryMode = "0700";
    AmbientCapabilities = [ "CAP_DAC_READ_SEARCH" ];
    CapabilityBoundingSet = [ "CAP_DAC_READ_SEARCH" ];
    NoNewPrivileges = true;
    ProtectSystem = "strict";
    ProtectHome = true;
    PrivateTmp = true;
    PrivateDevices = true;
    RestrictAddressFamilies = [
      "AF_INET"
      "AF_INET6"
      "AF_UNIX"
    ];
    IPAddressDeny = "any";
    IPAddressAllow = cfg.records.address;
    MemoryMax = "128M";
  };
  usageUnit =
    names:
    let
      u = recordsUnit names "25s";
    in
    u
    // {
      ExecStart =
        u.ExecStart
        + " "
        + lib.escapeShellArgs [
          "--usage"
          "--cgroup"
          cfg.paths.cgroup
          "--containers"
          "/etc/nixos-containers"
          "--metrics"
          "${recordsMetrics}/guest-usage.prom"
        ];
      SupplementaryGroups = [ "dev-env-records-metrics" ];
      ReadWritePaths = [ recordsMetrics ];
    };
in
{
  options.services.devEnvironments.records = mkOption {
    type = types.nullOr (
      types.submodule {
        options = {
          url = mkOption {
            type = types.str;
            description = "Loki's base URL, http://<address>:<port>.";
          };
          address = mkOption {
            type = types.str;
            description = "Loki's IP address, the only one the shipper may reach.";
          };
          kinds = mkOption {
            type = types.listOf (types.strMatching "[a-z][a-z-]*");
            description = "The record kinds shipped, as the `kind` label; a line of any other kind is dropped.";
          };
          usage = mkOption {
            type = types.nullOr (types.strMatching "[1-9][0-9]*(s|min)");
            default = null;
            description = "How often dev-env-usage pushes each running instance's container cgroup counters and system, as host-made kind=usage records, per task when joined to the coordinator's handoffs; null, never.";
          };
          program = mkOption {
            type = types.path;
            description = "The shipper, run as `python3 -I <program> --state-dir --prefix --url --kinds --fleet [--metrics] <name>...`.";
          };
          recorder = mkOption {
            type = types.package;
            description = "The platform-record package: the daily trash sweep reports itself with it, as `<recorder> trash-sweep seen= deleted= bytes= result=`, and the execution pool's lane wrappers record locks with it.";
          };
          fleet = mkOption {
            type = types.listOf (types.strMatching "[A-Za-z0-9][A-Za-z0-9-]*");
            description = "The fleet's hostnames: a guest line whose node= or owner= names one (or its flake attribute, the name before a dash) is dropped, so a guest cannot speak for a fleet host.";
          };
        };
      }
    );
    default = null;
    description = "Loki the host ships each guest's platform records to (the spool ~/.local/state/platform-records), every 5 minutes and before a home is trashed, labelled job=platform, kind and host=<prefix>-<name> by the host, never by the guest; null, not shipped.";
  };

  config = lib.mkMerge [
    (lib.mkIf (cfg.active && cfg.records != null) {
      systemd.services."dev-env-records@" = {
        description = "Ship developer environment %i's platform records to Loki";
        serviceConfig = recordsUnit [ "%i" ] "25s";
      };
      assertions =
        let
          fleet = map lib.toLower cfg.records.fleet;
          clash = lib.filter (n: lib.elem (lib.toLower "${cfg.prefix}-${n}") fleet) (
            lib.attrNames cfg.instances ++ cfg.retired
          );
        in
        [
          {
            assertion = clash == [ ];
            message = "services.devEnvironments: the record stream of ${
              lib.concatMapStringsSep ", " (n: "${cfg.prefix}-${n}") clash
            } would equal a fleet host's name (sam.fleet.hosts), so its guest's records would read as that host's; rename the instance or the prefix.";
          }
        ];
    })
    (lib.mkIf (cfg.instances != { } && cfg.records != null) {
      systemd = {
        services.dev-env-records = {
          description = "Ship the developer environments' platform records to Loki";
          serviceConfig =
            let
              u = recordsUnit (lib.attrNames cfg.instances) "2min";
            in
            u
            // {
              ExecStart =
                u.ExecStart
                + " "
                + lib.escapeShellArgs [
                  "--metrics"
                  "${recordsMetrics}/guest-records.prom"
                ];
              SupplementaryGroups = [ "dev-env-records-metrics" ];
              ReadWritePaths = [ recordsMetrics ];
            };
        };
        tmpfiles.rules = [ "d ${recordsMetrics} 0775 root dev-env-records-metrics -" ];
        timers.dev-env-records = {
          wantedBy = [ "timers.target" ];
          timerConfig = {
            OnCalendar = "*:0/5";
            Persistent = true;
          };
        };
      };
      users.groups.dev-env-records-metrics = { };
      services.prometheus.exporters.node.extraFlags = [
        "--collector.textfile.directory=${recordsMetrics}"
      ];
    })
    (lib.mkIf (cfg.running != [ ] && cfg.records != null && cfg.records.usage != null) {
      systemd.services.dev-env-usage = {
        description = "Push the running developer environments' cgroup usage to Loki";
        serviceConfig = usageUnit cfg.running;
      };
      systemd.timers.dev-env-usage = {
        wantedBy = [ "timers.target" ];
        timerConfig = {
          OnBootSec = "1min";
          OnUnitActiveSec = cfg.records.usage;
          AccuracySec = "1s";
        };
      };
    })
    (lib.mkIf (cfg.instances != { }) {
      systemd = {
        services.dev-env-sessions-metrics = {
          description = "Size the developer environments' session docks, for node-exporter";
          path = [ pkgs.coreutils ];
          enableStrictShellChecks = true;
          serviceConfig = {
            Type = "oneshot";
            CapabilityBoundingSet = [ "CAP_DAC_READ_SEARCH" ];
            NoNewPrivileges = true;
            ProtectSystem = "strict";
            ProtectHome = true;
            PrivateTmp = true;
            PrivateNetwork = true;
            ReadWritePaths = [ sessionMetrics ];
            Nice = 19;
            IOSchedulingClass = "idle";
          };
          script = ''
            d=${lib.escapeShellArg cfg.stateDir}
            shopt -s nullglob
            # total <path>...: their disk bytes; a file a turn deletes mid-walk fails du, the total still counts the rest
            total() {
              local b=0
              (( $# == 0 )) || b=$({ du -scxB1 -- "$@" 2>/dev/null || true; } | tail -n 1 | cut -f1)
              [[ $b =~ ^[0-9]+$ ]] || { echo "du gave no total for $*" >&2; return 1; }
              echo "$b"
            }
            # emit <kind> <tree>...
            emit() {
              local kind=$1 b
              shift
              b=$(total "$@")
              printf 'homelab_dev_env_sessions_bytes{kind="%s"} %s\n' "$kind" "$b"
              printf 'homelab_dev_env_session_trees{kind="%s"} %s\n' "$kind" "$#"
            }
            trash=("$d"/.trash/*)
            tb=$(total "''${trash[@]}")
            fs=$(df -B1 --output=size "$d" | tail -n 1 | tr -d ' ')
            [[ $fs =~ ^[0-9]+$ ]] || { echo "df gave no size for $d" >&2; exit 1; }
            {
              emit docked "$d"/.sessions/dock/*/cur
              # retired homes and removed sessions, freed a week after they were moved there
              printf 'homelab_dev_env_trash_bytes %s\n' "$tb"
              printf 'homelab_dev_env_trash_entries %s\n' "''${#trash[@]}"
              printf 'homelab_dev_env_sessions_filesystem_bytes %s\n' "$fs"
            } > ${sessionMetrics}/sessions.prom.tmp
            mv ${sessionMetrics}/sessions.prom.tmp ${sessionMetrics}/sessions.prom
          '';
        };
        tmpfiles.rules = [ "d ${sessionMetrics} 0755 root root -" ];
        timers.dev-env-sessions-metrics = {
          wantedBy = [ "timers.target" ];
          timerConfig = {
            OnBootSec = "5min";
            OnUnitActiveSec = "15min";
          };
        };
      };
      services.prometheus.exporters.node.extraFlags = [
        "--collector.textfile.directory=${sessionMetrics}"
      ];
    })
  ];
}
