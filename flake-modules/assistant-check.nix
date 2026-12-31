{ config, lib, ... }:
let
  acer = config.flake.nixosConfigurations.acer-swift;
  extended =
    module:
    (acer.extendModules {
      modules = [
        {
          imports = [ ../modules/homelab/assistant.nix ];
          homelab.assistant = {
            enable = true;
            secretsFile = lib.mkForce "/run/assistant.env";
          };
        }
        module
      ];
    }).config;
  messages = c: map (a: a.message) (lib.filter (a: !a.assertion) c.assertions);
  failed =
    env:
    messages (extended {
      systemd.services.assistant.environment = lib.mapAttrs (_: lib.mkForce) env;
    });
  signinKeys = [
    "ldap.enable"
    "oauth.client_id"
    "oauth.enable_role_mapping"
    "oauth.enable_signup"
    "oauth.merge_accounts_by_email"
    "oauth.provider_name"
    "oauth.provider_url"
    "oauth.redirect_uri"
    "oauth.roles_claim"
    "oauth.scopes"
    "ui.default_user_role"
    "ui.enable_login_form"
  ];
  signinFacts = c: {
    managed = c.systemd.services.assistant.environment.OPEN_WEBUI_MANAGED_CONFIG or "";
    rendered =
      (acer.pkgs.openWebuiSettings.render {
        inherit (c.homelab.assistant) settings;
        secretFiles = { };
      }).managed;
  };
  signinUnmanaged = extended {
    homelab.assistant.settings.ui.default_user_role = lib.mkForce null;
    systemd.services.assistant.environment.DEFAULT_USER_ROLE = "pending";
  };
  signinUnlisted = extended {
    systemd.services.assistant.environment.OPEN_WEBUI_MANAGED_CONFIG =
      lib.mkForce "${acer.pkgs.writeText "open-webui-managed-none.json" "[]"}";
  };
  signinOverridden = extended {
    homelab.assistant.settings.ui.default_user_role = lib.mkForce "user";
  };
  signinGuarded = lib.any (lib.hasInfix "overrides a pinned Open WebUI setting: DEFAULT_USER_ROLE.");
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
  extend = m: (acer.extendModules { modules = [ m ]; }).config;
  flippedEnv =
    (extend {
      systemd.services.assistant.environment.ENABLE_TAGS_GENERATION = lib.mkForce "True";
    }).systemd.services.assistant.environment;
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
  unmanaged = extend {
    homelab.assistant.settings.memories.enable = lib.mkForce null;
    systemd.services.assistant.environment.ENABLE_MEMORIES = "True";
  };
  overridden = extend { homelab.assistant.settings.system_model.tags.enable = lib.mkForce true; };
  guarded = lib.any (lib.hasInfix "overrides a pinned Open WebUI setting: ENABLE_TAGS_GENERATION.");
