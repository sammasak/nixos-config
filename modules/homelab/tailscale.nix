# Tailscale subnet router: advertising the LAN CIDR is what makes every box on
# the LAN reachable from outside through a single node.
{
  config,
  lib,
  pkgs,
  ...
}:

let
  inherit (lib) escapeShellArg escapeShellArgs;
  authKeyFile = config.sops.secrets."tailscale/authkey".path;

  upFlags = [
    "--advertise-routes=${config.sam.fleet.lanCidr}"
    "--accept-routes"
    "--ssh"
  ];
in
{
  imports = [ ./sops.nix ];

  config = {
    homelab.secrets.enable = true;

    sops.secrets."tailscale/authkey" = {
      sopsFile = ../../secrets/homelab/tailscale.yaml;
      owner = "root";
      mode = "0400";
    };

    services.tailscale = {
      enable = true;
      useRoutingFeatures = "server";
    };

    systemd.services.tailscale-autoconnect = {
      description = "Join the Tailscale tailnet";
      after = [
        "network-online.target"
        "tailscaled.service"
      ];
      wants = [ "network-online.target" ];
      wantedBy = [ "multi-user.target" ];

      # Without this, a switch restarts the unit and a dead authkey or pending
      # re-auth fails the WHOLE activation (exit 4 → the rebuild trigger rolls
      # back), holding every deploy hostage to tailnet auth state. Unit changes
      # apply on next boot or a manual `systemctl restart tailscale-autoconnect`
      # — restart, not start: RemainAfterExit leaves the unit active, and start
      # on an active unit is a no-op.
      restartIfChanged = false;

      serviceConfig = {
        Type = "oneshot";
        RemainAfterExit = true;
        # A wedged tailscaled must not leave this unit stuck in "activating".
        TimeoutStartSec = "5min";
      };

      enableStrictShellChecks = true;
      script = ''
        # Wait for tailscaled's LocalAPI (bounded — see TimeoutStartSec).
        # --json: the plain form exits 1 while merely logged out, which reads
        # as "daemon not up" and burns the whole loop before every re-auth.
        for _ in $(seq 1 60); do
          ${pkgs.tailscale}/bin/tailscale status --json &>/dev/null && break
          echo "Waiting for tailscaled to start..."
          sleep 2
        done

        # The LocalAPI answers before the control round trip that mints an
        # AuthURL on node-key expiry; snapshotting too early misses the URL and
        # the stored key then stomps the pending re-auth. Wait for the backend
        # to settle, and give NeedsLogin a bounded window to produce its URL —
        # a never-registered node stays URL-less and falls through to the key.
        state=""; authUrl=""
        for _ in $(seq 1 15); do
          status="$(${pkgs.tailscale}/bin/tailscale status --json)"
          state="$(printf '%s' "$status" | ${pkgs.jq}/bin/jq -r '.BackendState')"
          authUrl="$(printf '%s' "$status" | ${pkgs.jq}/bin/jq -r '.AuthURL // ""')"
          case "$state" in
            Running|Stopped|NeedsMachineAuth) break ;;
            NeedsLogin) [ -n "$authUrl" ] && break ;;
          esac
          sleep 1
        done

        upFlags=( ${escapeShellArgs upFlags} )
        usedAuthKey=""

        notify() {
          ${pkgs.curl}/bin/curl -fsS -m 10 -X POST \
            -H "Title: Tailscale auth needs an operator" \
            -H "Tags: warning" -H "Priority: high" \
            -d "$1" ${escapeShellArg config.sam.fleet.pageUrl} || true
        }

        # Operator-actionable auth states exit 0: a failed wanted unit is
        # started (not restarted, so restartIfChanged cannot help) by every
        # switch, so exiting 1 here fails whole activations (exit 4 → the
        # rebuild trigger rolls back) until a human re-auths. The page below
        # and the journal carry the signal instead.
        if [ "$state" = "Running" ]; then
          echo "Already authenticated. Reapplying preferences..."
        elif [ -n "$authUrl" ]; then
          echo "Interactive re-auth already pending; not passing the stored authkey." >&2
          echo "Finish the login in a browser: $authUrl" >&2
          notify "${config.networking.hostName}: interactive tailscale re-auth pending: $authUrl"
          exit 0
        else
          echo "Authenticating with Tailscale..."
          upFlags+=( --authkey=file:${authKeyFile} )
          usedAuthKey=1
        fi

        if ! ${pkgs.tailscale}/bin/tailscale up "''${upFlags[@]}"; then
          if [ -n "$usedAuthKey" ]; then
            echo "tailscale up failed (BackendState=$state). The likeliest cause is" >&2
            echo "that the authkey in ${authKeyFile} has expired, or was" >&2
            echo "single-use and is already consumed. Mint a fresh key in the" >&2
            echo "Tailscale admin console, update secrets/homelab/tailscale.yaml," >&2
            echo "rebuild, then run:" >&2
            echo "  systemctl restart tailscale-autoconnect" >&2
            notify "${config.networking.hostName}: tailscale authkey rejected (BackendState=$state); node logged out until re-auth"
            exit 0
          else
            echo "tailscale up failed while reapplying preferences; no authkey was" >&2
            echo "involved. Inspect 'tailscale status' and 'journalctl -u tailscaled'." >&2
            exit 1
          fi
        fi
      '';
    };

    # https://tailscale.com/s/ethtool-config-udp-gro, as a drop-in to udev's default .link: every link it matches keeps
    # its naming policy, and a NIC that appears after boot is tuned too.
    environment.etc."systemd/network/99-default.link.d/tailscale-gro.conf".text =
      lib.generators.toINI { }
        {
          Link = {
            GenericReceiveOffloadUDPForwarding = true;
            GenericReceiveOffloadList = false;
          };
        };

    networking.firewall = {
      trustedInterfaces = [ "tailscale0" ];

      # 41641 is tailscaled's default UDP port.
      allowedUDPPorts = [ config.services.tailscale.port ];
    };
  };
}
