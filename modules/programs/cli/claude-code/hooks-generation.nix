skillsSrc:
{
  config,
  lib,
  pkgs,
  ...
}:
let
  header = config.sops.templates."ntfy-publish.header".path or null;
in
{
  config = lib.mkIf (config.sam.profile.devTools && header != null) {
    systemd.services.claude-hooks-generation = {
      description = "Pings homelab-improvements once per new Claude hook generation: running sessions keep the hooks they started with";
      wantedBy = [ "multi-user.target" ];
      wants = [ "network-online.target" ];
      after = [ "network-online.target" ];
      restartTriggers = [ "${skillsSrc}" ];
      serviceConfig = {
        Type = "oneshot";
        RemainAfterExit = true;
        DynamicUser = true;
        StateDirectory = "claude-hooks-generation";
        LoadCredential = [ "ntfy-auth:${header}" ];
      };
      script = ''
        state="$STATE_DIRECTORY/deployed-store"
        [ "$(cat "$state" 2>/dev/null)" = ${skillsSrc} ] && exit 0
        printf '%s' ${skillsSrc} > "$state"
        ${pkgs.curl}/bin/curl -fsS -m 5 \
          -H "Title: Claude hooks updated" -H "Priority: min" -H "Tags: wrench" -H @"$CREDENTIALS_DIRECTORY/ntfy-auth" \
          -d "New hook generation ${skillsSrc} deployed; running Claude sessions enforce their start-time generation until restarted." \
          ${config.sam.fleet.ntfy.url}/homelab-improvements >/dev/null 2>&1 || true
      '';
    };
  };
}
