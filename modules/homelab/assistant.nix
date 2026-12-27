{
  config,
  lib,
  pkgs,
  ...
}:
let
  inherit (lib) mkOption types;
  cfg = config.homelab.assistant;
  state = "/var/lib/assistant";
  data = "${state}/data";
  runtime = "/run/assistant";
  inherit (config.sam.fleet) domain;
  url = "https://chat.${domain}";
  model = config.sam.fleet.hosts.asus-b460m.power;
  secretPath = types.nullOr (types.strMatching "/.+");
  pinned = {
    DATA_DIR = data;
    STATIC_DIR = "${runtime}/static";
    HOME = state;
    WEBUI_URL = url;
    WEBUI_BANNERS = builtins.toJSON [
      {
        id = "night";
        type = "info";
        title = "Night";
        content = "The local model runs on asus, which powers off at ${lib.last (lib.splitString " " model.off)} and wakes ${model.wake}: no answers in between.";
        dismissible = true;
        timestamp = 0;
      }
    ];
    WEBUI_SECRET_KEY = "";
    ENABLE_PERSISTENT_CONFIG = "False";
    ENABLE_OAUTH_PERSISTENT_CONFIG = "False";
    OFFLINE_MODE = "True";
    ENABLE_OLLAMA_API = "False";
    ENABLE_OPENAI_API = "True";
    OPENAI_API_BASE_URL = "http://127.0.0.1:${toString config.sam.fleet.listeners.gateway-api.port}/v1";
    ENABLE_SIGNUP = "False";
    ENABLE_LOGIN_FORM = "False";
    ENABLE_PASSWORD_AUTH = "False";
    ENABLE_LDAP = "False";
    WEBUI_AUTH = "True";
    ENABLE_INITIAL_ADMIN_SIGNUP = "False";
    ENABLE_API_KEYS = "False";
    ENABLE_COMMUNITY_SHARING = "False";
    ENABLE_ADMIN_CHAT_ACCESS = "False";
    ENABLE_BEARER_SESSIONS = "False";
    DEFAULT_USER_ROLE = "pending";
    WEBUI_ADMIN_EMAIL = "bootstrap@assistant.invalid";
    WEBUI_ADMIN_NAME = "Bootstrap, never signs in";
    WEBUI_ADMIN_PASSWORD = "unused-password-sign-in-is-off";
    ENABLE_OAUTH_ROLE_MANAGEMENT = "True";
    OAUTH_ROLES_CLAIM = "groups";
    OAUTH_ADMIN_ROLES = "assistant-owners";
    OAUTH_ALLOWED_ROLES = "";
    ENABLE_OAUTH_SIGNUP = "True";
    OAUTH_MERGE_ACCOUNTS_BY_EMAIL = "False";
    OAUTH_PROVIDER_NAME = "Authentik";
    OAUTH_CLIENT_ID = "open-webui";
    OAUTH_SCOPES = "openid email profile";
    OPENID_PROVIDER_URL = "https://auth.${domain}/application/o/open-webui/.well-known/openid-configuration";
    OPENID_REDIRECT_URI = "${url}/oauth/oidc/callback";
    ACCESS_TOKEN_MAX_AGE = "5m";
    BROWSER_SESSION_MAX_AGE = "12h";
    SESSION_MAX_AGE = "1d";
    WEBUI_SESSION_COOKIE_SECURE = "True";
    DEFAULT_MODEL_METADATA = builtins.toJSON (
      {
        capabilities = {
          builtin_tools = false;
          file_context = true;
        };
      }
      // lib.optionalAttrs (cfg.toolServers != { }) {
        toolIds = lib.mapAttrsToList toolId cfg.toolServers;
      }
    );
    BYPASS_EMBEDDING_AND_RETRIEVAL = "True";
    ENABLE_RETRIEVAL_QUERY_GENERATION = "False";
    ENABLE_FOLLOW_UP_GENERATION = "False";
    ENABLE_TAGS_GENERATION = "False";
    ENABLE_MEMORIES = "False";
    ENABLE_NOTES = "False";
    ENABLE_CANVAS = "False";
    ENABLE_ARTIFACTS = "False";
    ENABLE_CALENDAR = "False";
    ENABLE_AUTOMATIONS = "False";
    ENABLE_CODE_INTERPRETER = "False";
    ENABLE_CODE_EXECUTION = "True";
    CODE_EXECUTION_ENGINE = "pyodide";
    ENABLE_TOOLS = "False";
    ENABLE_FUNCTIONS = "False";
    ENABLE_TOOL_SERVERS = "True";
    TOOL_SERVER_CONNECTIONS = builtins.toJSON (lib.mapAttrsToList connection cfg.toolServers);
    MACHINE_CONNECTIONS = "[]";
    ENABLE_TETHER = "False";
    ENABLE_SUBAGENTS = "False";
    ENABLE_WEB_SEARCH = "False";
    WEB_SEARCH_ENGINE = "";
    ENABLE_SEARCH_QUERY_GENERATION = "False";
    ENABLE_IMAGE_GENERATION = "False";
    ENABLE_IMAGE_EDIT = "False";
    ENABLE_IMAGE_PROMPT_GENERATION = "False";
    ENABLE_VIDEO_GENERATION = "False";
    ENABLE_GOOGLE_DRIVE_INTEGRATION = "False";
    ENABLE_ONEDRIVE_INTEGRATION = "False";
    CONTENT_EXTRACTION_ENGINE = "";
    AUDIO_STT_ENGINE = "";
    AUDIO_TTS_ENGINE = "";
    AUDIO_REALTIME_ENABLED = "False";
  };
  toolId = name: s: if s.type == "mcp" then "server:mcp:${name}" else "server:${name}";
  connection =
    name: s:
    {
      inherit (s) type url path;
      auth_type = "none";
      key = "";
      config = {
        enable = true;
      }
      // lib.optionalAttrs (s.functions != [ ]) {
        function_name_filter_list = lib.concatStringsSep "," s.functions;
      };
      info = {
        id = name;
        inherit (s) name description;
      };
    }
    // lib.optionalAttrs (s.spec != null) {
      spec_type = "json";
      inherit (s) spec;
    };
  env = config.systemd.services.assistant.environment;
  forbidden =
    name:
    lib.hasPrefix "WEBUI_AUTH_TRUSTED_" name
    || lib.hasPrefix "OLLAMA_" name
    || (builtins.match ".*_API_KEYS?" name != null && !lib.hasPrefix "ENABLE_" name);
