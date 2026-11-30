# A clean poweroff disarms the watchdog (PID 1 closes it before systemd-shutdown), so a scheduled poweroff never reboots.
# See vault: homelab/postmortems/2026-08-26-acer-swift-hang-during-lean-pass.md
{ config, lib, ... }:
{
  options.sam.hangWatchdog.enable = lib.mkEnableOption ''
    the hardware watchdog, so a host whose PID 1 hangs resets itself: the fleet has no BMC or remote power path.
    PID 1 may go 2min without pinging it (generous, so a loaded host is not reset), and a reboot keeps it armed for 5min.
    Written to systemd.settings.Manager, not the renamed systemd.watchdog.* aliases, which warn on every evaluation
  '';

  config.systemd.settings.Manager = lib.mkIf config.sam.hangWatchdog.enable {
    RuntimeWatchdogSec = "2min";
    RebootWatchdogSec = "5min";
  };
}
