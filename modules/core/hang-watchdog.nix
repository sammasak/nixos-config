# A clean poweroff disarms the watchdog (PID 1 closes it before systemd-shutdown), so a scheduled poweroff never reboots.
# See vault: homelab/postmortems/2026-08-26-acer-swift-hang-during-lean-pass.md
# Manager keys, not the renamed systemd.watchdog.* aliases: those warn on every evaluation.
{ config, lib, ... }:
let
  runtime = "2min";
  reboot = "5min";
in
{
  options.sam.hangWatchdog.enable = lib.mkEnableOption ''
    the hardware watchdog, so a host whose PID 1 hangs resets itself: the fleet has no BMC or remote power path.
    PID 1 may go ${runtime} without pinging it (generous, so a loaded host is not reset), and a reboot keeps it armed for ${reboot}
  '';

  config.systemd.settings.Manager = lib.mkIf config.sam.hangWatchdog.enable {
    RuntimeWatchdogSec = runtime;
    RebootWatchdogSec = reboot;
  };
}
