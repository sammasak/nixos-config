{ config, lib, ... }:
let
  acer = config.flake.nixosConfigurations.acer-swift;
  renderer = acer.pkgs.openWebuiSettings;
  permissionsKeys = [ "user.permissions" ];
  leaves = lib.filter (lib.hasPrefix "user.permissions.") (lib.attrNames renderer.registry.nested);
  alone =
    module:
    (lib.evalModules {
      modules = [
        ../modules/homelab/assistant-permissions.nix
        {
          options = {
            assertions = lib.mkOption { type = lib.types.listOf lib.types.unspecified; };
            homelab.assistant.enable = lib.mkEnableOption "the assistant";
            systemd.services = lib.mkOption {
              type = lib.types.attrsOf (
                lib.types.submodule {
                  options.environment = lib.mkOption {
                    type = lib.types.attrsOf lib.types.str;
                    default = { };
                  };
                }
              );
            };
          };
          config = {
            _module.args.pkgs = acer.pkgs;
            homelab.assistant.enable = true;
          };
        }
        module
      ];
    }).config;
  managedFacts = c: {
    managed = c.systemd.services.assistant.environment.OPEN_WEBUI_MANAGED_CONFIG or "";
  };
  unmanaged = alone {
    homelab.assistant.settings = lib.foldl' lib.recursiveUpdate { } (
      map (k: lib.setAttrByPath (lib.splitString "." k) (lib.mkForce null)) leaves
    );
    systemd.services.assistant.environment.USER_PERMISSIONS_CHAT_TTS = "False";
  };
  failed = config.flake.nixosConfigurations.lenovo._module.args.failedAssertions;
  guarded = lib.any (
    lib.hasInfix "overrides a pinned Open WebUI setting: USER_PERMISSIONS_CHAT_TTS;"
  );
  test =
    seed:
    import ../tests/assistant-tools-vm.nix {
      inherit seed;
      acerPkgs = acer.pkgs;
    };
in
{
  assistantManaged.permissions = permissionsKeys;
  perSystem =
    { pkgs, system, ... }:
    let
      managedCheck =
        name: c:
        pkgs.runCommand name
          {
            nativeBuildInputs = [ pkgs.jq ];
            facts = builtins.toJSON (managedFacts c);
            want = builtins.toJSON permissionsKeys;
          }
          ''
            file=$(jq -rn --argjson f "$facts" '$f.managed')
            if [ -z "$file" ] || ! jq -e --argjson w "$want" '$w - . == []' "$file"; then
              echo "assistant-permissions-managed: acer's Nix-managed Open WebUI settings lack the default user permissions: $file $facts"
              exit 1
            fi
            touch $out
          '';
    in
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        assistant-permissions-managed = managedCheck "assistant-permissions-managed" acer.config;
        assistant-permissions-managed-seed = pkgs.testers.testBuildFailure' {
          name = "assistant-permissions-managed-seed";
          drv = managedCheck "assistant-permissions-managed-raw" unmanaged;
          expectedBuilderLogEntries = [
            "assistant-permissions-managed: acer's Nix-managed Open WebUI settings lack the default user permissions"
          ];
        };
        assistant-permissions-settings-guard-seed =
          assert lib.assertMsg
            (
              guarded (
                failed (alone {
                  homelab.assistant.settings.user.permissions.chat.tts = lib.mkForce true;
                })
              )
              && failed (alone { }) == [ ]
              && !lib.any (lib.hasInfix "overrides a pinned Open WebUI setting") (failed acer.config)
            )
            "assistant-permissions-settings-guard-seed: turning user.permissions.chat.tts on through homelab.assistant.settings does not fail evaluation naming USER_PERMISSIONS_CHAT_TTS";
          pkgs.writeText "assistant-permissions-settings-guard-seed" "ok";
        assistant-permissions-vm-unmanaged-seed = pkgs.testers.testBuildFailure' {
          name = "assistant-permissions-vm-unmanaged-seed";
          drv =
            (test (
              { config, pkgs, ... }:
              {
                systemd.services.assistant.serviceConfig.Environment = "OPEN_WEBUI_MANAGED_CONFIG=${
                  pkgs.writeText "open-webui-managed-no-permissions.json" (
                    builtins.toJSON (
                      lib.remove "user.permissions"
                        (pkgs.openWebuiSettings.render {
                          inherit (config.homelab.assistant) settings;
                          secretFiles = { };
                        }).managed
                    )
                  )
                }";
              }
            )).config.rawTestDerivation;
          expectedBuilderLogEntries = [ "assistant-tools-vm: an admin changed the default user permissions" ];
        };
      };
    };
}
