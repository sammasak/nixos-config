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

  sam.noSuspend.enable = true;

  homelab = {
    dns = {
      enable = true;
      tls.enable = true;
    };
    acme.enable = true;
    ntfy.enable = true;

    # Grants non-interactive control-plane deploy, a deliberate trust choice.
    # See vault: homelab/decisions/ADR-024-nixos-rebuild-trigger-security-model.md
    nixosRebuildTrigger.enable = true;
  };

  # Self-reboot on a hang: no BMC or remote power path. The timeouts are generous on purpose.
  # Not systemd.watchdog.*: renamed aliases that warn on every evaluation.
  # See vault: homelab/postmortems/2026-08-26-acer-swift-hang-during-lean-pass.md
  systemd.settings.Manager = {
    RuntimeWatchdogSec = "2min";
    RebootWatchdogSec = "5min";
  };
}
