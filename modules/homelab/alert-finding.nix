{
  config,
  lib,
  pkgs,
  ...
}:
let
  inherit (config.sam.fleet)
    hosts
    listeners
    ntfy
    pageUrl
    ;
  state = "/var/lib/alert-finding";
  provider = import ../programs/cli/pi/homelab-provider.nix {
    baseUrl = "${listeners.gateway-api.url}/v1";
    apiKey = "!cat /run/credentials/alert-finding.service/gateway-key";
  };
  piDir = pkgs.linkFarm "alert-finding-pi" {
    "models.json" = pkgs.writeText "models.json" (
      builtins.toJSON {
        providers.homelab = provider // {
          models = lib.filter (m: m.id == "local") provider.models;
        };
      }
    );
    "settings.json" = pkgs.writeText "settings.json" (
      builtins.toJSON {
        defaultProvider = "homelab";
        defaultModel = "local";
        enabledModels = [ "homelab/local" ];
        defaultProjectTrust = "never";
      }
    );
  };
  bin = pkgs.writers.writePython3Bin "alert-finding" { doCheck = false; } (
    builtins.readFile ./alert_finding.py
  );
  driver = pkgs.runCommand "alert-finding" { nativeBuildInputs = [ pkgs.ruff ]; } ''
    cp ${./alert_finding.py} alert_finding.py
    cp ${./test_alert_finding.py} test_alert_finding.py
    ruff check --isolated --no-cache --select E4,E7,E9,F,B alert_finding.py test_alert_finding.py
    ${lib.getExe pkgs.python3} -I test_alert_finding.py
    mkdir -p $out/bin
    ln -s ${lib.getExe bin} $out/bin/alert-finding
  '';
  client = (pkgs.formats.yaml { }).generate "alert-finding-client.yml" {
    default-host = ntfy.url;
    subscribe = [
      {
        topic = lib.removePrefix "${ntfy.url}/" pageUrl;
        command = "${driver}/bin/alert-finding enqueue ${state}/inbox";
      }
    ];
  };
  sandbox = {
    User = "alert-finding";
    Group = "alert-finding";
    ProtectSystem = "strict";
    ReadWritePaths = [ state ];
    ProtectHome = true;
    PrivateTmp = true;
    PrivateDevices = true;
    NoNewPrivileges = true;
    ProtectKernelTunables = true;
    ProtectKernelModules = true;
    ProtectKernelLogs = true;
    ProtectControlGroups = true;
    InaccessiblePaths = [
      "-/run/secrets"
      "-/run/secrets.d"
    ];
    RestrictAddressFamilies = [
      "AF_INET"
      "AF_UNIX"
    ];
    IPAddressDeny = "any";
    IPAddressAllow = map (h: hosts.${h}.address) [
      "black-pi"
      "acer-swift"
      "lenovo-21CB001PMX"
    ];
    MemoryHigh = "512M";
  };
in
{
  options.homelab.alertFindings.enable = lib.mkEnableOption "Pi's findings on homelab-alerts pages, by Paddock on asus, posted back to homelab-alerts";

  config = lib.mkIf config.homelab.alertFindings.enable {
    sops.secrets.llm_gateway_pi_key.sopsFile = ../../secrets/claude/llm-gateway.yaml;

    users.users.alert-finding = {
      isSystemUser = true;
      group = "alert-finding";
      home = state;
    };
    users.groups.alert-finding = { };
    systemd = {
      tmpfiles.rules = [
        "d ${state} 0750 alert-finding alert-finding -"
        "d ${state}/queue 0750 alert-finding alert-finding -"
        "d ${state}/inbox 0750 alert-finding alert-finding -"
      ];

      services.alert-finding-listen = {
        description = "Queue each Alertmanager page of homelab-alerts for a finding";
        wantedBy = [ "multi-user.target" ];
        after = [ "ntfy-sh.service" ];
        path = [ pkgs.bash ];
        serviceConfig = sandbox // {
          ExecStart = "${lib.getExe pkgs.ntfy-sh} subscribe --config ${client} --from-config";
          Restart = "always";
          RestartSec = 30;
        };
      };

      services.alert-finding = {
        description = "Pi's findings on the queued homelab-alerts pages";
        startLimitIntervalSec = 10;
        startLimitBurst = 100;
        path = [
          pkgs.pi-coding-agent
          pkgs.curl
          pkgs.coreutils
          pkgs.bash
        ];
        serviceConfig = sandbox // {
          Type = "oneshot";
          ExecStart = lib.escapeShellArgs [
            "${driver}/bin/alert-finding"
            "drain"
            "--state"
            state
            "--contract"
            "${./finding.md}"
            "--pi-dir"
            piDir
            "--topic-url"
            pageUrl
            "--alertmanager"
            listeners.alertmanager.url
            "--prometheus"
            listeners.prometheus.url
            "--loki"
            listeners.loki.url
            "--gateway-admin"
            listeners.gateway-admin.url
          ];
          LoadCredential = [
            "gateway-key:${config.sops.secrets.llm_gateway_pi_key.path}"
            "ntfy-auth:${config.sops.templates."ntfy-publish.header".path}"
          ];
          TimeoutStartSec = "20min";
        };
      };

      paths.alert-finding = {
        wantedBy = [ "paths.target" ];
        pathConfig.PathExistsGlob = "${state}/inbox/*.json";
      };

      timers.alert-finding = {
        wantedBy = [ "timers.target" ];
        timerConfig.OnCalendar = [
          "*-*-* 08:40:00"
          "*-*-* 12:40:00"
        ];
      };
    };
  };
}
