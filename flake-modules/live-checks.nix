{ lib, withSystem, ... }:
{
  flake.liveChecks = withSystem "x86_64-linux" (
    { pkgs, ... }:
    {
      lenovo.factory-outcomes = pkgs.writeScriptBin "factory-outcomes" ''
        #!${lib.getExe pkgs.gawk} -f
        BEGIN { ARGV[1] = "/var/lib/factory-outcomes/factory.prom"; ARGC = 2 }
        $1 == "factory_outcomes_last_run_timestamp_seconds" { last = $2 }
        $1 == "factory_outcomes_source_failed{source=\"nixos-config\"}" && $2 == 1 { bad = 1 }
        END { exit !(last != "" && systime() - last <= 900 && !bad) }
      '';
    }
  );
}
