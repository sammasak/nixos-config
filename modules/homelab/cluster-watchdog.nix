# Alerting-pipeline watchdog on lenovo: it checks the Prometheus and Alertmanager listeners from another host, and
# publishes on success as well as failure (OnFailure pages, OnSuccess recovers and beats); see the heartbeat comment below.
{
  config,
  lib,
  pkgs,
  ...
}:

let
  inherit (config.sam.fleet) listeners;
  prometheus = listeners.prometheus.url;
  alertmanager = listeners.alertmanager.url;
in
{
  options.homelab.clusterWatchdog.topic = lib.mkOption {
    type = lib.types.strMatching "[A-Za-z0-9_-]{1,64}";
    default = "homelab-watchdog";
    description = "The ntfy topic on sam.fleet.ntfy.url that hears the watchdog's pages and heartbeat.";
  };

  config = {
    systemd.services =
      let
        publisher = {
          environment = {
            NTFY_URL = "${config.sam.fleet.ntfy.url}/${config.homelab.clusterWatchdog.topic}";
            NTFY_AUTH = config.sops.templates."ntfy-publish.header".path;
          };
          serviceConfig = {
            Type = "oneshot";
            User = "root";
            TimeoutStartSec = "90";
            StateDirectory = "cluster-watchdog";
          };
          path = [ pkgs.curl ];
          enableStrictShellChecks = true;
        };
      in
      {
        cluster-watchdog = {
          description = "Homelab alerting pipeline watchdog";
          wants = [ "network-online.target" ];
          after = [ "network-online.target" ];
          onFailure = [ "cluster-watchdog-page.service" ];
          onSuccess = [ "cluster-watchdog-ok.service" ];
          serviceConfig = {
            Type = "oneshot";
            User = "root";
            # Prevent a hung curl from blocking the next run.
            TimeoutStartSec = "90";
            StateDirectory = "cluster-watchdog";
          };
          # gnugrep is pinned rather than taken from the system path: a missing grep
          # would make the Watchdog check below fail closed and page for a healthy
          # pipeline.
          path = [
            pkgs.curl
            pkgs.gnugrep
          ];
          enableStrictShellChecks = true;
          script = ''
            : >"$STATE_DIRECTORY/current"
            failures=""

            if ! curl -sf -o /dev/null --max-time 10 "${prometheus}/-/ready"; then
              failures="$failures\n• Prometheus on ${listeners.prometheus.host} not ready"
            fi
            if ! curl -sf -o /dev/null --max-time 10 "${alertmanager}/-/ready"; then
              failures="$failures\n• Alertmanager on ${listeners.alertmanager.host} not ready"
            fi

            # Alertmanager's always-firing Watchdog alert is active: it goes quiet when Prometheus stops evaluating or
            # delivering, which /-/ready cannot see. Not piped: under pipefail a SIGPIPEd curl would page a healthy pipeline.
            am_alerts=$(curl -sf --max-time 10 \
              "${alertmanager}/api/v2/alerts?filter=alertname%3DWatchdog&active=true" \
              2>/dev/null) || true
            if ! grep -q '"Watchdog"' <<<"$am_alerts"; then
              failures="$failures\n• Alertmanager: Watchdog alert not active — alerting pipeline is down"
            fi

            printf '%s' "$failures" >"$STATE_DIRECTORY/current"
            [ -z "$failures" ]
          '';
        };

        cluster-watchdog-page = publisher // {
          description = "Page the homelab alerting pipeline watchdog's failures";
          script = ''
            # Pages when the failure set changes and repeats an unchanged one every
            # 6 h. The state moves only once ntfy took the page, so a failed send is
            # retried at the next run. Only the check's own exit 1 wrote this run's set; any other result
            # (a crash, or a setup failure before the script ran) is reported as the check failing.
            failures=""
            if [ "''${MONITOR_SERVICE_RESULT:-}" = exit-code ] && [ "''${MONITOR_EXIT_STATUS:-}" = 1 ]; then
              failures=$(cat "$STATE_DIRECTORY/current" 2>/dev/null) || true
            fi
            [ -n "$failures" ] || failures="\n• the watchdog check itself failed (''${MONITOR_SERVICE_RESULT:-unknown result}, status ''${MONITOR_EXIT_STATUS:-unknown}): journalctl -u cluster-watchdog"
            last="$STATE_DIRECTORY/failures"
            paged="$STATE_DIRECTORY/paged-at"
            before=$(cat "$last" 2>/dev/null) || true
            now=$(date +%s)
            paged_at=$(cat "$paged" 2>/dev/null) || paged_at=0
            node="${config.networking.hostName}"
            at=$(date -u '+%H:%M UTC')

            if [ "$failures" != "$before" ] || [ $((now - paged_at)) -ge 21600 ]; then
              title="Homelab alerting degraded"
              [ "$failures" = "$before" ] && title="Homelab alerting still degraded"
              if curl -sf \
                -H "Title: $title" \
                -H "Priority: high" \
                -H "Tags: warning,rotating_light" \
                -d "$(printf 'Health check failures:%b\n\nNode: %s\nTime: %s' "$failures" "$node" "$at")" \
                -H @"$NTFY_AUTH" "$NTFY_URL"; then
                printf '%s' "$failures" >"$last"
                echo "$now" >"$paged"
              fi
            fi
          '';
        };

        cluster-watchdog-ok = publisher // {
          description = "Report the homelab alerting pipeline watchdog's recovery and heartbeat";
          script = ''
            node="${config.networking.hostName}"
            at=$(date -u '+%H:%M UTC')
            if [ -s "$STATE_DIRECTORY/failures" ]; then
              curl -sf \
                -H "Title: Homelab alerting recovered" \
                -H "Tags: white_check_mark" \
                -d "$(printf 'All checks pass again.\n\nNode: %s\nTime: %s' "$node" "$at")" \
                -H @"$NTFY_AUTH" "$NTFY_URL" && rm -f "$STATE_DIRECTORY/failures" "$STATE_DIRECTORY/paged-at"
            fi
            # Heartbeat: silence would look the same as a dead watchdog. Priority min is kept but raises no notification.
            curl -sf \
              -H "Title: watchdog OK" \
              -H "Priority: min" \
              -H "Tags: heavy_check_mark" \
              -d "$(printf 'All checks passed.\n\nNode: %s\nTime: %s' "$node" "$at")" \
              -H @"$NTFY_AUTH" "$NTFY_URL" || true
          '';
        };
      };

    systemd.timers.cluster-watchdog = {
      wantedBy = [ "timers.target" ];
      description = "Homelab alerting pipeline watchdog — every 10 minutes";
      timerConfig = {
        OnCalendar = "*:0/10:00";
        Persistent = true;
      };
    };

    assertions = [
      {
        assertion = lib.all (l: lib.elem config.networking.hostName l.from) [
          listeners.prometheus
          listeners.alertmanager
        ];
        message = "modules/homelab/cluster-watchdog.nix: ${config.networking.hostName} must be in the `from` of sam.fleet.listeners.prometheus and .alertmanager, or their firewall drops its checks and it pages for a healthy pipeline.";
      }
    ];
  };
}
