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
    USER_PERMISSIONS_FEATURES_WEB_SEARCH = "False";
  };
  webSearch = {
    ENABLE_WEB_SEARCH = "True";
    WEB_SEARCH_ENGINE = "searxng";
    SEARXNG_QUERY_URL = "http://127.0.0.1:8888/search";
    WEB_SEARCH_RESULT_COUNT = "3";
    BYPASS_WEB_SEARCH_WEB_LOADER = "True";
    BYPASS_WEB_SEARCH_EMBEDDING_AND_RETRIEVAL = "True";
    DEFAULT_MODEL_PARAMS = ''{"function_calling":"legacy"}'';
  };
  retrieval = {
    BYPASS_EMBEDDING_AND_RETRIEVAL = "False";
    VECTOR_DB = "chroma";
    EMBEDDING_ENGINE = "openai";
    EMBEDDING_MODEL = "multilingual-e5-small";
    EMBEDDING_OPENAI_API_BASE_URL = "http://127.0.0.1:8116/v1";
    EMBEDDING_OPENAI_API_KEY = "";
    EMBEDDING_QUERY_PREFIX = "query: ";
    EMBEDDING_CONTENT_PREFIX = "passage: ";
    RERANKING_MODEL = "";
    ENABLE_HYBRID_SEARCH = "False";
    RETRIEVAL_FULL_CONTEXT = "False";
    USER_PERMISSIONS_WORKSPACE_KNOWLEDGE_ACCESS = "False";
    USER_PERMISSIONS_CHAT_FILE_UPLOAD = "False";
  };
  toolSandbox = {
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
  wanted = promptCut // ownerChoice // friendGuard // webSearch // retrieval // toolSandbox;
  pinnedMessage =
    name: lib.any (m: lib.hasInfix "overrides a pinned Open WebUI setting" m && lib.hasInfix name m);
  promptFacts =
    env:
    lib.mapAttrs (n: _: {
      value = env.${n} or null;
      pinned = pinnedMessage n (failed {
        ${n} = "seed";
      });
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
in
{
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
            if ! jq -en --argjson f "$facts" --argjson w "$want" '$f | to_entries | all(.value.pinned and .value.value == $w[.key])'; then
              echo "assistant-prompt-assertion: acer's assistant.service does not pin every setting that keeps built-in tool schemas, follow-ups, tags and query generation out of a chat, every feature the owner switched on (the 28 Dec admin export), web search through the local SearXNG, every retrieval setting of assistant-knowledge.nix and the tool sandbox: $facts"
              exit 1
            fi
            touch $out
          '';
    in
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
        assistant-prompt-assertion = promptCheck "assistant-prompt-assertion" acerEnv;
        assistant-prompt-assertion-seed = pkgs.testers.testBuildFailure' {
          name = "assistant-prompt-assertion-seed";
          drv = promptCheck "assistant-prompt-assertion-flipped" flippedEnv;
          expectedBuilderLogEntries = [ "assistant-prompt-assertion: acer's assistant.service does not pin" ];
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
}
