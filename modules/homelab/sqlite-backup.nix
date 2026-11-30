# Nightly on-host SQLite backups: on the service's own disk, so they guard against a bad write or upgrade, not a dead disk.
{
  config,
  lib,
  pkgs,
  ...
}:
let
  inherit (lib) mkOption types;
  cfg = config.homelab.sqliteBackups;
  tool = pkgs.writers.writePython3Bin "sqlite-backup" { doCheck = false; } (
    builtins.readFile ./sqlite-backup.py
  );
  unit = name: "${name}-backup";
in
{
  imports = [ ./backup-metrics.nix ];

  options.homelab.sqliteBackups = mkOption {
    default = { };
    description = ''
      SQLite databases backed up nightly by unit `<name>-backup` into /var/lib/<name>-backup, as restore-checked
      archives of which the newest 7 are kept. A copy without the tables, or with under half the rows of the newest
      archive in them, fails the unit and removes nothing.
    '';
    type = types.attrsOf (
      types.submodule {
        options = {
          database = mkOption {
            type = types.path;
            description = "The live database; the unit is skipped while it does not exist.";
          };
          tables = mkOption {
            type = types.nonEmptyListOf (types.strMatching "[A-Za-z_][A-Za-z0-9_]*");
            description = "Tables the database must have; their total rows are the floor the next backup is held to.";
          };
          directories = mkOption {
            type = types.listOf types.path;
            default = [ ];
            description = "Directories archived beside the database, their files restore-compared.";
          };
          user = mkOption {
            type = types.str;
            default = "root";
            description = "The user the backup runs as; it owns the backup directory.";
          };
          startAt = mkOption {
            type = types.str;
            example = "*-*-* 03:30:00";
            description = "When the backup runs (systemd OnCalendar); a missed run starts at the next boot.";
          };
        };
      }
    );
  };

  config = lib.mkIf (cfg != { }) {
    homelab.backupMetrics.jobs = lib.mapAttrs' (
      name: _: lib.nameValuePair (unit name) "scratch_restore"
    ) cfg;

    systemd.services = lib.mapAttrs' (
      name: b:
      lib.nameValuePair (unit name) {
        description = "Back up ${name}'s SQLite database, with a restore check";
        unitConfig.ConditionPathExists = b.database;
        serviceConfig = {
          Type = "oneshot";
          ExecStart = lib.escapeShellArgs (
            [
              (lib.getExe tool)
              "backup"
              "--name"
              name
              "--tables"
              (lib.concatStringsSep "," b.tables)
            ]
            ++ lib.concatMap (d: [
              "--dir"
              d
            ]) b.directories
            ++ [
              b.database
              "/var/lib/${unit name}"
            ]
          );
          User = b.user;
          StateDirectory = [ (unit name) ];
          StateDirectoryMode = "0700";
          # writable on purpose: SQLite cannot open a WAL database read-only once its service has shut down cleanly
          ReadWritePaths = [ (dirOf b.database) ];
          ProtectSystem = "strict";
          ProtectHome = true;
          PrivateTmp = true;
          PrivateNetwork = true;
          PrivateDevices = true;
          NoNewPrivileges = true;
          ProtectKernelTunables = true;
          ProtectKernelModules = true;
          ProtectControlGroups = true;
          RestrictNamespaces = true;
          RestrictSUIDSGID = true;
          LockPersonality = true;
        };
      }
    ) cfg;

    systemd.timers = lib.mapAttrs' (
      name: b:
      lib.nameValuePair (unit name) {
        wantedBy = [ "timers.target" ];
        timerConfig = {
          OnCalendar = b.startAt;
          Persistent = true;
        };
      }
    ) cfg;

    environment.systemPackages = [ tool ];
    system.checks = [
      (pkgs.runCommand "sqlite-backup-test"
        {
          nativeBuildInputs = [
            pkgs.python3
            pkgs.ruff
          ];
        }
        ''
          ruff check --isolated --no-cache --select E4,E7,E9,F,B ${./sqlite-backup.py} ${../../scripts/test-sqlite-backup.py}
          python3 -I ${../../scripts/test-sqlite-backup.py} ${./sqlite-backup.py}
          touch $out
        ''
      )
    ];
  };
}
