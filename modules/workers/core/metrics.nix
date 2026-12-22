{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.services.devEnvironments;
  dir = "/var/lib/worker-metrics";
in
{
  config = lib.mkIf (cfg.instances != { }) {
    services.prometheus.exporters.node.extraFlags = [ "--collector.textfile.directory=${dir}" ];
    systemd = {
      tmpfiles.rules = [ "d ${dir} 0755 root root -" ];
      services.worker-metrics = {
        description = "Each worker slot's state, memory, uptime, snapshot age and tasks, for node-exporter";
        serviceConfig = {
          Type = "oneshot";
          TimeoutStartSec = 10;
          Nice = 10;
          MemoryMax = "64M";
          StateDirectory = "worker-metrics";
          StateDirectoryMode = "0755";
          CapabilityBoundingSet = [ "CAP_DAC_READ_SEARCH" ];
          NoNewPrivileges = true;
          ProtectSystem = "strict";
          ProtectHome = true;
          PrivateTmp = true;
          PrivateNetwork = true;
          RestrictAddressFamilies = [ "AF_UNIX" ];
          ExecStart = lib.escapeShellArgs (
            [
              (lib.getExe pkgs.python3)
              "-I"
              "${../../../scripts/worker-metrics.py}"
              "--out"
              "${dir}/worker.prom"
              "--state-dir"
              cfg.stateDir
              "--systemctl"
              "${config.systemd.package}/bin/systemctl"
            ]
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
