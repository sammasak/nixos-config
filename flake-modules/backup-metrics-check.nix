# Exercise the real metadata writer/collector and the evaluated units without touching any backup data.
{ config, lib, ... }:
let
  acer = config.flake.nixosConfigurations.acer-swift.config;
  lenovo = config.flake.nixosConfigurations.lenovo.config;
  service = host: unit: host.systemd.services.${unit}.serviceConfig;
  spec = {
    units = {
      assistant-backup = service acer "assistant-backup";
      authentik-backup = service acer "authentik-backup";
      authentik-offhost = service lenovo "authentik-offhost";
      llm-gateway-backup = service acer "llm-gateway-backup";
    };
    collectors = {
      acer = service acer "backup-metrics";
      lenovo = service lenovo "backup-metrics";
    };
  };
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        backup-metrics = import ../lib/python-check.nix { inherit lib pkgs; } "backup-metrics" {
          python = pkgs.callPackage ../pkgs/prom-textfile/package.nix { };
          mypyPath = ../pkgs/prom-textfile;
          scripts.backup-metrics = [
            ''"$PWD/metrics"''
            ''"$unitSpecPath"''
          ];
          after = ''
            promtool check metrics < metrics/backup.prom
            mkdir "$out"
            grep -o '^[A-Za-z_:][A-Za-z0-9_:]*' metrics/backup.prom | sort -u > "$out/backup.prom"
          '';
          nativeBuildInputs = [ pkgs.prometheus.cli ];
          unitSpec = builtins.unsafeDiscardStringContext (builtins.toJSON spec);
          passAsFile = [ "unitSpec" ];
        };
      };
    };
}
