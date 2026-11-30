# Exercise the real metadata writer/collector and the evaluated units without touching any backup data.
{ config, ... }:
let
  acer = config.flake.nixosConfigurations.acer-swift.config;
  lenovo = config.flake.nixosConfigurations.lenovo.config;
  service = host: unit: host.systemd.services.${unit}.serviceConfig;
  spec = {
    units = {
      authentik-backup = service acer "authentik-backup";
      authentik-offhost = service lenovo "authentik-offhost";
      llm-gateway-backup = service acer "llm-gateway-backup";
      open-webui-backup = service acer "open-webui-backup";
    };
    collectors = {
      acer = service acer "backup-metrics";
      lenovo = service lenovo "backup-metrics";
    };
  };
in
{
  x86Checks.backup-metrics =
    { pkgs, pythonCheck, ... }:
    pythonCheck "backup-metrics" {
      scripts.backup-metrics = [
        ''"$out"''
        ''"$unitSpecPath"''
      ];
      after = ''
        promtool check metrics < "$out/backup.prom"
      '';
      nativeBuildInputs = [ pkgs.prometheus.cli ];
      unitSpec = builtins.unsafeDiscardStringContext (builtins.toJSON spec);
      passAsFile = [ "unitSpec" ];
    };
}
