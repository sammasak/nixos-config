{ config, lib, ... }:
let
  inherit (config.sam.fleet)
    hosts
    ntfy
    pageUrl
    improvementsUrl
    coordinatorUrl
    ;
  hostOff = [ "alertname = HostExpectedOff" ];
  bySeverity =
    resolved: critical: warning: info: other:
    lib.concatStrings [
      ''{{ if eq .Status "resolved" }}${resolved}''
      ''{{ else if eq .CommonLabels.severity "critical" }}${critical}''
      ''{{ else if eq (or .CommonLabels.severity "warning") "warning" }}${warning}''
      ''{{ else if eq .CommonLabels.severity "info" }}${info}''
      "{{ else }}${other}{{ end }}"
    ];
  message = lib.concatStrings [
    "\t"
    ''{{ printf "%.1000s" .CommonAnnotations.summary }}''
    "{{ with .CommonAnnotations.description }}{{ if ne . $$.CommonAnnotations.summary }}"
    "\n"
    ''{{ printf "%.400s" . }}{{ end }}{{ end }}''
    "{{ range $$i, $$a := .Alerts }}{{ if lt $$i 4 }}"
    "{{ with or $$a.Labels.pod $$a.Labels.instance $$a.Labels.job $$a.Labels.namespace }}"
    "\n  • {{ . }}{{ end }}{{ end }}{{ end }}"
    "{{ if gt (len .Alerts) 4 }}\n  … {{ len .Alerts }} in all{{ end }}"
    "{{ with .CommonAnnotations.query }}\nQuery: "
    ''{{ printf "%.600s" . }}{{ end }}''
    "{{ if and .CommonAnnotations.dashboard_url .CommonAnnotations.runbook_url }}\nRunbook: "
    "{{ .CommonAnnotations.runbook_url }}{{ end }}"
  ];
  ntfyReceiver = name: url: {
    inherit name;
    webhook_configs = [
      {
        url = "${ntfy.url}/";
        send_resolved = true;
        http_config.authorization.credentials_file = "/run/credentials/alertmanager.service/ntfy-token";
        payload = {
          topic = lib.removePrefix "${ntfy.url}/" url;
          title = lib.concatStrings [
            "\t"
            ''{{ if eq .Status "resolved" }}[RESOLVED]''
            ''{{ else }}[{{ or .CommonLabels.severity "warning" | toUpper }}]{{ end }}''
            " {{ .CommonLabels.alertname }}"
            ''{{ if and (ne .Status "resolved") (gt (len .Alerts) 1) }} ×{{ len .Alerts }}{{ end }}''
          ];
          tags =
            bySeverity "[white_check_mark, green_circle]" "[rotating_light, red_circle]"
              "[warning, orange_circle]"
              "[information_source]"
              "[warning]";
          priority = bySeverity "1" "4" "3" "1" "3";
          click = ''{{ if match "^https?://[[:graph:]]+$" .CommonAnnotations.dashboard_url }}{{ .CommonAnnotations.dashboard_url }}{{ else if match "^https?://[[:graph:]]+$" .CommonAnnotations.runbook_url }}{{ .CommonAnnotations.runbook_url }}{{ end }}'';
          inherit message;
        };
      }
    ];
  };
  quiet = (lib.importJSON ./shipping-policy.json).notify;
  clock =
    h:
    let
      m = builtins.floor (h * 60.0);
    in
    "${lib.fixedWidthNumber 2 (m / 60)}:${lib.fixedWidthNumber 2 (lib.mod m 60)}";
  from = clock quiet.quietFromUtcHour.value;
  until = clock quiet.quietUntilUtcHour.value;
  night =
    assert lib.assertMsg (
      from != until
    ) "shipping-policy.json: notify's quiet hours start and end at ${from}";
    if quiet.quietFromUtcHour.value > quiet.quietUntilUtcHour.value then
      [
        {
          start_time = from;
          end_time = "24:00";
        }
        {
          start_time = "00:00";
          end_time = until;
        }
      ]
    else
      [
        {
          start_time = from;
          end_time = until;
        }
      ];
  fleetNight =
    let
      inherit (config.sam.fleet.night) start end;
    in
    if start > end then
      [
        {
          start_time = start;
          end_time = "24:00";
        }
        {
          start_time = "00:00";
          end_time = end;
        }
      ]
    else
      [
        {
          start_time = start;
          end_time = end;
        }
      ];
