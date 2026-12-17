# Let's Encrypt through Cloudflare DNS-01: the defaults every certificate inherits. Each use site declares its own
# certificate, group and reloads (adguardhome.nix, edge.nix).
{ config, lib, ... }:

let
  cfg = config.homelab.acme;
in
{
  options.homelab.acme.enable = lib.mkEnableOption "ACME certificate management";

  config = lib.mkIf cfg.enable {
    systemd.services = lib.concatMapAttrs (cert: _: {
      "acme-${cert}".restartIfChanged = false;
      "acme-order-renew-${cert}".serviceConfig = {
        RestartSteps = 5;
        RestartMaxDelaySec = "1d";
      };
    }) config.security.acme.certs;

    homelab.failurePages = lib.mapAttrs' (
      cert: _:
      lib.nameValuePair "acme-order-renew-${cert}" {
        unit = "acme-order-renew-${cert}";
        message = "ACME order or renewal of ${cert} failed, retrying from 15 min backing off to daily: journalctl -u acme-order-renew-${cert} on ${config.networking.hostName}";
      }
    ) config.security.acme.certs;

    sops.secrets."cloudflare/api_token" = {
      sopsFile = ../../secrets/homelab/cloudflare.yaml;
      mode = "0400";
    };

    security.acme = {
      acceptTerms = true;
      defaults = {
        email = "admin@sammasak.dev";
        dnsProvider = "cloudflare";

        # Use public DNS resolvers for SOA lookups so that cert renewal is not
        # coupled to local DNS infrastructure (AdGuard Home via Tailscale split
        # DNS). Without this, lego reads /etc/resolv.conf, gets Tailscale
        # MagicDNS (100.100.100.100), which routes sammasak.dev queries to
        # AdGuard Home (192.168.10.154). If AdGuard Home is down, lego cannot
        # find the zone and Cloudflare API fails.
        dnsResolver = "1.1.1.1:53";
        extraLegoFlags = [
          "--dns.resolvers"
          "8.8.8.8:53"
        ];

        credentialFiles = {
          "CLOUDFLARE_DNS_API_TOKEN_FILE" = config.sops.secrets."cloudflare/api_token".path;
        };
      };
    };
  };
}
