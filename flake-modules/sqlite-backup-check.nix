{ config, lib, ... }:
let
  t = lib.types;
  opt = type: lib.mkOption { inherit type; };
  unitValue = t.oneOf [
    t.bool
    t.int
    t.str
    (t.listOf t.str)
  ];
  seed =
    entry:
    (lib.evalModules {
      specialArgs = { inherit (config.flake.nixosConfigurations.msi-ms7758) pkgs; };
      modules = [
        ../modules/homelab/sqlite-backup.nix
        {
          options = {
            assertions = opt (t.listOf t.unspecified);
            users.users = opt (t.attrsOf t.unspecified);
            services.prometheus.exporters.node.enable = opt t.bool;
            environment.systemPackages = opt (t.listOf t.package);
            systemd = {
              services = opt (
                t.attrsOf (
                  t.submodule {
                    freeformType = t.attrsOf t.anything;
                    options.serviceConfig = opt (t.attrsOf unitValue);
                  }
                )
              );
              timers = opt (
                t.attrsOf (
                  t.submodule {
                    options = {
                      wantedBy = opt (t.listOf t.str);
                      timerConfig = opt (t.attrsOf unitValue);
                    };
                  }
                )
              );
            };
          };
          config = {
            users.users = { };
            services.prometheus.exporters.node.enable = true;
            homelab.sqliteBackups.fx = entry;
          };
        }
      ];
    }).config;
  fixture = {
    database = "/srv/fx/fx.db";
    tables = [
      "a"
      "b"
    ];
    directories = [
      "/srv/fx/d1"
      "/srv/fx/d2"
    ];
    startAt = "*-*-* 03:00:00";
  };
  seeded = seed fixture;
  unit = seeded.systemd.services.fx-backup.serviceConfig;
  argv = lib.tail (lib.splitString " " unit.ExecStart);
  failing = config.flake.nixosConfigurations.lenovo._module.args.failedAssertions;
  unrooted = seed (fixture // { user = "fx-nobody"; });
  stranger = failing unrooted;
  invalidFloor = seed (fixture // { floorTables = [ "missing" ]; });
  invalidFloorMessages = failing invalidFloor;
  gateway = config.flake.nixosConfigurations.acer-swift.config.homelab.sqliteBackups.llm-gateway;
  expected = {
    argv = [
      "--name"
      "fx"
      "--tables"
      "a,b"
      "--dir"
      "/srv/fx/d1"
      "--dir"
      "/srv/fx/d2"
      "/srv/fx/fx.db"
      "/var/lib/fx-backup"
    ];
    gatewayTables = [
      "ledger"
      "signatures"
    ];
    gatewayFloorTables = [ "ledger" ];
    job = "scratch_restore";
    timer = {
      wantedBy = [ "timers.target" ];
      timerConfig = {
        OnCalendar = "*-*-* 03:00:00";
        Persistent = true;
      };
    };
    failing = [ ];
    stranger = [ "homelab.sqliteBackups.fx.user: no user fx-nobody is declared in users.users." ];
    invalidFloorMessages = [ "homelab.sqliteBackups.fx.floorTables must be a subset of tables." ];
    caps = [
      "CAP_CHOWN"
      "CAP_DAC_OVERRIDE"
      "CAP_DAC_READ_SEARCH"
    ];
    unrootedCaps = "";
    unrootedFilter = [
      "@system-service"
      "~@privileged @resources"
    ];
    sandbox = {
      SystemCallFilter = [
        "@system-service"
        "~@privileged @resources"
        "@chown"
      ];
      SystemCallErrorNumber = "EPERM";
      SystemCallArchitectures = "native";
      ProtectProc = "invisible";
      PrivateNetwork = true;
      ProtectSystem = "strict";
      NoNewPrivileges = true;
    };
  };
  got = {
    inherit argv stranger;
    inherit invalidFloorMessages;
    gatewayTables = gateway.tables;
    gatewayFloorTables = gateway.floorTables;
    job = seeded.homelab.backupMetrics.jobs.fx-backup;
    timer = seeded.systemd.timers.fx-backup;
    failing = failing seeded;
    caps = unit.CapabilityBoundingSet;
    unrootedCaps = unrooted.systemd.services.fx-backup.serviceConfig.CapabilityBoundingSet;
    unrootedFilter = unrooted.systemd.services.fx-backup.serviceConfig.SystemCallFilter;
    sandbox = lib.getAttrs (lib.attrNames expected.sandbox) unit;
  };
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        sqlite-backup =
          assert builtins.deepSeq seeded.systemd.services.fx-backup true;
          assert lib.assertMsg (got == expected)
            "sqlite-backup: the seeded unit differs: ${builtins.toJSON got}, expected ${builtins.toJSON expected}";
          pkgs.runCommand "sqlite-backup-test"
            {
              nativeBuildInputs = [
                pkgs.python3
                pkgs.ruff
              ];
            }
            ''
              ruff check --isolated --no-cache --select E4,E7,E9,F,B ${../modules/homelab/sqlite-backup.py} ${../scripts/test-sqlite-backup.py}
              python3 -I ${../scripts/test-sqlite-backup.py} ${../modules/homelab/sqlite-backup.py} ${lib.concatStringsSep "," gateway.tables} ${lib.concatStringsSep "," gateway.floorTables}
              touch $out
            '';
      };
    };
}