in
{
  imports = [ ./server.nix ];

  config = lib.mkIf config.homelab.monitoring.server.enable {
    services.prometheus.alertmanager = {
      enable = true;
      listenAddress = hosts.${config.networking.hostName}.address;
      inherit (config.sam.fleet.listeners.alertmanager) port;
      extraFlags = [ "--cluster.listen-address=" ];
      configuration = {
        global.resolve_timeout = "5m";
        route = {
          group_by = [
            "namespace"
            "alertname"
            "severity"
          ];
          group_wait = "30s";
          group_interval = "5m";
          repeat_interval = "12h";
          receiver = "ntfy";
          routes = [
            {
              receiver = "null";
              matchers = [ ''alertname =~ "Watchdog|HostExpectedOff"'' ];
            }
            {
              receiver = "null";
              matchers = [ ''notify = "none"'' ];
            }
            {
              receiver = "null";
              matchers = [ ''severity = "info"'' ];
            }
            {
              receiver = "ntfy";
              matchers = [
                ''alertname =~ "NodeSystemdUnitFailed|DeployUnitStuck"''
                ''name =~ "deploy-.+[.]service"''
              ];
              mute_time_intervals = [ "fleet-night" ];
            }
            {
              receiver = "ntfy-coordinator";
              matchers = [
                ''alertname = "FactoryDeployBatchFailed"''
                ''notify = "coordinator"''
              ];
              group_by = [
                "alertname"
                "node"
                "sha"
              ];
              mute_time_intervals = [ "fleet-night" ];
            }
            {
              receiver = "ntfy-coordinator";
              matchers = [ ''notify = "coordinator"'' ];
              group_by = [
                "alertname"
                "node"
                "sha"
              ];
            }
            {
              receiver = "ntfy-improvements";
              matchers = [ ''notify = "improvements"'' ];
            }
            {
              receiver = "ntfy-owner";
              matchers = [ ''notify = "owner"'' ];
              group_by = [ "alertname" ];
              repeat_interval = "120h";
              mute_time_intervals = [ "night" ];
            }
            {
              receiver = "ntfy";
              matchers = [ ''alertname = "FactoryPrReadyToMerge"'' ];
              group_by = [
                "alertname"
                "repo"
                "pr"
              ];
              mute_time_intervals = [ "night" ];
            }
            {
              receiver = "ntfy-improvements";
              matchers = [ ''alertname = "FactoryStateOverLimit"'' ];
              group_by = [
                "alertname"
                "repo"
                "state"
              ];
            }
            {
              receiver = "ntfy";
              matchers = [ ''team = "shipping"'' ];
              mute_time_intervals = [ "night" ];
            }
          ];
        };
        time_intervals = [
          {
            name = "night";
            time_intervals = [ { times = night; } ];
          }
          {
            name = "fleet-night";
            time_intervals = [
              {
                times = fleetNight;
                location = config.time.timeZone;
              }
            ];
          }
        ];
        receivers = [
          { name = "null"; }
          (ntfyReceiver "ntfy" pageUrl)
          (ntfyReceiver "ntfy-improvements" improvementsUrl)
          (ntfyReceiver "ntfy-coordinator" coordinatorUrl)
          (ntfyReceiver "ntfy-owner" "${ntfy.url}/homelab-owner")
        ];
        inhibit_rules = [
          {
            source_matchers = [ "severity = critical" ];
            target_matchers = [ "severity =~ warning|info" ];
            equal = [
              "namespace"
              "alertname"
            ];
          }
          {
            source_matchers = [ "severity = warning" ];
            target_matchers = [ "severity = info" ];
            equal = [
              "namespace"
              "alertname"
            ];
          }
          {
            source_matchers = hostOff;
            target_matchers = [ ''node =~ ".+"'' ];
            equal = [ "node" ];
          }
          {
            source_matchers = [ "alertname = GpuTelemetryDown" ];
            target_matchers = [
              "alertname = TargetDown"
              ''job = "nvidia-gpu"''
            ];
          }
          {
            source_matchers = [ "alertname = StoreCacheDown" ];
            target_matchers = [
              "alertname = TargetDown"
              ''job = "store-cache"''
            ];
          }
          {
            source_matchers = [ "alertname = NodeExporterDown" ];
            target_matchers = [
              "alertname = TargetDown"
              ''job = "node-exporter"''
            ];
          }
          {
            source_matchers = [ "alertname = UnitOOMKilled" ];
            target_matchers = [ "alertname = NodeOOMKill" ];
            equal = [ "node" ];
          }
        ];
      };
    };

    sops.secrets."ntfy/publish_token".restartUnits = [ "alertmanager.service" ];

    systemd.services.alertmanager.serviceConfig = {
      RestartSec = 10;
      MemoryMax = "64M";
      LoadCredential = [ "ntfy-token:${config.sops.secrets."ntfy/publish_token".path}" ];
    };

    assertions = [
      {
        assertion = lib.elem "--cluster.listen-address=" config.services.prometheus.alertmanager.extraFlags;
        message = "modules/homelab/monitoring/alertmanager.nix: Alertmanager runs unclustered; rules/upstream/alertmanager.yaml leaves out the cluster alerts, so add them back with a second instance.";
      }
    ];
  };
}
