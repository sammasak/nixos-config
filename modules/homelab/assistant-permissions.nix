{
  config,
  lib,
  pkgs,
  ...
}:
let
  permissions = {
    workspace = {
      knowledge = false;
      tools = false;
      tools_import = false;
      tools_export = false;
    };
    sharing = {
      tools = false;
      public_tools = false;
    };
    chat = {
      file_upload = false;
      tts = false;
    };
    features = {
      tether = false;
      web_search = false;
    };
  };
  expected =
    (pkgs.openWebuiSettings.render {
      settings.user = { inherit permissions; };
      secretFiles = { };
    }).environment;
  env = config.systemd.services.assistant.environment;
  overridden = lib.filter (n: env.${n} or null != expected.${n}) (lib.attrNames expected);
in
{
  imports = [ ./assistant-settings.nix ];

  config = lib.mkIf config.homelab.assistant.enable {
    homelab.assistant.settings.user = { inherit permissions; };

    assertions = [
      {
        assertion = overridden == [ ];
        message = "modules/homelab/assistant-permissions.nix: assistant.service's environment overrides a pinned Open WebUI setting: ${toString overridden}; the user role gets no workspace tools or knowledge, no tool sharing, no chat upload or speech, no web search and no Tether.";
      }
    ];
  };
}
