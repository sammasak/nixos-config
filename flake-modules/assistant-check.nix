{ config, lib, ... }:
let
  acer = config.flake.nixosConfigurations.acer-swift;
  failed =
    env:
    map (a: a.message) (
      lib.filter (a: !a.assertion)
        (acer.extendModules {
          modules = [
            {
              imports = [ ../modules/homelab/assistant.nix ];
              homelab.assistant = {
                enable = true;
                secretsFile = lib.mkForce "/run/assistant.env";
              };
              systemd.services.assistant.environment = lib.mapAttrs (_: lib.mkForce) env;
            }
          ];
        }).config.assertions
    );
  bootstrapMessage = lib.any (lib.hasInfix "WEBUI_ADMIN_PASSWORD as a literal");
  promptCut = {
    DEFAULT_MODEL_METADATA = ''{"capabilities":{"builtin_tools":false}}'';
    ENABLE_FOLLOW_UP_GENERATION = "False";
    ENABLE_TAGS_GENERATION = "False";
    ENABLE_MEMORIES = "False";
    ENABLE_NOTES = "False";
    ENABLE_CANVAS = "False";
    ENABLE_ARTIFACTS = "False";
    ENABLE_CALENDAR = "False";
    ENABLE_AUTOMATIONS = "False";
    ENABLE_CODE_INTERPRETER = "False";
  };
  pinnedMessage =
    name: lib.any (m: lib.hasInfix "overrides a pinned Open WebUI setting" m && lib.hasInfix name m);
  test =
    seed:
    import ../tests/assistant-vm.nix {
      inherit seed;
      acerPkgs = acer.pkgs;
    };
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        assistant-vm = test { };
        assistant-vm-seed = pkgs.testers.testBuildFailure' {
          name = "assistant-vm-seed";
          drv =
            (test {
              systemd.services.assistant.serviceConfig.StateDirectory = lib.mkForce "open-webui";
            }).config.rawTestDerivation;
          expectedBuilderLogEntries = [ "assistant-vm: retired path or wrong unit paths" ];
        };
        assistant-password-assertion =
          assert lib.assertMsg
            (
              !bootstrapMessage (failed { })
              && bootstrapMessage (failed {
                ENABLE_PASSWORD_AUTH = "True";
              })
              && bootstrapMessage (failed {
                ENABLE_LOGIN_FORM = "True";
              })
            )
            "assistant-password-assertion: the bootstrap password assertion does not fire exactly when password sign-in or the login form is on";
          pkgs.writeText "assistant-password-assertion" "ok";
        assistant-prompt-assertion =
          assert lib.assertMsg
            (lib.all (
              n:
              acer.config.systemd.services.assistant.environment.${n} or null == promptCut.${n}
              && pinnedMessage n (failed {
                ${n} = "True";
              })
            ) (lib.attrNames promptCut))
            "assistant-prompt-assertion: acer's assistant.service does not pin every setting that keeps built-in tool schemas, follow-ups and tags out of a chat";
          pkgs.writeText "assistant-prompt-assertion" "ok";
        assistant-vm-password-seed = pkgs.testers.testBuildFailure' {
          name = "assistant-vm-password-seed";
          drv =
            (test {
              assertions = lib.mkForce [ ];
              systemd.services.assistant.environment.ENABLE_PASSWORD_AUTH = lib.mkForce "True";
            }).config.rawTestDerivation;
          expectedBuilderLogEntries = [ "assistant-vm: the bootstrap admin signs in with its password" ];
        };
        assistant-vm-guard-seed = pkgs.testers.testBuildFailure' {
          name = "assistant-vm-guard-seed";
          drv =
            (test {
              assertions = lib.mkForce [ ];
              systemd.services.assistant.environment.WEBUI_ADMIN_EMAIL = lib.mkForce "";
            }).config.rawTestDerivation;
          expectedBuilderLogEntries = [ "assistant-vm: a non-owner became admin on an empty database" ];
        };
      };
    };
}
