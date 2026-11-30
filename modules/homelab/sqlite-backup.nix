{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.homelab.sqliteBackups;
  backup = pkgs.writers.writePython3Bin "sqlite-backup" { doCheck = false; } (
    builtins.readFile ../../scripts/sqlite-backup.py
  );
  job = {
    options = {
      database = lib.mkOption {
        type = lib.types.strMatching "/.+";
        description = "The SQLite database; the unit is skipped while it does not exist.";
      };
      tables = lib.mkOption {
        type = lib.types.nonEmptyListOf (lib.types.strMatching "[^,]+");
        description = "Tables the database must hold; a backup in which none of them has a row is refused.";
      };
      files = lib.mkOption {
        type = lib.types.nullOr (lib.types.strMatching "/.+");
        default = null;
        description = "A directory archived beside the database, making each copy a tar.gz instead of a .sqlite3.";
      };
      user = lib.mkOption {
        type = lib.types.nullOr lib.types.str;
        default = null;
        description = "User and group the backup runs as; null runs it as root.";
      };
      onCalendar = lib.mkOption {
        type = lib.types.str;
        description = "When the backup runs, as systemd.time(7) OnCalendar.";
      };
    };
  };
  unit = name: "${name}-backup";
in
{
  imports = [ ./backup-metrics.nix ];

  options.homelab.sqliteBackups = lib.mkOption {
    type = lib.types.attrsOf (lib.types.submodule job);
    default = { };
    description = "Nightly SQLite backups into /var/lib/<name>-backup as <name>-<stamp>, the newest 7 kept: on the same disk, a guard against a bad write or upgrade, not a dead disk.";
  };

  config = lib.mkIf (cfg != { }) {
    assertions = [
      {
        assertion = lib.all (name: builtins.match "[a-z0-9][a-z0-9-]*" name != null) (lib.attrNames cfg);
        message = "homelab.sqliteBackups: ${toString (lib.attrNames cfg)}: each name must be lowercase letters, digits and dashes, a unit and file-name prefix.";
      }
    ];
    homelab.backupMetrics.jobs = lib.mapAttrs' (
      name: _: lib.nameValuePair (unit name) "scratch_restore"
    ) cfg;

    systemd.services = lib.mapAttrs' (
      name: c:
      lib.nameValuePair (unit name) {
        description = "Back up ${name}'s database${
          lib.optionalString (c.files != null) " and ${baseNameOf c.files}"
        }, with a restore check";
        unitConfig.ConditionPathExists = c.database;
        serviceConfig = {
          Type = "oneshot";
          ExecStart = lib.escapeShellArgs (
            [
              (lib.getExe backup)
              "backup"
              c.database
              (lib.concatStringsSep "," c.tables)
              "/var/lib/${unit name}"
              name
            ]
            ++ lib.optional (c.files != null) c.files
          );
          StateDirectory = [ (unit name) ];
          StateDirectoryMode = "0700";
          PrivateNetwork = true;
          ProtectSystem = "strict";
          # writable on purpose: SQLite cannot open a WAL database read-only once its writer has shut down cleanly
          ReadWritePaths = [ (dirOf c.database) ];
          ProtectHome = true;
          PrivateTmp = true;
        }
        // lib.optionalAttrs (c.user != null) {
          User = c.user;
          Group = c.user;
        };
      }
    ) cfg;

    systemd.timers = lib.mapAttrs' (
      name: c:
      lib.nameValuePair (unit name) {
        wantedBy = [ "timers.target" ];
        timerConfig = {
          OnCalendar = c.onCalendar;
          Persistent = true;
        };
      }
    ) cfg;

    environment.systemPackages = [ backup ];
  };
}
