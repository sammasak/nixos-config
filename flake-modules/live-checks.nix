{ lib, withSystem, ... }:
let
  runForks = lib.attrNames (lib.filterAttrs (_: f: f.run) (import ../lib/forks.nix).forks);
in
{
  flake.liveChecks = withSystem "x86_64-linux" (
    { pkgs, ... }:
    {
      lenovo = {
        factory-outcomes = pkgs.writeScriptBin "factory-outcomes" ''
          #!${lib.getExe pkgs.gawk} -f
          BEGIN { ARGV[1] = "/var/lib/factory-outcomes/factory.prom"; ARGC = 2 }
          $1 == "factory_outcomes_last_run_timestamp_seconds" { last = $2 }
          $1 == "factory_outcomes_source_failed{source=\"nixos-config\"}" && $2 == 1 { bad = 1 }
          END { exit !(last != "" && systime() - last <= 900 && !bad) }
        '';
        factory-pick-slots = pkgs.writeScriptBin "factory-pick-slots" ''
          #!${lib.getExe pkgs.gawk} -f
          BEGIN { ARGV[1] = "/var/lib/herdr-metrics/factory-pick.prom"; ARGV[2] = "/var/lib/herdr-metrics/factory-pick-slots.prom"; ARGC = 3 }
          $1 == "factory_pick_last_success_timestamp_seconds" { last = $2 }
          $1 ~ /^factory_pick_slot_fruitless_claims\{host="[^"]+",slot="[^"]+"\}$/ { slots++ }
          END { exit !(last != "" && systime() - last <= 900 && slots > 0) }
        '';
        fork-metrics = pkgs.writeScriptBin "fork-metrics" ''
          #!${lib.getExe pkgs.gawk} -f
          @load "filefuncs"
          BEGIN {
            ARGV[1] = "/var/lib/fork-metrics/fork.prom"; ARGC = 2
            if (stat(ARGV[1], st) != 0 || systime() - st["mtime"] > 7200) { stale = 1; exit }
          }
          match($0, /^(fork_behind_commits|fork_ahead_commits|fork_last_sync_timestamp_seconds)\{fork="([^"]+)"/, m) { seen[m[2] " " m[1]] = 1 }
          END {
            if (stale) exit 1
            split("${toString runForks}", forks, " ")
            for (i in forks) {
              if (!((forks[i] " fork_behind_commits") in seen && (forks[i] " fork_ahead_commits") in seen && (forks[i] " fork_last_sync_timestamp_seconds") in seen)) exit 1
            }
          }
        '';
      };
    }
  );
}
