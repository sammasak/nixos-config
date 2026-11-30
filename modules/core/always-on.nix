{ config, lib, ... }:
let
  cfg = config.sam.hangWatchdog;
in
{
  options.sam.hangWatchdog = {
    enable = lib.mkEnableOption "the hardware watchdog, so a host whose PID 1 hangs resets itself: the fleet has no BMC or remote power path. See vault: homelab/postmortems/2026-08-26-acer-swift-hang-during-lean-pass.md";
    timeout = lib.mkOption {
      type = lib.types.strMatching "[1-9][0-9]*(ms|s|min|h)" // {
        description = ''systemd time span: a positive integer and one of ms, s, min, h (e.g. "2min")'';
      };
      default = "2min";
      description = ''
        RuntimeWatchdogSec: how long PID 1 may go without pinging the watchdog before the board resets. Generous on
        purpose, so a loaded host is not reset. A clean poweroff or halt disarms the watchdog (systemd-shutdown), so
        a scheduled poweroff is never turned into a reboot; a reboot keeps it armed for RebootWatchdogSec, 5min.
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
        RebootWatchdogSec = "5min";
      };
    };
  };
}
