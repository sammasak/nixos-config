{ config, lib, ... }:
let
  acer = config.flake.nixosConfigurations.acer-swift;
  ids = [
    "homelab-general"
    "homelab-svenska"
  ];
  test =
    seed:
    import ../tests/assistant-models-vm.nix {
      inherit seed;
      acerPkgs = acer.pkgs;
      inherit (acer.config.homelab.assistant) models;
    };
  facts =
    c:
    let
      unit = c.systemd.services.assistant;
    in
    {
      file = unit.environment.OPEN_WEBUI_MANAGED_MODELS or "";
      pre = toString (unit.serviceConfig.ExecStartPre or "");
      frontend = "FRONTEND_BUILD_DIR=${acer.pkgs.openWebui.frontend}/share/open-webui ";
      memoryMax = unit.serviceConfig.MemoryMax;
    };
  extend =
    module:
    (acer.extendModules {
      modules = [ module ];
    }).config;
in
{
  perSystem =
    { pkgs, system, ... }:
    let
      modelsCheck =
        name: c:
        let
          f = facts c;
        in
        pkgs.runCommand name
          {
            nativeBuildInputs = [ pkgs.jq ];
            facts = builtins.toJSON f;
            want = builtins.toJSON ids;
          }
          ''
            fail() {
              echo "assistant-models-assertion: acer's assistant.service does not declare exactly the presets ${toString ids} through the managed_models pre-start step on its own package, a system prompt is over 300 characters, or the cap moved: $1 $facts"
              exit 1
            }
            jq -en --argjson f "$facts" '$f.pre | endswith(" -m open_webui.utils.managed_models apply")' || fail "no pre-start step"
            jq -en --argjson f "$facts" '$f.pre | contains($f.frontend)' || fail "no frontend build dir"
            jq -en --argjson f "$facts" '$f.memoryMax == "1920M"' || fail "MemoryMax"
            jq -en --argjson f "$facts" '$f.file | startswith("/nix/store/")' || fail "no OPEN_WEBUI_MANAGED_MODELS"
            file=$(jq -rn --argjson f "$facts" '$f.file')
            jq -e --argjson w "$want" 'keys == $w and all(.[]; (.params.system | length) <= 300 and .adopt == false and .access_grants == [])' "$file" || fail "declared IDs"
            touch $out
          '';
    in
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        assistant-models-assertion = modelsCheck "assistant-models-assertion" acer.config;
        assistant-models-assertion-unset-seed = pkgs.testers.testBuildFailure' {
          name = "assistant-models-assertion-unset-seed";
          drv = modelsCheck "assistant-models-assertion-unset" (extend {
            homelab.assistant.models = lib.mkForce null;
          });
          expectedBuilderLogEntries = [
            "assistant-models-assertion: acer's assistant.service does not declare"
          ];
        };
        assistant-models-assertion-step-seed = pkgs.testers.testBuildFailure' {
          name = "assistant-models-assertion-step-seed";
          drv = modelsCheck "assistant-models-assertion-step" (extend {
            systemd.services.assistant.serviceConfig.ExecStartPre = lib.mkForce [ ];
          });
          expectedBuilderLogEntries = [ "no pre-start step" ];
        };
        assistant-models-vm = test { };
        assistant-models-vm-seed = pkgs.testers.testBuildFailure' {
          name = "assistant-models-vm-seed";
          drv =
            (test {
              systemd.services.assistant.serviceConfig.ExecStartPre = lib.mkForce [ ];
            }).config.rawTestDerivation;
          expectedBuilderLogEntries = [ "assistant-models-vm: the picker lacks a declared preset" ];
        };
      };
    };
}
