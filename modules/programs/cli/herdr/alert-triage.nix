{
  lib,
  pkgs,
  osConfig,
  ...
}:
let
  inherit (osConfig.sam.fleet) ntfy pageUrl;
  topic = lib.removePrefix "${ntfy.url}/" pageUrl;
  driver = pkgs.writers.writePython3Bin "alert-triage" { flakeIgnore = [ "E501" ]; } (
    builtins.readFile ./alert_triage.py
  );
  client = (pkgs.formats.yaml { }).generate "alert-triage-client.yml" {
    default-host = ntfy.url;
    subscribe = [
      {
        inherit topic;
        command = lib.escapeShellArgs [
          (lib.getExe driver)
          "--herdr"
          (lib.getExe pkgs.herdr)
          "--contract"
          "${./triage.md}"
          "--topic"
          topic
          "--metrics-dir"
          "/var/lib/alert-triage-metrics"
          "--urgent-url"
          "${ntfy.url}/homelab-urgent"
          "--publish-header"
          osConfig.sops.templates."ntfy-publish.header".path
          "--curl"
          (lib.getExe pkgs.curl)
          "--fleet-hosts"
          (lib.concatStringsSep "," (lib.attrNames osConfig.sam.fleet.hosts))
        ];
        "if".priority = "high,urgent";
      }
    ];
  };
in
{
  config = lib.mkIf osConfig.sam.herdr.alertTriage.enable {
    systemd.user.services.alert-triage = {
      Unit = {
        Description = "Triage high and urgent ${topic} alerts in a Herdr pane and forward the verdict";
        After = [ "herdr.service" ];
      };
      Service = {
        ExecStart = "${lib.getExe pkgs.ntfy-sh} subscribe --config ${client} --from-config";
        Environment = [ "PATH=${lib.makeBinPath [ pkgs.bash ]}" ];
        Restart = "always";
        RestartSec = 30;
      };
      Install.WantedBy = [ "default.target" ];
    };
  };
}