in
{
  imports = [
    ./sqlite-backup.nix
    ./assistant-port.nix
  ];

  options.homelab.assistant = {
    enable = lib.mkEnableOption "Open WebUI as assistant.service, on loopback only, with its own user, state and runtime directories";
    port = mkOption {
      type = types.port;
      default = 8095;
      description = "The port Open WebUI listens on, on 127.0.0.1 only.";
    };
    secretsFile = mkOption {
      type = secretPath;
      default = null;
      description = "An environment file outside the store, read by systemd, with WEBUI_SECRET_KEY and OAUTH_CLIENT_SECRET (secrets/homelab/assistant.yaml's session_key and oidc_client_secret).";
    };
    gatewayKeyFile = mkOption {
      type = secretPath;
      default = null;
      description = "An environment file outside the store, read by systemd, with OPENAI_API_KEY set to the llm-gateway's assistant project key; without it no model answers.";
    };
    toolServers = mkOption {
      default = { };
      description = "Open WebUI's tool server connections by id, rendered sorted by id into the pinned TOOL_SERVER_CONNECTIONS and attached to every chat (toolIds in DEFAULT_MODEL_METADATA). Each is on loopback, sends no token and forwards no cookie, and has no access_grants, so only an admin (the owner) gets its tools (open_webui.utils.access_control, has_connection_access); modules/homelab/assistant-port.nix admits only root and the assistant user to its port, and its memoryMax comes out of assistant.service's cap.";
      type = types.attrsOf (
        types.submodule {
          options = {
            type = mkOption {
              type = types.enum [
                "openapi"
                "mcp"
              ];
              description = "The connection type: an OpenAPI server, or MCP over Streamable HTTP.";
            };
            url = mkOption {
              type = types.strMatching "http://127[.]0[.]0[.]1:[0-9]+(/.*)?";
              description = "The server's base URL, on loopback.";
            };
            path = mkOption {
              type = types.str;
              default = "";
              description = "The OpenAPI spec's path under url, when spec is null.";
            };
            spec = mkOption {
              type = types.nullOr types.str;
              default = null;
              description = "The OpenAPI spec as JSON, sent inline (spec_type json); null: fetched from url and path.";
            };
            name = mkOption {
              type = types.str;
              description = "The name the admin menu shows.";
            };
            description = mkOption {
              type = types.str;
              default = "";
              description = "The description the admin menu shows.";
            };
            functions = mkOption {
              type = types.listOf (types.strMatching "[a-z_]+");
              default = [ ];
              description = "The only tools sent to the model (function_name_filter_list); empty: every tool the server lists.";
            };
            memoryMax = mkOption {
              type = types.ints.positive;
              description = "The MiB the server's units may use (its MemoryMax), taken out of assistant.service's cap so the host's memory budget does not move; the server's module sets its own cap from this.";
            };
          };
        }
      );
    };
  };

  config = lib.mkIf cfg.enable {
    users.users.assistant = {
      isSystemUser = true;
      group = "assistant";
    };
    users.groups.assistant = { };

    homelab.sqliteBackups.assistant = {
      database = "${data}/webui.db";
      tables = [
        "user"
        "auth"
        "chat"
        "config"
      ];
      floorTables = [ "user" ];
      directories = [ "${data}/uploads" ];
      user = "assistant";
      startAt = "*-*-* 03:40:00";
    };

    systemd.services.assistant = {
      description = "Open WebUI, the owner's assistant, behind Authentik OIDC";
      wantedBy = [ "multi-user.target" ];
      after = [ "network.target" ];
      environment = pinned;
      serviceConfig = {
        ExecStart = "${lib.getExe pkgs.openWebui} serve --host 127.0.0.1 --port ${toString cfg.port}";
        EnvironmentFile = lib.filter (f: f != null) [
          cfg.secretsFile
          cfg.gatewayKeyFile
        ];
        User = "assistant";
        Group = "assistant";
        StateDirectory = "assistant";
        StateDirectoryMode = "0700";
        RuntimeDirectory = "assistant";
        RuntimeDirectoryMode = "0700";
        WorkingDirectory = state;
        UMask = "0077";
        Restart = "on-failure";
        RestartSec = 5;
        MemoryMax = "${
          toString (1920 - lib.foldl' (sum: s: sum + s.memoryMax) 0 (lib.attrValues cfg.toolServers))
        }M";
        ProtectSystem = "strict";
        ProtectHome = true;
        PrivateTmp = true;
        PrivateDevices = true;
        PrivateUsers = true;
        DevicePolicy = "closed";
        NoNewPrivileges = true;
        CapabilityBoundingSet = "";
        AmbientCapabilities = "";
        RestrictAddressFamilies = [
          "AF_INET"
          "AF_INET6"
          "AF_UNIX"
        ];
        RestrictNamespaces = true;
        RestrictRealtime = true;
        RestrictSUIDSGID = true;
        LockPersonality = true;
        ProtectClock = true;
        ProtectHostname = true;
        ProtectKernelLogs = true;
        ProtectKernelModules = true;
        ProtectKernelTunables = true;
        ProtectControlGroups = true;
        ProtectProc = "invisible";
        ProcSubset = "all";
        SystemCallArchitectures = "native";
        SystemCallFilter = [
          "@system-service"
          "~@privileged"
        ];
      };
    };

    assertions = [
      {
        assertion = cfg.secretsFile != null;
        message = "homelab.assistant.secretsFile is unset: Open WebUI needs WEBUI_SECRET_KEY and OAUTH_CLIENT_SECRET from an environment file outside the store.";
      }
      {
        assertion = lib.all (f: f == null || !lib.hasPrefix builtins.storeDir f) [
          cfg.secretsFile
          cfg.gatewayKeyFile
        ];
        message = "homelab.assistant: secretsFile and gatewayKeyFile must lie outside the Nix store.";
      }
      {
        assertion = lib.all (n: env.${n} or null == pinned.${n}) (lib.attrNames pinned);
        message = "homelab.assistant: assistant.service's environment overrides a pinned Open WebUI setting: ${
          toString (lib.filter (n: env.${n} or null != pinned.${n}) (lib.attrNames pinned))
        }.";
      }
      {
        assertion =
          env.WEBUI_ADMIN_PASSWORD or "" == ""
          || env.ENABLE_PASSWORD_AUTH or "" == "False" && env.ENABLE_LOGIN_FORM or "" == "False";
        message = "homelab.assistant: the bootstrap admin, which holds Open WebUI's first-user slot, has WEBUI_ADMIN_PASSWORD as a literal anyone can read in this repository, so ENABLE_PASSWORD_AUTH and ENABLE_LOGIN_FORM must stay \"False\", or anyone could sign in with it as admin.";
      }
      {
        assertion = !lib.any forbidden (lib.attrNames env);
        message = "homelab.assistant: assistant.service's environment sets a trusted header, an Ollama URL or a provider key (${toString (lib.filter forbidden (lib.attrNames env))}); sign-in is Authentik OIDC and the only model backend is the llm-gateway.";
      }
    ];
  };
}
