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
  absolute = types.strMatching "/.+";
in
{
  imports = [ ./backup-metrics.nix ];

  options.homelab.sqliteBackups = mkOption {
    default = { };
    description = ''
      SQLite databases backed up nightly by unit `<name>-backup` into /var/lib/<name>-backup, on the service's own
      disk, as restore-checked archives of which the newest 7 are kept, and with them the largest. A copy without the
      required tables, under half the rows in the selected floor tables of the largest kept archive, or a directory absent or with under half the
      files of the kept archive with the most of it, fails the unit and removes no archive; after an intended shrink,
      move the `<name>-*` archives out of the backup directory (docs/adr/0045-sqlite-backup-floor.md).
    '';
    type = types.attrsOf (
      types.submodule {
        options = {
          database = mkOption {
            type = absolute;
            description = "The live database; the unit is skipped while it does not exist.";
          };
          tables = mkOption {
            type = types.nonEmptyListOf (types.strMatching "[A-Za-z_][A-Za-z0-9_]*");
            description = "Tables the database must have and restore-check.";
          };
          floorTables = mkOption {
            type = types.nullOr (types.nonEmptyListOf (types.strMatching "[A-Za-z_][A-Za-z0-9_]*"));
            default = null;
            description = "Tables whose total rows set the shrink floor; defaults to tables.";
          };
          directories = mkOption {
            type = types.listOf absolute;
            default = [ ];
            description = "Directories archived beside the database, their files restore-compared and held to half the most a kept archive holds.";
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
        serviceConfig = rec {
          Type = "oneshot";
          ExecStart = lib.escapeShellArgs (
            [
              (lib.getExe tool)
              "--name"
              name
              "--tables"
              (lib.concatStringsSep "," b.tables)
            ]
            ++ lib.optionals (b.floorTables != null) [
              "--floor-tables"
              (lib.concatStringsSep "," b.floorTables)
            ]
            ++ lib.concatMap (d: [
              "--dir"
              d
            ]) b.directories
            ++ [
              b.database
              "/var/lib/${lib.head StateDirectory}"
            ]
          );
          User = b.user;
          StateDirectory = [ (unit name) ];
          StateDirectoryMode = "0700";
          ReadWritePaths = [ (dirOf b.database) ];
          CapabilityBoundingSet =
            if b.user == "root" then
              [
                "CAP_CHOWN"
                "CAP_DAC_OVERRIDE"
                "CAP_DAC_READ_SEARCH"
              ]
            else
              "";
          SystemCallFilter = [
            "@system-service"
            "~@privileged @resources"
          ]
          ++ lib.optional (b.user == "root") "@chown";
          SystemCallErrorNumber = "EPERM";
          SystemCallArchitectures = "native";
          ProtectProc = "invisible";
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
    assertions = lib.concatLists (
      lib.mapAttrsToList (
        name: b:
        let
          floorTables = if b.floorTables == null then b.tables else b.floorTables;
        in
        [
          {
            assertion = b.user == "root" || config.users.users ? ${b.user};
            message = "homelab.sqliteBackups.${name}.user: no user ${b.user} is declared in users.users.";
          }
          {
            assertion = lib.all (table: builtins.elem table b.tables) floorTables;
            message = "homelab.sqliteBackups.${name}.floorTables must be a subset of tables.";
          }
        ]
      ) cfg
    );
  };
}
