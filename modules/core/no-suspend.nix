{ config, lib, ... }:
let
  cfg = config.sam.hangWatchdog;
  rebootTimeout = "5min";
in
{
  options.sam.hangWatchdog = {
    enable = lib.mkEnableOption "the hardware watchdog, so a host whose PID 1 hangs resets itself: the fleet has no BMC or remote power path. See vault: homelab/postmortems/2026-08-26-acer-swift-hang-during-lean-pass.md";
    timeout = lib.mkOption {
      type = lib.types.strMatching "([3-9][0-9]|[1-9][0-9]{2,})s|[1-9][0-9]*(min|h)" // {
        description = ''systemd time span of at least 30s: an integer and one of s, min, h (e.g. "2min")'';
      };
      default = "2min";
      description = ''
        RuntimeWatchdogSec: how long PID 1 may go without pinging the watchdog before the board resets. Generous on
        purpose, so a loaded host is not reset. A clean poweroff or halt disarms the watchdog (PID 1 closes it before
        it execs systemd-shutdown), so a scheduled poweroff is never turned into a reboot; a reboot keeps it armed
        for RebootWatchdogSec, ${rebootTimeout}. Written to systemd.settings.Manager, not the renamed
        systemd.watchdog.* aliases, which warn on every evaluation.
      '';
    };
  };

  config = {
    services.logind.settings.Login = {
      HandleLidSwitch = "ignore";
      HandleLidSwitchExternalPower = "ignore";
      HandleLidSwitchDocked = "ignore";
      IdleAction = "ignore";
      HandlePowerKey = "poweroff";
    };

    systemd = {
      targets = {
        sleep.enable = false;
        suspend.enable = false;
        hibernate.enable = false;
        hybrid-sleep.enable = false;
      };

      settings.Manager = lib.mkIf cfg.enable {
        RuntimeWatchdogSec = cfg.timeout;
        RebootWatchdogSec = rebootTimeout;
      };
    };
  };
}
