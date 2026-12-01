# Beside AdGuard on sam.fleet.ntfy.host, so pages reach the phone while the other hosts are down.
{ config, lib, ... }:

let
  inherit (lib)
    mkEnableOption
    mkIf
    mkOption
    mkRemovedOptionModule
    types
    ;
  cfg = config.homelab.ntfy;
  inherit (config.sam.fleet) ntfy lanCidr;
in
{
  imports = [
    (mkRemovedOptionModule [
      "homelab"
      "ntfy"
      "port"
    ] "Read sam.fleet.ntfy.port; the port is set in modules/core/fleet.nix only.")
  ];

  options.homelab.ntfy = {
    enable = mkEnableOption "ntfy.sh push notification server";

    baseUrl = mkOption {
      type = types.strMatching "https?://[a-zA-Z0-9.-]+(:[0-9]+)?";
      default = ntfy.url;
      defaultText = lib.literalExpression "config.sam.fleet.ntfy.url";
      example = "https://ntfy.sammasak.dev";
      description = "Base URL clients reach this server on, without a path or trailing slash (ntfy refuses a sub-path).";
    };
  };

  config = mkIf cfg.enable {
    services.ntfy-sh = {
      enable = true;
      settings = {
        base-url = cfg.baseUrl;
        listen-http = ":${toString ntfy.port}";
        cache-file = "/var/lib/ntfy-sh/cache.db";
        attachment-cache-dir = "/var/lib/ntfy-sh/attachments";
        # unauthenticated: reachable from lanCidr, the tailnet and the edge's ntfy site (edge.nix)
        auth-default-access = "read-write";
        # Caddy on acer proxies ntfy.sammasak.dev (edge.nix); a LAN client can spoof only its rate-limit key.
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
      };
    };

    networking.firewall = lib.getAttrs [ "extraInputRules" "extraCommands" ] (
      (import ../../lib/firewall.nix lib).mkDualBackendFirewall {
        nftComment = "public ${toString ntfy.port}";
        sources = [ lanCidr ];
        ports = [ ntfy.port ];
        interfaces = [ ];
        inherit (config.networking.firewall) backend;
      }
    );

    assertions = [
      {
        assertion = config.networking.hostName == ntfy.host;
        message = "modules/homelab/ntfy.nix runs on ${config.networking.hostName}, but sam.fleet.ntfy.host is ${ntfy.host}: every page would go to the wrong host.";
      }
    ];
  };
}
