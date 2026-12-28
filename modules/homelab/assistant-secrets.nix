{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.homelab.assistant;
  sopsFile = ../../secrets/homelab/assistant.yaml;
  githubFile = ../../secrets/github/assistant-read.yaml;
  braveFile = ../../secrets/homelab/brave-search.yaml;
  keyDir = "/run/assistant-gateway-key";
  keyEnv = "${keyDir}/env";
  extract = pkgs.writeText "assistant-gateway-key.awk" ''
    { gsub(/"/, "") }
    $1 == "assistant" { printf "OPENAI_API_KEY=%s\n", $2 > out; found = 1 }
    END { exit !found }
  '';
in
{
  imports = [
    ./assistant.nix
    ./assistant-github.nix
    ./assistant-search.nix
    ./assistant-notes-server.nix
  ];

  config = lib.mkIf cfg.enable (
    lib.mkMerge [
      (lib.mkIf (builtins.pathExists braveFile) {
        sops = {
          secrets."brave-search/key" = {
            sopsFile = braveFile;
            key = "key";
            mode = "0400";
          };
          templates."assistant-search-brave.env" = {
            content = "BRAVE_API_KEY=${config.sops.placeholder."brave-search/key"}\n";
            mode = "0400";
            restartUnits = [
              "searx-init.service"
              "searx.service"
            ];
          };
        };
        homelab.assistant.search.braveKeyFile = config.sops.templates."assistant-search-brave.env".path;
      })
      (lib.mkIf (builtins.pathExists githubFile) {
        sops = {
          secrets."assistant-github/token" = {
            sopsFile = githubFile;
            key = "token";
            mode = "0400";
          };
          templates."assistant-github.json" = {
            content = cfg.github.servers config.sops.placeholder."assistant-github/token";
            mode = "0400";
            restartUnits = [ "assistant-github.service" ];
          };
        };
        homelab.assistant.github.configFile = config.sops.templates."assistant-github.json".path;
      })
      {
        sops = {
          secrets =
            lib.genAttrs
              [
                "assistant/oidc_client_secret"
                "assistant/session_key"
              ]
              (n: {
                inherit sopsFile;
                key = baseNameOf n;
                mode = "0400";
              })
            // {
              "llm-gateway/project-keys.toml".restartUnits = [
                "assistant-gateway-key.service"
                "assistant.service"
              ];
            };
          templates."assistant.env" = {
            content = ''
              WEBUI_SECRET_KEY=${config.sops.placeholder."assistant/session_key"}
              OAUTH_CLIENT_SECRET=${config.sops.placeholder."assistant/oidc_client_secret"}
            '';
            mode = "0400";
            restartUnits = [ "assistant.service" ];
          };
        };

        homelab.assistant = {
          secretsFile = config.sops.templates."assistant.env".path;
          gatewayKeyFile = keyEnv;
        };

        systemd.services.assistant-gateway-key = {
          description = "Extract the llm-gateway's assistant project key for assistant.service";
          requiredBy = [ "assistant.service" ];
          before = [ "assistant.service" ];
          serviceConfig = {
            Type = "oneshot";
            RemainAfterExit = true;
            ExecStart = "${pkgs.gawk}/bin/awk -F ' = ' -v out=${keyEnv} -f ${extract} ${
              config.sops.secrets."llm-gateway/project-keys.toml".path
            }";
            RuntimeDirectory = baseNameOf keyDir;
            RuntimeDirectoryMode = "0700";
            UMask = "0077";
            ProtectSystem = "strict";
            ProtectHome = true;
            PrivateTmp = true;
            PrivateNetwork = true;
            NoNewPrivileges = true;
            CapabilityBoundingSet = "";
          };
        };
      }
    ]
  );
}
