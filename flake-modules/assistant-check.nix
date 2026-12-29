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
    DEFAULT_MODEL_METADATA = builtins.toJSON {
      capabilities = {
        builtin_tools = false;
        file_context = true;
      };
    };
    ENABLE_RETRIEVAL_QUERY_GENERATION = "False";
    ENABLE_FOLLOW_UP_GENERATION = "False";
    ENABLE_TAGS_GENERATION = "False";
    ENABLE_CODE_INTERPRETER = "False";
  };
  ownerChoice = {
    ENABLE_MEMORIES = "True";
    ENABLE_NOTES = "True";
    ENABLE_CANVAS = "True";
    ENABLE_ARTIFACTS = "True";
    ENABLE_CALENDAR = "True";
    ENABLE_AUTOMATIONS = "True";
    ENABLE_TETHER = "True";
    ENABLE_APPS = "True";
    ENABLE_CHANNELS = "True";
    ENABLE_COMMENTS = "True";
    ENABLE_TASKS = "True";
    ENABLE_CONTEXT_COMPACTION = "True";
    CONTEXT_COMPACTION_TOKEN_CAP = "80000";
  };
  friendGuard = {
    USER_PERMISSIONS_FEATURES_TETHER = "False";
  };
  wanted = lib.foldl' (
    acc: set:
    assert lib.assertMsg (builtins.intersectAttrs acc set == { })
      "assistant-prompt-assertion: two features pin ${toString (lib.attrNames (builtins.intersectAttrs acc set))}";
    acc // set
  ) { } (lib.attrValues config.assistantPins);
  namesAfter =
    marker: chars: m:
    let
      parts = lib.splitString marker m;
    in
    lib.optionals (lib.length parts > 1) (
      lib.splitString " " (lib.head (builtins.match "([${chars} ]*).*" (lib.last parts)))
    );
  pinnedNames = lib.concatMap (
    m:
    namesAfter "overrides a pinned Open WebUI setting: " "A-Za-z0-9_" m
    ++ namesAfter "whose environment variable " "A-Z0-9_" m
  ) (failed (lib.mapAttrs (_: _: "seed") wanted));
  promptFacts =
    env:
    lib.mapAttrs (n: _: {
      value = env.${n} or null;
      pinned = lib.elem n pinnedNames;
    }) wanted;
  acerEnv = acer.config.systemd.services.assistant.environment;
  flippedEnv =
    (acer.extendModules {
      modules = [
        { systemd.services.assistant.environment.ENABLE_TAGS_GENERATION = lib.mkForce "True"; }
      ];
    }).config.systemd.services.assistant.environment;
  test =
    seed:
    import ../tests/assistant-vm.nix {
      inherit seed;
      acerPkgs = acer.pkgs;
    };
  toggleKeys = [
    "apps.enable"
    "artifacts.enable"
    "audio.realtime.enabled"
    "audio.stt.engine"
    "audio.stt.whisper_model"
    "automations.enable"
    "calendar.enable"
    "canvas.enable"
    "channels.enable"
    "chat.context_compaction.enable"
    "chat.context_compaction.token_cap"
    "code_execution.enable"
    "code_execution.engine"
    "code_interpreter.enable"
    "comments.enable"
    "google_drive.enable"
    "image_generation.enable"
    "image_generation.prompt.enable"
    "images.edit.enable"
    "memories.enable"
    "models.default_metadata"
    "notes.enable"
    "ollama.enable"
    "onedrive.enable"
    "openai.enable"
    "subagents.enable"
    "system_model.follow_up.enable"
    "system_model.query.retrieval.enable"
    "system_model.query.search.enable"
    "system_model.tags.enable"
    "tasks.enable"
    "tether.enable"
    "ui.banners"
    "ui.enable_community_sharing"
    "video_generation.enable"
    "webui.url"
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
  unmanaged = extend {
    homelab.assistant.settings.memories.enable = lib.mkForce null;
    systemd.services.assistant.environment.ENABLE_MEMORIES = "True";
  };
  overridden = extend { homelab.assistant.settings.system_model.tags.enable = lib.mkForce true; };
  assertionsOf = c: map (a: a.message) (lib.filter (a: !a.assertion) c.assertions);
  guarded = lib.any (lib.hasInfix "overrides a pinned Open WebUI setting: ENABLE_TAGS_GENERATION.");
in
{
  options.assistantPins = lib.mkOption {
    type = lib.types.attrsOf (lib.types.attrsOf lib.types.str);
    default = { };
    description = "Open WebUI settings acer's assistant.service must pin, by feature: each feature's check file adds its own set, and assistant-prompt-assertion requires every one pinned and holding this value; a name in two sets fails evaluation.";
  };
  config = {
    assistantManaged.toggles = toggleKeys;
    assistantPins = {
      inherit promptCut ownerChoice friendGuard;
    };
    perSystem =
      { pkgs, system, ... }:
      let
        promptCheck =
          name: env:
          pkgs.runCommand name
            {
              nativeBuildInputs = [ pkgs.jq ];
              facts = builtins.toJSON (promptFacts env);
              want = builtins.toJSON wanted;
            }
            ''
              if ! jq -en --argjson f "$facts" --argjson w "$want" '$f | to_entries | length > 0 and all(.value.pinned and .value.value == $w[.key])'; then
                wrong=$(jq -rn --argjson f "$facts" --argjson w "$want" '[$f | to_entries[] | select((.value.pinned and .value.value == $w[.key]) | not) | .key] | join(" ")')
                echo "assistant-prompt-assertion: acer's assistant.service does not pin every setting of ${toString (lib.attrNames config.assistantPins)} (each set is beside its feature's check); wrong: $wrong; $facts"
                exit 1
              fi
              touch $out
            '';
        managedCheck =
          name: c:
          pkgs.runCommand name
            {
              nativeBuildInputs = [ pkgs.jq ];
              facts = builtins.toJSON (managedFacts c);
              want = builtins.toJSON toggleKeys;
            }
            ''
              fail() {
                echo "assistant-toggles-managed: acer's Nix-managed Open WebUI settings lack a feature toggle: $1 $facts"
                exit 1
              }
              jq -en --argjson f "$facts" --argjson w "$want" '$w - $f.rendered == []' || fail "declared"
              file=$(jq -rn --argjson f "$facts" '$f.managed')
              [ -n "$file" ] || fail "no OPEN_WEBUI_MANAGED_CONFIG"
              jq -e --argjson w "$want" '$w - . == []' "$file" || fail "managed list"
              touch $out
            '';
      in
      {
        checks = lib.optionalAttrs (system == "x86_64-linux") {
          assistant-toggles-managed = managedCheck "assistant-toggles-managed" acer.config;
          assistant-toggles-managed-seed = pkgs.testers.testBuildFailure' {
            name = "assistant-toggles-managed-seed";
            drv = managedCheck "assistant-toggles-managed-raw" unmanaged;
            expectedBuilderLogEntries = [
              "assistant-toggles-managed: acer's Nix-managed Open WebUI settings lack a feature toggle"
            ];
          };
          assistant-toggles-settings-guard-seed =
            assert lib.assertMsg
              (
                guarded (assertionsOf overridden)
                && !(builtins.tryEval overridden.system.build.toplevel.drvPath).success
                && !lib.any (lib.hasInfix "overrides a pinned Open WebUI setting") (assertionsOf acer.config)
              )
              "assistant-toggles-settings-guard-seed: switching system_model.tags.enable on through homelab.assistant.settings does not fail evaluation naming ENABLE_TAGS_GENERATION";
            pkgs.writeText "assistant-toggles-settings-guard-seed" "ok";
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
          assistant-prompt-assertion = promptCheck "assistant-prompt-assertion" acerEnv;
          assistant-prompt-assertion-seed = pkgs.testers.testBuildFailure' {
            name = "assistant-prompt-assertion-seed";
            drv = promptCheck "assistant-prompt-assertion-flipped" flippedEnv;
            expectedBuilderLogEntries = [
              "assistant-prompt-assertion: acer's assistant.service does not pin"
              "wrong: ENABLE_TAGS_GENERATION;"
            ];
          };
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
          assistant-vm-persistent-seed = pkgs.testers.testBuildFailure' {
            name = "assistant-vm-persistent-seed";
            drv =
              (test {
                assertions = lib.mkForce [ ];
                systemd.services.assistant.environment.ENABLE_PERSISTENT_CONFIG = lib.mkForce "True";
              }).config.rawTestDerivation;
            expectedBuilderLogEntries = [ "assistant-vm: an admin write reached the database" ];
          };
          assistant-vm-knowledge-seed = pkgs.testers.testBuildFailure' {
            name = "assistant-vm-knowledge-seed";
            drv =
              (test {
                services.llama-cpp.settings = lib.mkForce (
                  acer.config.services.llama-cpp.settings // { model = "/var/empty/multilingual-e5-small.gguf"; }
                );
              }).config.rawTestDerivation;
            expectedBuilderLogEntries = [
              "assistant-vm: knowledge retrieval failed offline: the embedding server"
            ];
          };
          assistant-vm-embed-port-seed = pkgs.testers.testBuildFailure' {
            name = "assistant-vm-embed-port-seed";
            drv = (test { homelab.assistant.backendPorts = lib.mkForce [ ]; }).config.rawTestDerivation;
            expectedBuilderLogEntries = [
              "assistant-vm: a local user other than root and assistant reached the embedding server"
            ];
          };
          assistant-vm-whisper-seed = pkgs.testers.testBuildFailure' {
            name = "assistant-vm-whisper-seed";
            drv =
              (test {
                assertions = lib.mkForce [ ];
                systemd.services.assistant.environment.WHISPER_MODEL = lib.mkForce "small";
              }).config.rawTestDerivation;
            expectedBuilderLogEntries = [
              "assistant-vm: speech to text failed offline"
              "outgoing traffic has been disabled"
            ];
          };
        };
      };
  };
}
