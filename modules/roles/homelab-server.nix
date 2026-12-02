{ ... }:
{
  imports = [
    ./base.nix
    ../homelab/adguardhome.nix
    ../homelab/acme.nix
    ../homelab/tailscale.nix
    ../homelab/ntfy.nix
    ../homelab/cluster-watchdog.nix
    ../homelab/nixos-rebuild-trigger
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

    # Grants non-interactive control-plane deploy, a deliberate trust choice.
    # See vault: homelab/decisions/ADR-024-nixos-rebuild-trigger-security-model.md
    nixosRebuildTrigger.enable = true;
  };
}
