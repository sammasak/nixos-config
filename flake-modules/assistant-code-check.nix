{ config, lib, ... }:
let
  acer = config.flake.nixosConfigurations.acer-swift;
  test =
    seed:
    import ../tests/assistant-code-vm.nix {
      inherit seed;
      acerPkgs = acer.pkgs;
    };
  facts =
    c:
    let
      env = c.systemd.services.assistant.environment;
    in
    {
      interpreter = env.ENABLE_CODE_INTERPRETER or null;
      execution = env.CODE_EXECUTION_ENGINE or null;
      engine = env.CODE_INTERPRETER_ENGINE or null;
      friends = env.USER_PERMISSIONS_FEATURES_CODE_INTERPRETER or null;
      jupyterUnit = c.systemd.services ? assistant-jupyter;
      jupyterUrl = env ? CODE_EXECUTION_JUPYTER_URL;
    };
  want = {
    interpreter = "True";
    execution = "pyodide";
    engine = "pyodide";
    friends = "False";
    jupyterUnit = false;
    jupyterUrl = false;
  };
  withJupyter =
    (acer.extendModules { modules = [ { homelab.assistant.jupyter.enable = lib.mkForce true; } ]; })
    .config;
in
{
  assistantPins.codeExecution = {
    ENABLE_CODE_INTERPRETER = "True";
    CODE_INTERPRETER_ENGINE = "pyodide";
    USER_PERMISSIONS_FEATURES_CODE_INTERPRETER = "False";
  };
  perSystem =
    { pkgs, system, ... }:
    let
      codeCheck =
        name: c:
        pkgs.runCommand name
          {
            nativeBuildInputs = [ pkgs.jq ];
            facts = builtins.toJSON (facts c);
            want = builtins.toJSON want;
          }
          ''
            if ! jq -en --argjson f "$facts" --argjson w "$want" '$f == $w'; then
              echo "assistant-code-assertion: acer's code execution is not Pyodide only, admin-only, with no Jupyter backend: $facts"
              exit 1
            fi
            touch $out
          '';
    in
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        assistant-code-assertion = codeCheck "assistant-code-assertion" acer.config;
        assistant-code-assertion-seed = pkgs.testers.testBuildFailure' {
          name = "assistant-code-assertion-seed";
          drv = codeCheck "assistant-code-assertion-jupyter" withJupyter;
          expectedBuilderLogEntries = [
            "assistant-code-assertion: acer's code execution is not Pyodide only"
          ];
        };
        assistant-code-vm = test { };
        assistant-code-vm-network-seed = pkgs.testers.testBuildFailure' {
          name = "assistant-code-vm-network-seed";
          drv =
            (test {
              systemd.services =
                lib.genAttrs
                  [
                    "assistant-jupyter"
                    "assistant-jupyter-proxy"
                  ]
                  (_: {
                    serviceConfig.PrivateNetwork = lib.mkForce false;
                  });
            }).config.rawTestDerivation;
          expectedBuilderLogEntries = [
            "assistant-code-vm: the kernel reached a service or a path outside its sandbox"
          ];
        };
      };
    };
}
