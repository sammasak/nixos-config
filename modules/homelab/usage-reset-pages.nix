{
  config,
  lib,
  pkgs,
  ...
}:
let
  user = config.sam.profile.username;
in
{
  systemd.user = {
    services.usage-reset-pages = {
      description = "Page the owner when the weekly Claude usage limit is 95 to 99 % used";
      unitConfig.ConditionUser = user;
      serviceConfig = {
        Type = "oneshot";
        TimeoutStartSec = 60;
        ExecStart = lib.escapeShellArgs [
          (lib.getExe pkgs.python3)
          "-I"
          "${../../scripts/usage-reset-pages.py}"
          "--claude"
          "%h/.cache/claude-code/rate-limits.json"
          "--state"
          "%S/usage-reset-pages/sent"
          "--url"
          "http://127.0.0.1:${toString config.services.devEnvironments.egress.ntfy.port}/homelab-owner"
        ];
      };
    };
    timers.usage-reset-pages = {
      wantedBy = [ "timers.target" ];
      unitConfig.ConditionUser = user;
      timerConfig = {
        OnCalendar = "*:0/5";
        AccuracySec = "30s";
      };
    };
  };
}
