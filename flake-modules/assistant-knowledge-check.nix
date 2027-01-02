{ config, lib, ... }:
let
  acer = config.flake.nixosConfigurations.acer-swift;
  knowledgeKeys = [ "rag.bypass_embedding_and_retrieval" ];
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
    homelab.assistant.settings.rag.bypass_embedding_and_retrieval = lib.mkForce null;
    systemd.services.assistant.environment.BYPASS_EMBEDDING_AND_RETRIEVAL = "False";
  };
  overridden = extend {
    homelab.assistant.settings.rag.bypass_embedding_and_retrieval = lib.mkForce true;
  };
  failed = config.flake.nixosConfigurations.lenovo._module.args.failedAssertions;
  guarded = lib.any (
    lib.hasInfix "overrides a pinned Open WebUI setting: BYPASS_EMBEDDING_AND_RETRIEVAL;"
  );
in
{
  assistantManaged.knowledge = knowledgeKeys;
  assistantPins.retrieval = {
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
  perSystem =
    { pkgs, system, ... }:
    let
      managedCheck =
        name: c:
        pkgs.runCommand name
          {
            nativeBuildInputs = [ pkgs.jq ];
            facts = builtins.toJSON (managedFacts c);
            want = builtins.toJSON knowledgeKeys;
          }
          ''
            fail() {
              echo "assistant-knowledge-managed: acer's Nix-managed Open WebUI settings lack a knowledge key: $1 $facts"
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
        assistant-knowledge-managed = managedCheck "assistant-knowledge-managed" acer.config;
        assistant-knowledge-managed-seed = pkgs.testers.testBuildFailure' {
          name = "assistant-knowledge-managed-seed";
          drv = managedCheck "assistant-knowledge-managed-raw" unmanaged;
          expectedBuilderLogEntries = [
            "assistant-knowledge-managed: acer's Nix-managed Open WebUI settings lack a knowledge key"
          ];
        };
        assistant-knowledge-settings-guard-seed =
          assert lib.assertMsg
            (
              guarded (failed overridden)
              && !(builtins.tryEval overridden.system.build.toplevel.drvPath).success
              && !lib.any (lib.hasInfix "overrides a pinned Open WebUI setting") (failed acer.config)
            )
            "assistant-knowledge-settings-guard-seed: overriding rag.bypass_embedding_and_retrieval through homelab.assistant.settings does not fail evaluation naming BYPASS_EMBEDDING_AND_RETRIEVAL";
          pkgs.writeText "assistant-knowledge-settings-guard-seed" "ok";
      };
    };
}
