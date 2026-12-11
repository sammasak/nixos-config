{
  config,
  factsCheck,
  lib,
  pkgs,
  ...
}:

let
  inherit (lib) escapeShellArg escapeShellArgs;
  cfg = config.services.tailscale;
  tailscale = lib.getExe cfg.package;
  authKeyFile = config.sops.secrets."tailscale/authkey".path;
in
{
  imports = [
    ./sops.nix
    {
      sam.checks = lib.mkIf cfg.enable {
        tailscale = factsCheck pkgs "tailscale" ./test-tailscale.py {
          option = config.homelab.tailscale.enable;
          inherit (config.sam.fleet) lanCidr;
          inherit (cfg) extraSetFlags port;
          authKeyFile = cfg.authKeyFile or null;
          udpPorts = config.networking.firewall.allowedUDPPorts;
          restartIfChanged = config.systemd.services.tailscale-autoconnect.restartIfChanged or null;
          script = builtins.unsafeDiscardStringContext (
            config.systemd.services.tailscale-autoconnect.script or ""
          );
        };
      };
    }
  ];

  options.homelab.tailscale.enable = lib.mkEnableOption "the Tailscale subnet router advertising the LAN to the tailnet";

  config = lib.mkIf config.homelab.tailscale.enable {
    homelab.secrets.enable = true;

    sops.secrets."tailscale/authkey" = {
      sopsFile = ../../secrets/homelab/tailscale.yaml;
      owner = "root";
      mode = "0400";
    };

    services.tailscale = {
      enable = true;
      useRoutingFeatures = "server";
      openFirewall = true;
      extraSetFlags = [
        "--advertise-routes=${config.sam.fleet.lanCidr}"
        "--accept-routes"
        "--ssh"
      ];
    };

    systemd.services.tailscale-autoconnect = {
      description = "Join the Tailscale tailnet";
      after = [
        "network-online.target"
        "tailscaled.service"
      ];
      wants = [ "network-online.target" ];
      wantedBy = [ "multi-user.target" ];
      restartIfChanged = false;

      serviceConfig = {
        Type = "oneshot";
        RemainAfterExit = true;
        TimeoutStartSec = "5min";
      };

      enableStrictShellChecks = true;
      script = ''
        for _ in $(seq 1 60); do
          ${tailscale} status --json &>/dev/null && break
          echo "Waiting for tailscaled to start..."
          sleep 2
        done

        state=""; authUrl=""
        for _ in $(seq 1 15); do
          status="$(${tailscale} status --json)"
          state="$(printf '%s' "$status" | ${pkgs.jq}/bin/jq -r '.BackendState')"
          authUrl="$(printf '%s' "$status" | ${pkgs.jq}/bin/jq -r '.AuthURL // ""')"
          case "$state" in
            Running|Stopped|NeedsMachineAuth) break ;;
            NeedsLogin) [ -n "$authUrl" ] && break ;;
          esac
          sleep 1
        done

        notify() {
          ${pkgs.curl}/bin/curl -fsS -m 10 -X POST \
            -H "Title: Tailscale auth needs an operator" \
            -H "Tags: warning" -H "Priority: high" \
            -H @${escapeShellArg config.sops.templates."ntfy-publish.header".path} \
            -d "$1" ${escapeShellArg config.sam.fleet.pageUrl} || true
        }

        if [ "$state" = "Running" ]; then
          echo "Already authenticated; tailscaled-set applies the preferences."
          exit 0
        elif [ -n "$authUrl" ]; then
          echo "Interactive re-auth already pending; not passing the stored authkey." >&2
          echo "Finish the login in a browser: $authUrl" >&2
          notify "${config.networking.hostName}: interactive tailscale re-auth pending: $authUrl"
          exit 0
        fi

        echo "Authenticating with Tailscale..."
        if ! ${tailscale} up --authkey=file:${authKeyFile} ${escapeShellArgs cfg.extraSetFlags}; then
          echo "tailscale up failed (BackendState=$state). The likeliest cause is" >&2
          echo "that the authkey in ${authKeyFile} has expired, or was" >&2
          echo "single-use and is already consumed. Mint a fresh key in the" >&2
          echo "Tailscale admin console, update secrets/homelab/tailscale.yaml," >&2
          echo "rebuild, then run:" >&2
          echo "  systemctl restart tailscale-autoconnect" >&2
          notify "${config.networking.hostName}: tailscale authkey rejected (BackendState=$state); node logged out until re-auth"
        fi
      '';
    };

    environment.etc."systemd/network/99-default.link.d/tailscale-gro.conf".text =
      lib.generators.toINI { }
        {
          Link = {
            GenericReceiveOffloadUDPForwarding = true;
            GenericReceiveOffloadList = false;
          };
        };

    networking.firewall.trustedInterfaces = [ cfg.interfaceName ];
  };
}
