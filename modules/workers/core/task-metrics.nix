{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.services.devEnvironments;
  dir = "/var/lib/worker-tasks-metrics";
in
{
  config = lib.mkIf (cfg.instances != { }) {
    services.prometheus.exporters.node.extraFlags = [ "--collector.textfile.directory=${dir}" ];
    systemd = {
      tmpfiles.rules = [ "d ${dir} 0755 root root -" ];
      services.worker-tasks-metrics = {
        description = "Each worker slot's live tasks and readings, for node-exporter";
        serviceConfig = {
          Type = "oneshot";
          TimeoutStartSec = 50;
          Nice = 10;
          MemoryMax = "64M";
          ExecStart = lib.escapeShellArgs [
            (lib.getExe pkgs.python3)
            "-I"
            "${../../../scripts/worker-tasks-metrics.py}"
            "--out"
            "${dir}/workers.prom"
            "--config"
            "/etc/worker-assign.json"
            "--assign"
            (lib.getExe (pkgs.callPackage ../../../pkgs/worker-assign/package.nix { }))
            "--systemctl"
            "${config.systemd.package}/bin/systemctl"
          ];
          CapabilityBoundingSet = [
            "CAP_SETUID"
            "CAP_SETGID"
            "CAP_DAC_READ_SEARCH"
          ];
          NoNewPrivileges = true;
          ProtectSystem = "strict";
          ProtectHome = true;
          ReadWritePaths = [ dir ];
          PrivateTmp = true;
          PrivateNetwork = true;
          PrivateDevices = true;
          ProtectKernelTunables = true;
          ProtectKernelModules = true;
          ProtectKernelLogs = true;
          ProtectControlGroups = true;
          ProtectClock = true;
          ProtectHostname = true;
          RestrictAddressFamilies = [ "AF_UNIX" ];
          RestrictNamespaces = true;
          RestrictRealtime = true;
          RestrictSUIDSGID = true;
          LockPersonality = true;
          SystemCallArchitectures = "native";
          SystemCallFilter = [ "@system-service" ];
        };
      };
      timers.worker-tasks-metrics = {
        wantedBy = [ "timers.target" ];
        timerConfig = {
          OnCalendar = "minutely";
          AccuracySec = "5s";
        };
      };
    };
  };
}
