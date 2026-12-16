{ lib, ... }:
let
  budget =
    oomd: expendable:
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
              inherit expendable;
            };
            systemd = {
              services = { };
              slices = { };
              oomd.enable = oomd;
            };
          };
        }
      ];
    }).config;
  failing = c: map (a: a.message) (lib.filter (a: !a.assertion) c.assertions);
  both = {
    "environments.slice" = "the seed's guests";
    "system-nixwork.slice" = "the seed's builds";
  };
  on = budget true both;
  off = budget false both;
  noGuests = budget true (removeAttrs both [ "environments.slice" ]);
  kill = c: n: c.systemd.slices.${n}.sliceConfig.ManagedOOMMemoryPressure or null;
  ok = c: failing c == [ ] && kill c "environments" == "kill" && kill c "system-nixwork" == null;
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
          pkgs.writeText "memory-budget-oomd" (
            builtins.toJSON {
              on = failing on;
              off = failing off;
            }
          );
      };
    };
}
