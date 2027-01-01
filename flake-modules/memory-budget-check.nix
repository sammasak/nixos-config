{ config, lib, ... }:
let
  budget = oomd: expendable: seed oomd expendable { } { };
  seed =
    oomd: expendable: transient: services:
    (lib.evalModules {
      modules = [
        ../modules/core/memory-budget.nix
        {
          options = {
            assertions = lib.mkOption { type = lib.types.listOf lib.types.unspecified; };
            networking.hostName = lib.mkOption { type = lib.types.str; };
            systemd = lib.mkOption { type = lib.types.anything; };
          };
          config = {
            networking.hostName = "seed";
            sam.memory = {
              ram = "16G";
              inherit expendable transient;
            };
            systemd = {
              inherit services;
              slices = { };
              oomd.enable = oomd;
            };
          };
        }
      ];
    }).config;
  failing = config.flake.nixosConfigurations.lenovo._module.args.failedAssertions;
  both = {
    "environments.slice" = "the seed's guests";
    "system-nixwork.slice" = "the seed's builds";
  };
  on = budget true both;
  off = budget false both;
  noGuests = budget true (removeAttrs both [ "environments.slice" ]);
  kill = c: n: c.systemd.slices.${n}.sliceConfig.ManagedOOMMemoryPressure or null;
  ok = c: failing c == [ ] && kill c "environments" == "kill" && kill c "system-nixwork" == null;
  svc = type: max: {
    serviceConfig = {
      Type = type;
      MemoryMax = max;
    };
  };
  migrate = {
    "migrate.service" = "the seed's migration, before its server starts";
  };
  fits = seed true { } migrate {
    server = svc "simple" "12G";
    migrate = svc "oneshot" "8G";
  };
  overrun = seed true { } migrate {
    server = svc "simple" "12G";
    other = svc "simple" "5G";
    migrate = svc "oneshot" "8G";
  };
  longRunning = seed true { } migrate {
    server = svc "simple" "4G";
    migrate = svc "simple" "1G";
  };
  counted = seed true { } { } {
    server = svc "simple" "12G";
    migrate = svc "oneshot" "8G";
  };
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        memory-budget-oomd =
          assert lib.assertMsg (ok on)
            "memory-budget-oomd: an expendable slice with oomd on fails (${toString (failing on)}), is not ManagedOOMMemoryPressure=kill, or oomd monitors a system-*.slice";
          assert lib.assertMsg (!ok noGuests)
            "memory-budget-oomd: seed: a budget without environments.slice passes, so a missing slice is not caught";
          assert lib.assertMsg (lib.any (lib.hasInfix "enable systemd.oomd") (
            failing off
          )) "memory-budget-oomd: seed: expendable slices with oomd off pass (${toString (failing off)})";
          assert lib.assertMsg (
            failing fits == [ ]
          ) "memory-budget-oomd: a transient oneshot is still counted (${toString (failing fits)})";
          assert lib.assertMsg (lib.any (lib.hasInfix "exceed the RAM") (
            failing overrun
          )) "memory-budget-oomd: seed: caps over the RAM pass once a transient oneshot is listed";
          assert lib.assertMsg (lib.any (lib.hasInfix "not a Type=oneshot") (
            failing longRunning
          )) "memory-budget-oomd: seed: a long-running service leaves the sum through sam.memory.transient";
          assert lib.assertMsg (lib.any (lib.hasInfix "exceed the RAM") (
            failing counted
          )) "memory-budget-oomd: seed: an unlisted oneshot is left out of the sum";
          pkgs.writeText "memory-budget-oomd" (
            builtins.toJSON {
              on = failing on;
              off = failing off;
            }
          );
      };
    };
}
