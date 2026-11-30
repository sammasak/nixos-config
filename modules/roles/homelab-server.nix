{ ... }:
{
  imports = [
    ./base.nix
    ../core/no-suspend.nix
    ../homelab/adguardhome.nix
    ../homelab/acme.nix
    ../homelab/tailscale.nix
    ../homelab/ntfy.nix
    ../homelab/cluster-watchdog.nix
    ../homelab/nixos-rebuild-trigger
  ];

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

  # Self-reboot on a hang, as there is no BMC or remote power path; the timeouts are generous on purpose.
  # See vault: homelab/postmortems/2026-08-26-acer-swift-hang-during-lean-pass.md
  # Not systemd.watchdog.*: those are renamed aliases that warn on every evaluation.
  systemd.settings.Manager = {
    RuntimeWatchdogSec = "2min";
    RebootWatchdogSec = "5min";
  };
}
