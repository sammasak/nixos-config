{
  config,
  lib,
  pkgs,
  ...
}:
let
  inherit (lib) mkOption types;
  cfg = config.homelab.assistant;
  inherit (cfg.embeddings) port;
  name = "multilingual-e5-small";
  gguf = pkgs.fetchurl {
    url = "https://huggingface.co/janusz-bit/multilingual-e5-small-gguf/resolve/57c0a8f1481a66ca991375e4f87311c9e4bd0cc5/multilingual-e5-small-q8_0.gguf";
    hash = "sha256-OpjdiJ7hUtkjmRxg3y+tIeOfdEGl7jAqCgUNUTeZO2A=";
  };
  settings.rag.bypass_embedding_and_retrieval = false;
  pinned = {
    VECTOR_DB = "chroma";
    EMBEDDING_ENGINE = "openai";
    EMBEDDING_MODEL = name;
    EMBEDDING_OPENAI_API_BASE_URL = "http://127.0.0.1:${toString port}/v1";
    EMBEDDING_OPENAI_API_KEY = "";
    EMBEDDING_QUERY_PREFIX = "query: ";
    EMBEDDING_CONTENT_PREFIX = "passage: ";
    RERANKING_MODEL = "";
    ENABLE_HYBRID_SEARCH = "False";
    RETRIEVAL_FULL_CONTEXT = "False";
    USER_PERMISSIONS_WORKSPACE_KNOWLEDGE_ACCESS = "False";
    USER_PERMISSIONS_CHAT_FILE_UPLOAD = "False";
  };
  expected =
    pinned
    // (pkgs.openWebuiSettings.render {
      inherit settings;
      secretFiles = { };
    }).environment;
  env = config.systemd.services.assistant.environment;
in
{
  imports = [ ./assistant-settings.nix ];

  options.homelab.assistant.embeddings.port = mkOption {
    type = types.port;
    default = 8116;
    readOnly = true;
    description = "The loopback port of llama-cpp.service, llama-server in embedding mode behind Open WebUI's openai embedding engine, which only root and the assistant user open (modules/homelab/assistant-port.nix).";
  };

  config = lib.mkIf cfg.enable {
    homelab.assistant = {
      backendPorts = [ port ];
      inherit settings;
    };

    sam.memory.expendable."assistant-embeddings.slice" =
      "the assistant's embeddings: stateless, so a kill fails one upload or query and the unit restarts; chats keep answering";

    services.llama-cpp = {
      enable = true;
      settings = {
        host = "127.0.0.1";
        inherit port;
        model = "${gguf}";
        alias = name;
        embedding = true;
        pooling = "mean";
        ctx-size = 512;
        batch-size = 512;
        ubatch-size = 512;
        parallel = 1;
        no-webui = true;
      };
    };

    systemd = {
      slices.assistant-embeddings.sliceConfig.MemoryMax = "384M";
      services = {
        assistant.environment = pinned;
        llama-cpp = {
          description = lib.mkForce "llama.cpp embeddings for the assistant, OpenAI's embeddings API on loopback";
          after = [ "assistant-port-firewall.service" ];
          before = [ "assistant.service" ];
          serviceConfig = {
            Slice = "assistant-embeddings.slice";
            OOMScoreAdjust = 500;
            RestartSec = lib.mkForce 5;
            PrivateDevices = lib.mkForce true;
            DevicePolicy = "closed";
            IPAddressAllow = "localhost";
            IPAddressDeny = "any";
            UMask = "0077";
          };
        };
      };
    };

    assertions = [
      {
        assertion = lib.all (n: env.${n} or null == expected.${n}) (lib.attrNames expected);
        message = "modules/homelab/assistant-knowledge.nix: assistant.service's environment overrides a pinned Open WebUI setting: ${
          toString (lib.filter (n: env.${n} or null != expected.${n}) (lib.attrNames expected))
        }; embeddings come from llama-cpp.service on loopback, with no key.";
      }
    ];
  };
}
