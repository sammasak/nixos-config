{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.homelab.execPool;
  pkg = pkgs.callPackage ../../pkgs/exec-pool/package.nix { };
  queue = lib.getExe pkg;
  postgres = config.services.postgresql.package;
  conninfo = "host=/run/postgresql dbname=exec_pool user=exec_pool";
  dir = "/var/lib/exec-pool-metrics";
  user = config.sam.profile.username;
  metrics = pkgs.writeShellApplication {
    name = "exec-pool-metrics";
    text = ''
      rc=0
      ${queue} metrics > ${dir}/exec-pool.prom.tmp || rc=$?
      mv ${dir}/exec-pool.prom.tmp ${dir}/exec-pool.prom
      exit "$rc"
    '';
  };
  unit = {
    after = [ "postgresql.target" ];
    environment.EXEC_POOL_DB = conninfo;
    serviceConfig = {
      Type = "oneshot";
      User = "exec_pool";
      Group = "exec_pool";
      MemoryMax = "32M";
      ProtectSystem = "strict";
      ProtectHome = true;
      PrivateTmp = true;
      PrivateNetwork = true;
      RestrictAddressFamilies = [ "AF_UNIX" ];
      NoNewPrivileges = true;
    };
  };
in
{
  imports = [
    ./postgresql.nix
    ./monitoring/node-exporter.nix
    ./backup-metrics.nix
    ./exec-pool-options.nix
    ./exec-pool-runner.nix
    ./exec-pool-shipper.nix
  ];

  config = lib.mkMerge [
    { homelab.execPool.queueModule = true; }
    (lib.mkIf (cfg.enable && lib.elem "queue" cfg.roles) {
      users.users.exec_pool = {
        isSystemUser = true;
        group = "exec_pool";
      };
      users.groups.exec_pool = { };
      environment.systemPackages = [ pkg ];
      environment.etc."exec-pool/repos".text = lib.concatLines cfg.repos;

      services.postgresql = {
        ensureDatabases = [ "exec_pool" ];
        ensureUsers = [
          {
            name = "exec_pool";
            ensureDBOwnership = true;
          }
          {
            name = "exec_pool_shipper";
            ensureClauses.login = cfg.shipper.enable;
          }
        ];
      };
      systemd.services.postgresql-setup.script = lib.mkAfter ''
        psql -d postgres -v ON_ERROR_STOP=1 -tAc 'GRANT exec_pool_submit TO exec_pool_shipper'
      '';
      homelab.postgresql.clients.exec_pool_submit = {
        database = "exec_pool";
        users = [ "lukas" ];
      };
      homelab.postgresql.remoteClients.exec_pool_runner = {
        enable = cfg.remoteRunners;
        database = "exec_pool";
        listener = "exec-pool-db";
      };

      sops.secrets.exec_pool_runner_password = lib.mkIf cfg.remoteRunners {
        sopsFile = ../../secrets/homelab/exec-pool-runner.yaml;
        mode = "0400";
        restartUnits = [ "exec-pool-runner-password.service" ];
      };
      systemd.services.exec-pool-runner-password = lib.mkIf cfg.remoteRunners {
        description = "Set the exec_pool_runner role's password";
        after = [ "postgresql-setup.service" ];
        requires = [ "postgresql-setup.service" ];
        wantedBy = [ "multi-user.target" ];
        path = [ postgres ];
        environment.PGPORT = toString config.services.postgresql.settings.port;
        serviceConfig = {
          Type = "oneshot";
          RemainAfterExit = true;
          User = "postgres";
          Group = "postgres";
          LoadCredential = [ "password:${config.sops.secrets.exec_pool_runner_password.path}" ];
          PrivateNetwork = true;
          RestrictAddressFamilies = [ "AF_UNIX" ];
          NoNewPrivileges = true;
          TimeoutStartSec = 60;
        };
        script = ''
          # an empty password would clear the role's, and the unit pass
          test -s "$CREDENTIALS_DIRECTORY/password"
          psql -h /run/postgresql -d postgres -v ON_ERROR_STOP=1 -q <<'EOF'
          SET log_statement = 'none';
          SET log_min_duration_statement = -1;
          SET log_min_error_statement = 'panic';
          \set pw `cat "$CREDENTIALS_DIRECTORY/password"`
          ALTER ROLE exec_pool_runner WITH LOGIN PASSWORD :'pw';
          EOF
        '';
      };

      systemd.services.exec-pool-migrate = lib.recursiveUpdate unit {
        description = "Apply the execution pool queue's schema";
        after = [
          "postgresql.target"
          "postgresql-setup.service"
        ];
        requires = [
          "postgresql.target"
          "postgresql-setup.service"
        ];
        wantedBy = [ "multi-user.target" ];
        serviceConfig = {
          RemainAfterExit = true;
          ExecStart = "${queue} migrate";
          TimeoutStartSec = 60;
        };
      };

      services.prometheus.exporters.node.extraFlags = [ "--collector.textfile.directory=${dir}" ];
      systemd.tmpfiles.rules = [ "d ${dir} 0755 exec_pool exec_pool -" ];
      systemd.services.exec-pool-metrics = lib.recursiveUpdate unit {
        description = "Execution pool queue metrics, for node-exporter";
        after = [
          "postgresql.target"
          "exec-pool-migrate.service"
        ];
        requires = [ "exec-pool-migrate.service" ];
        serviceConfig = {
          ExecStart = lib.getExe metrics;
          ReadWritePaths = [ dir ];
          TimeoutStartSec = 30;
        };
      };
      systemd.timers.exec-pool-metrics = {
        wantedBy = [ "timers.target" ];
        timerConfig.OnCalendar = "minutely";
      };

      systemd.services.exec-pool-session-report = {
        description = "Log each merged pull request of an execution pool session, for the dashboard";
        after = [
          "exec-pool-migrate.service"
          "network-online.target"
        ];
        requires = [ "exec-pool-migrate.service" ];
        wants = [ "network-online.target" ];
        path = [ pkgs.gh ];
        environment = {
          HOME = "/home/${user}";
          GH_NO_UPDATE_NOTIFIER = "1";
          GH_PROMPT_DISABLED = "1";
        };
        serviceConfig = {
          Type = "oneshot";
          User = user;
          ExecStart = "${lib.getExe' pkg "exec-pool"} sessions --limit 200 --report /var/lib/exec-pool-session-report/reported";
          StateDirectory = "exec-pool-session-report";
          TimeoutStartSec = 600;
          MemoryMax = "64M";
          Nice = 10;
          ProtectSystem = "strict";
          ProtectHome = "read-only";
          PrivateTmp = true;
          NoNewPrivileges = true;
        };
      };
      systemd.timers.exec-pool-session-report = {
        wantedBy = [ "timers.target" ];
        timerConfig = {
          OnCalendar = "*:12,42";
          Persistent = true;
        };
      };

      homelab.backupMetrics.jobs.exec-pool-backup = "archive_list";
      systemd.services.exec-pool-backup = lib.recursiveUpdate unit {
        description = "Dump the execution pool queue's database";
        requires = [ "postgresql.target" ];
        serviceConfig = {
          StateDirectory = [ "exec-pool-backup" ];
          StateDirectoryMode = "0700";
          UMask = "0077";
          MemoryMax = "64M";
          TimeoutStartSec = 300;
        };
        script = ''
          set -euo pipefail
          dir=/var/lib/exec-pool-backup
          out=$dir/exec-pool-$(date +%Y%m%d-%H%M%S).dump
          ${postgres}/bin/pg_dump -h /run/postgresql -Fc -f "$out.partial" exec_pool
          ${postgres}/bin/pg_restore --list "$out.partial" >/dev/null
          mv "$out.partial" "$out"
          ls -1t "$dir"/exec-pool-*.dump | tail -n +8 | xargs -r rm -f
        '';
      };
      systemd.timers.exec-pool-backup = {
        wantedBy = [ "timers.target" ];
        timerConfig = {
          OnCalendar = "*-*-* 03:10:00";
          Persistent = true;
        };
      };

      system.checks = [
        (pkgs.runCommand "exec-pool-backup-script-check" { nativeBuildInputs = [ pkgs.shellcheck ]; } ''
          shellcheck --severity=warning ${config.systemd.services.exec-pool-backup.serviceConfig.ExecStart}
          touch $out
        '')
      ];
    })
  ];
}
