{ config, lib, ... }:
let
  acer = config.flake.nixosConfigurations.acer-swift;
  test =
    seed:
    import ../tests/assistant-search-vm.nix {
      inherit seed;
      acerPkgs = acer.pkgs;
    };
in
{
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
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        assistant-search-vm = test { };
        assistant-search-vm-seed = pkgs.testers.testBuildFailure' {
          name = "assistant-search-vm-seed";
          drv =
            (test { services.searx.settings.search.formats = lib.mkForce [ "html" ]; })
            .config.rawTestDerivation;
          expectedBuilderLogEntries = [ "assistant-search-vm: SearXNG does not answer format=json" ];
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
