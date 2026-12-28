{ config, lib, ... }:
let
  env = config.systemd.services.assistant.environment;
  pinned = {
    ENABLE_TOOLS = "True";
    ENABLE_TOOL_SANDBOX = "True";
    TOOL_SANDBOX_ENGINE = "monty";
    ENABLE_PIP_INSTALL_FRONTMATTER_REQUIREMENTS = "False";
    ENABLE_LOCAL_WEB_FETCH = "False";
    USER_PERMISSIONS_WORKSPACE_TOOLS_ACCESS = "False";
    USER_PERMISSIONS_WORKSPACE_TOOLS_IMPORT = "False";
    USER_PERMISSIONS_WORKSPACE_TOOLS_EXPORT = "False";
    USER_PERMISSIONS_WORKSPACE_TOOLS_ALLOW_SHARING = "False";
    USER_PERMISSIONS_WORKSPACE_TOOLS_ALLOW_PUBLIC_SHARING = "False";
  };
  proxy = name: builtins.match "(http|https|all)_proxy" (lib.toLower name) != null;
in
{
  config = lib.mkIf config.homelab.assistant.enable {
    systemd.services.assistant.environment = pinned;

    assertions = [
      {
        assertion = lib.all (n: env.${n} or null == pinned.${n}) (lib.attrNames pinned);
        message = "modules/homelab/assistant-tools.nix: assistant.service's environment overrides a pinned Open WebUI setting: ${
          toString (lib.filter (n: env.${n} or null != pinned.${n}) (lib.attrNames pinned))
        }; a workspace tool runs only in the Monty sandbox, written by an admin.";
      }
      {
        assertion = env.ENABLE_FUNCTIONS or null == "False";
        message = "modules/homelab/assistant-tools.nix: Python tools are on, so ENABLE_FUNCTIONS must stay \"False\": a function runs with exec inside assistant.service, next to its secrets, and no sandbox covers it.";
      }
      {
        assertion = !lib.any proxy (lib.attrNames env);
        message = "modules/homelab/assistant-tools.nix: assistant.service's environment sets a proxy (${toString (lib.filter proxy (lib.attrNames env))}); a sandboxed tool's http_request trusts it and the proxy then skips the private-address check.";
      }
    ];
  };
}
