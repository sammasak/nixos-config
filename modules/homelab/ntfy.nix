# Beside AdGuard on sam.fleet.ntfy.host, so pages reach the phone while the other hosts are down.
{ config, lib, ... }:

let
  inherit (config.sam.fleet) ntfy domain;
  inherit (config.sops) placeholder;
  publisher = "fleet-publisher";
  owner = "lukas";
  fleetTopics = [
    "homelab-alerts"
    "homelab-watchdog"
    "homelab-improvements"
    "homelab-urgent"
  ];
in
{
  options.homelab.ntfy.enable = lib.mkEnableOption "ntfy.sh push notification server";

  config = lib.mkIf config.homelab.ntfy.enable {
    sops.secrets =
      lib.mapAttrs
        (_: file: {
          sopsFile = file;
          restartUnits = [ "ntfy-sh.service" ];
        })
        {
          "ntfy/publisher_hash" = ../../secrets/homelab/ntfy-publisher.yaml;
          "ntfy/publish_token" = ../../secrets/homelab/ntfy.yaml;
          "ntfy/owner_hash" = ../../secrets/homelab/ntfy-owner.yaml;
          "ntfy/owner_token" = ../../secrets/homelab/ntfy-owner.yaml;
        };
    sops.templates."ntfy.env" = {
      restartUnits = [ "ntfy-sh.service" ];
      content = ''
        NTFY_AUTH_USERS='${publisher}:${
          placeholder."ntfy/publisher_hash"
        }:user,${owner}:${placeholder."ntfy/owner_hash"}:user'
        NTFY_AUTH_TOKENS='${publisher}:${
          placeholder."ntfy/publish_token"
        }:fleet,${owner}:${placeholder."ntfy/owner_token"}:owner'
      '';
    };

    services.ntfy-sh = {
      enable = true;
      environmentFile = config.sops.templates."ntfy.env".path;
      settings = {
        base-url = "https://ntfy.${domain}";
        listen-http = ":${toString ntfy.port}";
        cache-file = "/var/lib/ntfy-sh/cache.db";
        # reachable from lanCidr, the tailnet and the edge's ntfy site (edge.nix); anyone writes all but fleetTopics
        auth-default-access = "read-write";
        auth-access = [
          "${owner}:*:read-write"
        ]
        ++ lib.concatMap (t: [
          "everyone:${t}:read-only"
          "${publisher}:${t}:read-write"
        ]) fleetTopics;
        # the edge's Caddy proxies ntfy.<domain> (edge.nix); a LAN client can spoof only its rate-limit key.
        behind-proxy = true;
        # journal-collector.nix's per-alert receipts need the trace "Received message" event, on one line
        log-format = "json";
        log-level-overrides = [ "message_delayed -> trace" ];
      };
    };

    systemd.services.ntfy-sh = {
      # never gives up: nothing can report this unit failed, since the alerts go through it
      startLimitIntervalSec = 0;
      serviceConfig = {
        Restart = "always";
        RestartSec = 5;
        RestartSteps = 5;
        RestartMaxDelaySec = "5min";
        ProtectHome = true;
        ProtectClock = true;
        ProtectHostname = true;
        ProtectProc = "invisible";
        LockPersonality = true;
        SystemCallArchitectures = "native";
        RestrictAddressFamilies = [
          "AF_INET"
          "AF_INET6"
          "AF_UNIX"
          "AF_NETLINK"
        ];
      };
    };

    sam.firewall.lanPorts = [ { inherit (ntfy) port; } ];

    assertions = [
      {
        assertion = config.networking.hostName == ntfy.host;
        message = "modules/homelab/ntfy.nix runs on ${config.networking.hostName}, but sam.fleet.ntfy.host is ${ntfy.host}: every page would go to the wrong host.";
      }
    ];
  };
}
