{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.services.devEnvironments;
  dir = "/var/lib/worker-metrics";
  out = "${dir}/worker.prom";
  collector = [
    (lib.getExe (pkgs.callPackage ../../../pkgs/prom-textfile/package.nix { }))
    "-I"
    "${../../../scripts/worker-metrics.py}"
  ];
  unit = config.systemd.services.worker-metrics.serviceConfig;
in
{
  config = lib.mkIf (cfg.instances != { }) {
    assertions = [
      {
        assertion =
          unit.ProtectSystem or false != "strict"
          || lib.any (p: p == dirOf out || lib.hasPrefix "${p}/" (dirOf out)) (
            lib.toList (unit.ReadWritePaths or [ ])
          );
        message = "worker-metrics.service runs with ProtectSystem=strict, so ${dirOf out}, where it writes ${baseNameOf out}, must be in its ReadWritePaths";
      }
    ];
    services.prometheus.exporters.node.extraFlags = [ "--collector.textfile.directory=${dir}" ];
    systemd = {
      tmpfiles.rules = [ "d ${dir} 0755 root root -" ];
      services.worker-metrics = {
        description = "Each worker slot's state, memory, uptime and tasks, and the heavy-work lock's holder and waiters, for node-exporter";
        serviceConfig = {
          Type = "oneshot";
          TimeoutStartSec = 10;
          Nice = 10;
          MemoryMax = "64M";
          CapabilityBoundingSet = [ "CAP_DAC_READ_SEARCH" ];
          NoNewPrivileges = true;
          ProtectSystem = "strict";
          ProtectHome = true;
          PrivateTmp = true;
          PrivateNetwork = true;
          RestrictAddressFamilies = [ "AF_UNIX" ];
          ReadWritePaths = [ dir ];
          ExecStopPost = lib.escapeShellArgs (
            collector
            ++ [
              "--drop-stale"
              out
            ]
          );
          ExecStart = lib.escapeShellArgs (
            collector
            ++ [
              "--out"
              out
              "--state-dir"
              cfg.stateDir
              "--systemctl"
              "${config.systemd.package}/bin/systemctl"
            ]
            ++
              lib.concatMap
                (lane: [
                  "--heavy-lock"
                  "${cfg.sharedLocks}/${lane}.lock"
                ])
                (
                  [ "heavy-work" ]
                  ++ map (i: "heavy-work-${toString i}") (lib.range 2 config.sam.workLocks.heavyLanes)
                )
            ++ lib.attrNames cfg.instances
          );
        };
      };
      timers.worker-metrics = {
        wantedBy = [ "timers.target" ];
        timerConfig = {
          OnBootSec = "15s";
          OnUnitActiveSec = "15s";
          AccuracySec = "1s";
        };
      };
    };
  };
}
