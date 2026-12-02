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
  recordsState = "/var/lib/dev-env-records";
  publishMetrics =
    file:
    let
      out = "${recordsMetrics}/${file}";
    in
    [
      "+${pkgs.coreutils}/bin/timeout 10 ${pkgs.coreutils}/bin/dd status=none iflag=nofollow,nonblock,fullblock bs=1M count=1 if=${recordsState}/${file} of=${out}.raw"
      "+${pkgs.gawk}/bin/awk 'BEGIN { printf \"\" > \"${out}.new\" } /^(# (HELP|TYPE) )?homelab_guest_[a-z_]+[{ ]/ { print > \"${out}.new\" }' ${out}.raw"
      "+${pkgs.coreutils}/bin/mv -f ${out}.new ${out}"
    ];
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
          "${recordsState}/guest-usage.prom"
        ];
      ExecStopPost = publishMetrics "guest-usage.prom";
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
                  "${recordsState}/guest-records.prom"
                ];
              ExecStopPost = publishMetrics "guest-records.prom";
            };
        };
        tmpfiles.rules = [ "d ${recordsMetrics} 0755 root root -" ];
        timers.dev-env-records = {
          wantedBy = [ "timers.target" ];
          timerConfig = {
            OnCalendar = "*:0/5";
            Persistent = true;
          };
        };
      };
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
  ];
}
