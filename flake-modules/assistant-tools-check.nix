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
  toolsKeys = [
    "tools.sandbox.enable"
    "tools.sandbox.engine"
  ];
  extend = m: (acer.extendModules { modules = [ m ]; }).config;
  managedFacts = c: {
    managed = c.systemd.services.assistant.environment.OPEN_WEBUI_MANAGED_CONFIG or "";
    rendered =
      (acer.pkgs.openWebuiSettings.render {
        inherit (c.homelab.assistant) settings;
        secretFiles = { };
      }).managed;
  };
  unmanaged =
    key: name: value:
    extend {
      homelab.assistant.settings.tools.sandbox.${key} = lib.mkForce null;
      systemd.services.assistant.environment.${name} = value;
    };
  overridden =
    key: value: extend { homelab.assistant.settings.tools.sandbox.${key} = lib.mkForce value; };
  assertionsOf = config.flake.nixosConfigurations.lenovo._module.args.failedAssertions;
  guarded =
    name: c:
    lib.any (lib.hasInfix "overrides a pinned Open WebUI setting: ${name};") (assertionsOf c)
    && !(builtins.tryEval c.system.build.toplevel.drvPath).success;
in
{
  assistantManaged.tools = toolsKeys;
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
    let
      managedCheck =
        name: c:
        pkgs.runCommand name
          {
            nativeBuildInputs = [ pkgs.jq ];
            facts = builtins.toJSON (managedFacts c);
            want = builtins.toJSON toolsKeys;
          }
          ''
            fail() {
              echo "assistant-tools-managed: acer's Nix-managed Open WebUI settings lack a tool sandbox key: $1 $facts"
              exit 1
            }
            jq -en --argjson f "$facts" --argjson w "$want" '$w - $f.rendered == []' || fail "declared"
            file=$(jq -rn --argjson f "$facts" '$f.managed')
            [ -n "$file" ] || fail "no OPEN_WEBUI_MANAGED_CONFIG"
            jq -e --argjson w "$want" '$w - . == []' "$file" || fail "managed list"
            touch $out
          '';
      managedSeed =
        name: c:
        pkgs.testers.testBuildFailure' {
          inherit name;
          drv = managedCheck "${name}-raw" c;
          expectedBuilderLogEntries = [
            "assistant-tools-managed: acer's Nix-managed Open WebUI settings lack a tool sandbox key"
          ];
        };
    in
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        assistant-tools-managed = managedCheck "assistant-tools-managed" acer.config;
        assistant-tools-managed-seed = managedSeed "assistant-tools-managed-seed" (
          unmanaged "enable" "ENABLE_TOOL_SANDBOX" "True"
        );
        assistant-tools-managed-engine-seed = managedSeed "assistant-tools-managed-engine-seed" (
          unmanaged "engine" "TOOL_SANDBOX_ENGINE" "monty"
        );
        assistant-tools-settings-guard-seed =
          assert lib.assertMsg
            (
              guarded "ENABLE_TOOL_SANDBOX" (overridden "enable" false)
              && guarded "TOOL_SANDBOX_ENGINE" (overridden "engine" null)
              && !lib.any (lib.hasInfix "overrides a pinned Open WebUI setting") (assertionsOf acer.config)
            )
            "assistant-tools-settings-guard-seed: switching tools.sandbox.enable off or tools.sandbox.engine to null through homelab.assistant.settings does not fail evaluation naming ENABLE_TOOL_SANDBOX or TOOL_SANDBOX_ENGINE";
          pkgs.writeText "assistant-tools-settings-guard-seed" "ok";
        assistant-tools-vm = test { };
        assistant-tools-vm-seed = pkgs.testers.testBuildFailure' {
          name = "assistant-tools-vm-seed";
          drv =
            (test {
              assertions = lib.mkForce [ ];
              homelab.assistant.settings.tools.sandbox.enable = lib.mkForce false;
            }).config.rawTestDerivation;
          expectedBuilderLogEntries = [ "assistant-tools-vm: a tool read past the sandbox" ];
        };
        assistant-tools-vm-unmanaged-seed = pkgs.testers.testBuildFailure' {
          name = "assistant-tools-vm-unmanaged-seed";
          drv =
            (test (
              { pkgs, ... }:
              {
                systemd.services.assistant.serviceConfig.Environment =
                  "OPEN_WEBUI_MANAGED_CONFIG=${pkgs.writeText "open-webui-managed-none.json" "[]"}";
              }
            )).config.rawTestDerivation;
          expectedBuilderLogEntries = [ "assistant-tools-vm: an admin switched the tool sandbox off" ];
        };
        assistant-tools-vm-unmanaged-engine-seed = pkgs.testers.testBuildFailure' {
          name = "assistant-tools-vm-unmanaged-engine-seed";
          drv =
            (test {
              homelab.assistant.settings.tools.sandbox.engine = lib.mkForce null;
              systemd.services.assistant.environment.TOOL_SANDBOX_ENGINE = "monty";
            }).config.rawTestDerivation;
          expectedBuilderLogEntries = [
            "assistant-tools-vm: an admin import set tools.sandbox.engine to null: 200"
          ];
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
