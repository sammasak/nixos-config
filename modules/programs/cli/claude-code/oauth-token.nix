{ config, lib, ... }:
{
  sops.secrets.claude_oauth_token = lib.mkIf config.sam.profile.devTools {
    sopsFile = ../../../../secrets/claude/oauth.yaml;
    owner = config.sam.profile.username;
    mode = "0400";
  };
}
