{ ... }:
{
  imports = [
    ../homelab/adguardhome.nix
    ../homelab/acme.nix
    ../homelab/tailscale.nix
    ../homelab/ntfy.nix
    ../homelab/cluster-watchdog.nix
  ];

  sam = {
    noSuspend.enable = true;
    hangWatchdog.enable = true;
  };

  homelab = {
    dns = {
      enable = true;
      tls.enable = true;
    };
    acme.enable = true;
    ntfy.enable = true;
    tailscale.enable = true;
  };
}
