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
      description = "Page the owner when a Claude or Codex usage limit is at 95 % or more";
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
          "--codex"
          "%h/.codex/sessions"
          "--state"
          "%S/usage-reset-pages/sent.json"
          "--url"
          "http://127.0.0.1:4112/homelab-owner"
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
