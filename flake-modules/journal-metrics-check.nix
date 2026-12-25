{ config, lib, ... }:
let
  hosts = lib.filterAttrs (
    _: h: h.config.homelab.journalCollector.enable or false
  ) config.flake.nixosConfigurations;
  spec = lib.mapAttrs (_: h: {
    service = h.config.systemd.services.journal-metrics.serviceConfig;
    after = h.config.systemd.services.journal-metrics.after;
    wants = h.config.systemd.services.journal-metrics.wants;
    flags = h.config.services.alloy.extraFlags;
    inherit (h.config.homelab.alloy) address port url;
    edge = h.config.networking.hostName == h.config.sam.fleet.edge;
    nodeFlags = h.config.services.prometheus.exporters.node.extraFlags;
    timer = h.config.systemd.timers.journal-metrics.timerConfig;
    wantedBy = h.config.systemd.timers.journal-metrics.wantedBy;
  }) hosts;
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        journal-metrics =
          pkgs.runCommand "journal-metrics"
            {
              nativeBuildInputs = [
                pkgs.python3
                pkgs.coreutils
                pkgs.ruff
                pkgs.prometheus.cli
              ];
              unitSpec = builtins.unsafeDiscardStringContext (builtins.toJSON spec);
              passAsFile = [ "unitSpec" ];
            }
            ''
              ruff check --isolated --no-cache --select E4,E7,E9,F,B ${../scripts/test-journal-metrics.py}
              python3 -I ${../scripts/test-journal-metrics.py} ${
                lib.getExe (pkgs.callPackage ../pkgs/journal-metrics/package.nix { })
              } "$PWD/metrics" "$unitSpecPath"
              promtool check metrics < metrics/journal.prom
              mkdir "$out"
              grep -o '^[A-Za-z_:][A-Za-z0-9_:]*' metrics/journal.prom | sort -u > "$out/journal.prom"
            '';
      };
    };
}
