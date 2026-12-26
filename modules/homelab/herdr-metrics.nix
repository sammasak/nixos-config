{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.homelab.herdrMetrics;
  dir = "/var/lib/herdr-metrics";
  user = config.sam.profile.username;
in
{
  imports = [ ./monitoring/node-exporter.nix ];

  options.homelab.herdrMetrics.enable =
    lib.mkEnableOption "the owner's Herdr panes on this host, by harness, status and blocked reason, for node-exporter"
    // {
      default = true;
    };

  config = lib.mkIf cfg.enable {
    services.prometheus.exporters.node.extraFlags = [ "--collector.textfile.directory=${dir}" ];
    systemd = {
      tmpfiles.rules = [ "d ${dir} 0755 ${user} - -" ];
      user = {
        services.herdr-metrics = {
          description = "Herdr pane states on this host, for node-exporter";
          unitConfig.ConditionUser = user;
          serviceConfig = {
            Type = "oneshot";
            TimeoutStartSec = 50;
            Nice = 10;
            MemoryMax = "64M";
            ExecStart = lib.escapeShellArgs [
              (lib.getExe pkgs.python3)
              "-I"
              "${../../scripts/herdr-metrics.py}"
              "--out"
              "${dir}/herdr.prom"
              "--state"
              "${dir}/state.json"
              "--unmatched"
              "${dir}/unmatched.json"
              "--rev"
              "/home/${user}/rev"
              "--herdr"
              (lib.getExe pkgs.herdr)
            ];
          };
        };
        timers.herdr-metrics = {
          wantedBy = [ "timers.target" ];
          unitConfig.ConditionUser = user;
          timerConfig = {
            OnCalendar = "minutely";
            AccuracySec = "5s";
          };
        };
      };
    };

    assertions = [
      {
        assertion = config.sam.profile.devTools;
        message = "homelab.herdrMetrics: it reads the owner's Herdr server, which only a devTools host runs (modules/programs/cli/herdr); import it there alone, or set homelab.herdrMetrics.enable = false.";
      }
    ];
  };
}
