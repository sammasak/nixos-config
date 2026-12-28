{ config, lib, ... }:
let
  acer = config.flake.nixosConfigurations.acer-swift;
  failed =
    env:
    map (a: a.message) (
      lib.filter (a: !a.assertion)
        (acer.extendModules {
          modules = [
            { systemd.services.assistant.environment = lib.mapAttrs (_: lib.mkForce) env; }
          ];
        }).config.assertions
    );
  fires = env: lib.any (lib.hasPrefix "modules/homelab/assistant-tools.nix") (failed env);
  test =
    seed:
    import ../tests/assistant-tools-vm.nix {
      inherit seed;
      acerPkgs = acer.pkgs;
    };
in
{
  assistantPins.toolSandbox = {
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
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        assistant-tools-vm = test { };
        assistant-tools-vm-seed = pkgs.testers.testBuildFailure' {
          name = "assistant-tools-vm-seed";
          drv =
            (test {
              assertions = lib.mkForce [ ];
              systemd.services.assistant.environment.ENABLE_TOOL_SANDBOX = lib.mkForce "False";
            }).config.rawTestDerivation;
          expectedBuilderLogEntries = [ "assistant-tools-vm: a tool read past the sandbox" ];
        };
        assistant-tools-assertion =
          assert lib.assertMsg
            (
              acer.config.systemd.services.assistant.environment.ENABLE_TOOL_SANDBOX or null == "True"
              && !fires { }
              && fires { ENABLE_FUNCTIONS = "True"; }
              && fires { HTTPS_PROXY = "http://192.0.2.1:3128"; }
            )
            "assistant-tools-assertion: acer's assistant does not pin the tool sandbox, or an assertion of modules/homelab/assistant-tools.nix does not fire when functions turn on or a proxy is set (the sandbox pins are in assistant-prompt-assertion)";
          pkgs.writeText "assistant-tools-assertion" "ok";
      };
    };
}
