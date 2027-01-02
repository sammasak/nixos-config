{ config, lib, ... }:
let
  acer = config.flake.nixosConfigurations.acer-swift;
  test =
    seed:
    import ../tests/assistant-search-vm.nix {
      inherit seed;
      acerPkgs = acer.pkgs;
    };
  searchKeys = [
    "models.default_params"
    "web.search.bypass_embedding_and_retrieval"
    "web.search.bypass_web_loader"
    "web.search.enable"
    "web.search.engine"
    "web.search.result_count"
    "web.search.searxng_query_url"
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
    homelab.assistant.settings.web.search.result_count = lib.mkForce null;
    systemd.services.assistant.environment.WEB_SEARCH_RESULT_COUNT = "3";
  };
  overridden = extend { homelab.assistant.settings.web.search.result_count = lib.mkForce 5; };
  failed = config.flake.nixosConfigurations.lenovo._module.args.failedAssertions;
  guarded = lib.any (lib.hasInfix "overrides a pinned Open WebUI setting: WEB_SEARCH_RESULT_COUNT.");
in
{
  assistantManaged.search = searchKeys;
  assistantPins = {
    webSearch = {
      ENABLE_WEB_SEARCH = "True";
      WEB_SEARCH_ENGINE = "searxng";
      SEARXNG_QUERY_URL = "http://127.0.0.1:8888/search";
      WEB_SEARCH_RESULT_COUNT = "3";
      BYPASS_WEB_SEARCH_WEB_LOADER = "True";
      BYPASS_WEB_SEARCH_EMBEDDING_AND_RETRIEVAL = "True";
      DEFAULT_MODEL_PARAMS = ''{"function_calling":"native"}'';
      USER_PERMISSIONS_FEATURES_WEB_SEARCH = "False";
    };
    toolLoop = {
      CHAT_RESPONSE_MAX_TOOL_CALL_ITERATIONS = "8";
    };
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
            want = builtins.toJSON searchKeys;
          }
          ''
            fail() {
              echo "assistant-search-managed: acer's Nix-managed Open WebUI settings lack a web search key: $1 $facts"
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
        assistant-search-managed = managedCheck "assistant-search-managed" acer.config;
        assistant-search-managed-seed = pkgs.testers.testBuildFailure' {
          name = "assistant-search-managed-seed";
          drv = managedCheck "assistant-search-managed-raw" unmanaged;
          expectedBuilderLogEntries = [
            "assistant-search-managed: acer's Nix-managed Open WebUI settings lack a web search key"
          ];
        };
        assistant-search-settings-guard-seed =
          assert lib.assertMsg
            (
              guarded (failed overridden)
              && !(builtins.tryEval overridden.system.build.toplevel.drvPath).success
              && !lib.any (lib.hasInfix "overrides a pinned Open WebUI setting") (failed acer.config)
            )
            "assistant-search-settings-guard-seed: overriding web.search.result_count through homelab.assistant.settings does not fail evaluation naming WEB_SEARCH_RESULT_COUNT";
          pkgs.writeText "assistant-search-settings-guard-seed" "ok";
        assistant-search-vm = test { };
        assistant-search-vm-seed = pkgs.testers.testBuildFailure' {
          name = "assistant-search-vm-seed";
          drv =
            (test { services.searx.settings.search.formats = lib.mkForce [ "html" ]; })
            .config.rawTestDerivation;
          expectedBuilderLogEntries = [ "assistant-search-vm: SearXNG does not answer format=json" ];
        };
        assistant-search-vm-unmanaged-seed = pkgs.testers.testBuildFailure' {
          name = "assistant-search-vm-unmanaged-seed";
          drv =
            (test (
              { pkgs, ... }:
              {
                systemd.services.assistant.serviceConfig.Environment =
                  "OPEN_WEBUI_MANAGED_CONFIG=${pkgs.writeText "open-webui-managed-none.json" "[]"}";
              }
            )).config.rawTestDerivation;
          expectedBuilderLogEntries = [
            "assistant-search-vm: an admin changed a Nix-managed web search setting"
          ];
        };
        assistant-search-vm-engines-seed = pkgs.testers.testBuildFailure' {
          name = "assistant-search-vm-engines-seed";
          drv =
            (test {
              services.searx.settings.engines = lib.mkAfter [
                {
                  name = "seznam";
                  disabled = true;
                }
                {
                  name = "mwmbl";
                  disabled = true;
                }
              ];
            }).config.rawTestDerivation;
          expectedBuilderLogEntries = [
            "assistant-search-vm: the enabled general engines are not exactly the declared three"
          ];
        };
        assistant-search-vm-unpatched-seed = pkgs.testers.testBuildFailure' {
          name = "assistant-search-vm-unpatched-seed";
          drv =
            (test (
              { pkgs, ... }:
              {
                systemd.services.assistant.serviceConfig.ExecStart = lib.mkForce "${
                  lib.getExe (
                    pkgs.openWebui.overridePythonAttrs {
                      src = pkgs.fetchFromGitHub {
                        owner = "open-webui";
                        repo = "open-webui";
                        tag = "v0.14.3";
                        hash = "sha256-GQe3ETy15YefcNu089zRIjszoBKFA+9jK5j6guLluqg=";
                      };
                    }
                  )
                } serve --host 127.0.0.1 --port 8095";
              }
            )).config.rawTestDerivation;
          expectedBuilderLogEntries = [
            "assistant-search-vm: a web search under native function calling did not reach the model as one request with its results"
          ];
        };
      };
    };
}
