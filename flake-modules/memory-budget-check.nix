{ lib, ... }:
let
  budget =
    oomd:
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
              expendable = {
                "environments.slice" = "the seed's guests";
                "system-nixwork.slice" = "the seed's builds";
              };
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
  on = budget true;
  off = budget false;
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        memory-budget-oomd =
          assert lib.assertMsg
            (
              failing on == [ ]
              && on.systemd.slices.environments.sliceConfig.ManagedOOMMemoryPressure == "kill"
              && on.systemd.slices.system-nixwork.sliceConfig.ManagedOOMMemoryPressure or null == null
            )
            "memory-budget-oomd: an expendable slice with oomd on fails (${toString (failing on)}), is not ManagedOOMMemoryPressure=kill, or oomd monitors a system-*.slice";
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
