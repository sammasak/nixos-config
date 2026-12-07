{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.services.devEnvironments;
  sessionMetrics = "/run/dev-env-sessions-metrics";
in
{
  config = lib.mkIf (cfg.instances != { }) {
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
  };
}
