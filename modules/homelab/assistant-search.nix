{
  config,
  lib,
  pkgs,
  ...
}:
let
  port = 8888;
  inherit (lib) mkOption types;
  braveKeyFile = config.homelab.assistant.search.braveKeyFile;
  brave = braveKeyFile != null;
  keyless = [
    "bing"
    "seznam"
    "mwmbl"
  ];
  engines = keyless ++ lib.optional brave "braveapi";
  secret = "/run/assistant-search.env";
  nft = lib.getExe pkgs.nftables;
  table = pkgs.writeText "assistant-search-port.nft" ''
    table inet assistant-search-port
    delete table inet assistant-search-port
    table inet assistant-search-port {
      chain output {
        type filter hook output priority filter; policy accept;
        ip daddr 127.0.0.1 tcp dport ${toString port} meta skuid != { root, assistant } reject with tcp reset
      }
    }
  '';
  pinned = {
    ENABLE_WEB_SEARCH = "True";
    WEB_SEARCH_ENGINE = "searxng";
    SEARXNG_QUERY_URL = "http://127.0.0.1:${toString port}/search";
    WEB_SEARCH_RESULT_COUNT = "3";
    BYPASS_WEB_SEARCH_WEB_LOADER = "True";
    BYPASS_WEB_SEARCH_EMBEDDING_AND_RETRIEVAL = "True";
    USER_PERMISSIONS_FEATURES_WEB_SEARCH = "False";
    DEFAULT_MODEL_PARAMS = builtins.toJSON { function_calling = "native"; };
    CHAT_RESPONSE_MAX_TOOL_CALL_ITERATIONS = "8";
  };
  env = config.systemd.services.assistant.environment;
  overridden = lib.filter (n: env.${n} or null != pinned.${n}) (lib.attrNames pinned);
  after = {
    requires = [ "assistant-search-secret.service" ];
    after = [ "assistant-search-secret.service" ];
  };
in
{
  imports = [ ./assistant.nix ];

  options.homelab.assistant.search.braveKeyFile = mkOption {
    type = types.nullOr (types.strMatching "/.+");
    default = null;
    description = "An environment file outside the store with BRAVE_API_KEY, the owner's Brave Search API key; searx-init substitutes it into SearXNG's runtime settings and the braveapi engine is enabled. Null: no braveapi engine, only the keyless engines.";
  };

  config = lib.mkIf config.homelab.assistant.enable {
    sam.memory.expendable."assistant-search.slice" =
      "the assistant's web search: stateless, so a kill fails one search and the unit restarts; the assistant keeps answering";

    services.searx = {
      enable = true;
      environmentFile = secret;
      settings = {
        use_default_settings.engines.keep_only = engines;
        engines =
          map (name: {
            inherit name;
            disabled = false;
          }) keyless
          ++ lib.optional brave {
            name = "braveapi";
            disabled = false;
            inactive = false;
            api_key = "$BRAVE_API_KEY";
          };
        outgoing = {
          request_timeout = 4.0;
          max_request_timeout = 6.0;
        };
        server = {
          inherit port;
          bind_address = "127.0.0.1";
          limiter = false;
          image_proxy = false;
        };
        search = {
          formats = [
            "html"
            "json"
          ];
          ban_time_on_fail = 30;
          suspended_times = {
            SearxEngineAccessDenied = 600;
            SearxEngineCaptcha = 3600;
            SearxEngineTooManyRequests = 600;
          };
        };
      };
    };

    systemd.slices.assistant-search.sliceConfig.MemoryMax = "160M";

    systemd.services = {
      assistant-search-secret = {
        description = "SearXNG's secret key, random per boot, never in the store";
        unitConfig.ConditionPathExists = "!${secret}";
        serviceConfig = {
          Type = "oneshot";
          RemainAfterExit = true;
          UMask = "0077";
          StandardOutput = "append:${secret}";
          ExecStart = [
            "${pkgs.coreutils}/bin/printf SEARXNG_SECRET="
            "${lib.getExe pkgs.openssl} rand -hex 32"
          ];
        };
      };
      searx-init = after // {
        serviceConfig.EnvironmentFile = lib.mkIf brave (
          lib.mkForce [
            secret
            braveKeyFile
          ]
        );
      };
      searx = after // {
        serviceConfig = {
          Slice = "assistant-search.slice";
          OOMScoreAdjust = 500;
          Restart = "on-failure";
          RestartSec = 5;
        };
      };
      assistant-search-port-firewall = {
        description = "Only root and the assistant user open SearXNG's port on loopback";
        wantedBy = [ "multi-user.target" ];
        before = [ "searx.service" ];
        reloadIfChanged = true;
        serviceConfig = {
          Type = "oneshot";
          RemainAfterExit = true;
          ExecStart = "${nft} -f ${table}";
          ExecReload = "${nft} -f ${table}";
          ExecStop = "${nft} destroy table inet assistant-search-port";
        };
      };
      assistant.environment = pinned;
    };

    assertions = [
      {
        assertion =
          config.services.searx.settings.server.bind_address == "127.0.0.1"
          && !config.services.searx.openFirewall
          && !config.services.searx.configureUwsgi;
        message = "homelab assistant search: SearXNG must listen on 127.0.0.1 only, from its own searx.service.";
      }
      {
        assertion = !brave || !lib.hasPrefix builtins.storeDir braveKeyFile;
        message = "homelab.assistant.search.braveKeyFile holds the owner's Brave Search API key and must lie outside the Nix store.";
      }
      {
        assertion = overridden == [ ];
        message = "homelab assistant search: assistant.service's environment overrides a pinned Open WebUI setting: ${toString overridden}.";
      }
    ];
  };
}