in
{
  options.assistantPins = lib.mkOption {
    type = lib.types.attrsOf (lib.types.attrsOf lib.types.str);
    default = { };
    description = "Open WebUI settings acer's assistant.service must pin, by feature: each feature's check file adds its own set, and assistant-prompt-assertion requires every one pinned and holding this value; a name in two sets fails evaluation.";
  };
  config = {
    assistantManaged = {
      signin = signinKeys;
      toggles = toggleKeys;
    };
    assistantPins = {
      inherit promptCut ownerChoice friendGuard;
      signin = {
        ENABLE_LOGIN_FORM = "False";
        ENABLE_LDAP = "False";
        DEFAULT_USER_ROLE = "pending";
        ENABLE_OAUTH_ROLE_MANAGEMENT = "True";
        OAUTH_ROLES_CLAIM = "groups";
        ENABLE_OAUTH_SIGNUP = "True";
        OAUTH_MERGE_ACCOUNTS_BY_EMAIL = "False";
        OAUTH_PROVIDER_NAME = "Authentik";
        OAUTH_CLIENT_ID = "open-webui";
        OAUTH_SCOPES = "openid email profile";
        OPENID_PROVIDER_URL = "https://auth.sammasak.dev/application/o/open-webui/.well-known/openid-configuration";
        OPENID_REDIRECT_URI = "https://chat.sammasak.dev/oauth/oidc/callback";
      };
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
        signinCheck =
          name: c:
          pkgs.runCommand name
            {
              nativeBuildInputs = [ pkgs.jq ];
              facts = builtins.toJSON (signinFacts c);
              want = builtins.toJSON signinKeys;
            }
            ''
              fail() {
                echo "assistant-signin-managed: acer's Nix-managed Open WebUI settings lack a sign-in key: $1 $facts"
                exit 1
              }
              jq -en --argjson f "$facts" --argjson w "$want" '$w - $f.rendered == []' || fail "declared"
              file=$(jq -rn --argjson f "$facts" '$f.managed')
              [ -n "$file" ] || fail "no OPEN_WEBUI_MANAGED_CONFIG"
              jq -e --argjson w "$want" '$w - . == []' "$file" || fail "managed list"
              touch $out
            '';
        managedCheck =
          name: c:
          pkgs.runCommand name
            {
              nativeBuildInputs = [ pkgs.jq ];
              facts = builtins.toJSON (signinFacts c);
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
          assistant-signin-managed = signinCheck "assistant-signin-managed" acer.config;
          assistant-signin-managed-seed = pkgs.testers.testBuildFailure' {
            name = "assistant-signin-managed-seed";
            drv = signinCheck "assistant-signin-managed-raw" signinUnmanaged;
            expectedBuilderLogEntries = [
              "assistant-signin-managed: acer's Nix-managed Open WebUI settings lack a sign-in key: declared"
            ];
          };
          assistant-signin-managed-list-seed = pkgs.testers.testBuildFailure' {
            name = "assistant-signin-managed-list-seed";
            drv = signinCheck "assistant-signin-managed-unlisted" signinUnlisted;
            expectedBuilderLogEntries = [
              "assistant-signin-managed: acer's Nix-managed Open WebUI settings lack a sign-in key: managed list"
            ];
          };
          assistant-signin-settings-guard-seed =
            assert lib.assertMsg
              (
                signinGuarded (messages signinOverridden)
                && !(builtins.tryEval signinOverridden.system.build.toplevel.drvPath).success
                && !lib.any (lib.hasInfix "overrides a pinned Open WebUI setting") (messages acer.config)
              )
              "assistant-signin-settings-guard-seed: setting ui.default_user_role to user through homelab.assistant.settings does not fail evaluation naming DEFAULT_USER_ROLE";
            pkgs.writeText "assistant-signin-settings-guard-seed" "ok";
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
                guarded (messages overridden)
                && !(builtins.tryEval overridden.system.build.toplevel.drvPath).success
                && !lib.any (lib.hasInfix "overrides a pinned Open WebUI setting") (messages acer.config)
              )
              "assistant-toggles-settings-guard-seed: switching system_model.tags.enable on through homelab.assistant.settings does not fail evaluation naming ENABLE_TAGS_GENERATION";
            pkgs.writeText "assistant-toggles-settings-guard-seed" "ok";
          assistant-vm = test { };
          assistant-vm-signin-unmanaged-seed = pkgs.testers.testBuildFailure' {
            name = "assistant-vm-signin-unmanaged-seed";
            drv =
              (test (
                { pkgs, ... }:
                {
                  systemd.services.assistant.serviceConfig.Environment =
                    "OPEN_WEBUI_MANAGED_CONFIG=${pkgs.writeText "open-webui-managed-none.json" "[]"}";
                }
              )).config.rawTestDerivation;
            expectedBuilderLogEntries = [ "assistant-vm: an admin changed a Nix-managed sign-in setting" ];
          };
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
